"""YOLOX CPU inference with one decoder and a bounded M context window."""

import math
import subprocess
import tempfile
import time

import numpy as np
import onnxruntime as ort

from .logic import CascadeWindow, segments_from_hits
from .media import probe_video_end
from .targets import CLASS_GROUPS, CLASS_TARGET, normalize_targets

ort.disable_telemetry_events()


class Detector:
    def __init__(self, path, threads):
        options = ort.SessionOptions()
        options.intra_op_num_threads = threads
        options.inter_op_num_threads = 1
        options.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
        options.add_session_config_entry("session.intra_op.allow_spinning", "0")
        options.add_session_config_entry("session.inter_op.allow_spinning", "0")
        self.session = ort.InferenceSession(
            str(path), sess_options=options, providers=["CPUExecutionProvider"]
        )
        model = self.session.get_inputs()[0]
        self.name = model.name
        self.height, self.width = map(int, model.shape[-2:])
        grids, strides = [], []
        for stride in (8, 16, 32):
            ys, xs = np.meshgrid(
                np.arange(self.height // stride), np.arange(self.width // stride), indexing="ij"
            )
            grid = np.stack((xs, ys), axis=-1).reshape(-1, 2)
            grids.append(grid)
            strides.append(np.full((len(grid), 1), stride))
        self.grid, self.strides = np.concatenate(grids), np.concatenate(strides)
        self.session.run(None, {self.name: np.zeros((1, 3, self.height, self.width), np.float32)})

    def detect(self, frame, confidence, nms, targets):
        tensor = np.ascontiguousarray(frame.transpose(2, 0, 1), dtype=np.float32)[None]
        output = self.session.run(None, {self.name: tensor})[0][0]
        if output.shape != (len(self.grid), 85):
            raise RuntimeError(f"YOLOX 模型输出形状不符：{output.shape}")
        classes = output[:, 5:].argmax(axis=1)
        scores = output[:, 4] * output[:, 5:].max(axis=1)
        allowed = [class_id for target in targets for class_id in CLASS_GROUPS[target]]
        selected = (scores >= confidence) & np.isin(classes, allowed)
        values, selected_scores, selected_classes = output[selected], scores[selected], classes[selected]
        if not len(values):
            return frozenset()
        centers = (values[:, :2] + self.grid[selected]) * self.strides[selected]
        sizes = np.exp(np.clip(values[:, 2:4], -20, 20)) * self.strides[selected]
        boxes = np.concatenate((centers - sizes / 2, centers + sizes / 2), axis=1)
        found = set()
        for class_id in np.unique(selected_classes):
            candidates = np.flatnonzero(selected_classes == class_id)
            order = candidates[np.argsort(selected_scores[candidates])[::-1]]
            # NMS is class-aware: overlapping people and vehicles do not suppress each other.
            while len(order):
                i, others = order[0], order[1:]
                found.add(CLASS_TARGET[int(class_id)])
                if not len(others):
                    break
                lo = np.maximum(boxes[i, :2], boxes[others, :2])
                hi = np.minimum(boxes[i, 2:], boxes[others, 2:])
                intersection = np.prod(np.maximum(hi - lo, 0), axis=1)
                area = np.prod(np.maximum(boxes[i, 2:] - boxes[i, :2], 0))
                areas = np.prod(np.maximum(boxes[others, 2:] - boxes[others, :2], 0), axis=1)
                iou = intersection / np.maximum(area + areas - intersection, 1e-9)
                order = others[iou <= nms]
        return frozenset(found)


class Analyzer:
    def __init__(self, model_dir, threads):
        self.model_dir, self.threads = model_dir, threads
        self.models = {}

    def model(self, name):
        if name not in self.models:
            self.models[name] = Detector(self.model_dir / (name + ".onnx"), self.threads)
        return self.models[name]

    def analyze(self, path, duration, rules, check, progress, *, targets):
        targets = normalize_targets(targets)
        high = self.model("yolox-m")
        smart = rules["mode"] == "smart"
        tiny = self.model("yolox-tiny") if smart else None
        if (high.height, high.width) != (640, 640) or (smart and (tiny.height, tiny.width) != (416, 416)):
            raise RuntimeError("模型必须为 Tiny 416 与 M 640 的已验证 YOLOX 导出")
        fps = rules["sample_fps"]
        window = CascadeWindow(
            math.ceil(rules["review_seconds"] * fps),
            max(1, round(rules["probe_seconds"] * fps)) if rules["probe_seconds"] else 0,
        )

        def scale(n):
            return f"scale={n}:{n}:force_original_aspect_ratio=decrease:flags=bilinear,pad={n}:{n}:0:0:color=0x727272"

        if smart:
            filters = f"fps={fps},split=2[t][m];[t]{scale(416)},pad=416:640:0:0:color=0x727272[ts];[m]{scale(640)}[ms];[ts][ms]hstack=inputs=2,format=bgr24[out]"
            command_filter = ["-filter_complex_threads", "1", "-filter_complex", filters, "-map", "[out]"]
            width = 1056
        else:
            command_filter = ["-vf", f"fps={fps},{scale(640)},format=bgr24", "-filter_threads", "1"]
            width = 640
        command = [
            "ffmpeg",
            "-v",
            "error",
            "-nostdin",
            "-threads",
            "1",
            "-i",
            str(path),
            "-an",
            *command_filter,
            "-threads",
            "1",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "bgr24",
            "pipe:1",
        ]
        hits, frames, reviewed = [], 0, 0
        target_times = {target: [] for target in targets}
        started = time.monotonic()

        def high_detect(frame):
            nonlocal reviewed
            check()
            reviewed += 1
            return high.detect(frame, rules["confidence"], rules["nms_iou"], targets)

        def collect(result):
            for index, found in result:
                if found:
                    at = index / fps
                    hits.append(at)
                    for target in found:
                        target_times[target].append(at)

        with tempfile.TemporaryFile() as errors:
            process = subprocess.Popen(
                command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=errors
            )
            try:
                frame_bytes = 640 * width * 3
                while True:
                    check()
                    raw = process.stdout.read(frame_bytes)
                    if not raw:
                        break
                    if len(raw) != frame_bytes:
                        raise RuntimeError("解码帧不完整")
                    image = np.frombuffer(raw, dtype=np.uint8).reshape(640, width, 3)
                    if smart:
                        low_hit = tiny.detect(image[:416, :416], rules["confidence"], rules["nms_iou"], targets)
                        collect(window.push(frames, low_hit, image[:, 416:].copy(), high_detect))
                    else:
                        collect([(frames, high_detect(image))])
                    frames += 1
                    if frames % 5 == 0:
                        progress(frames, reviewed, len(hits))
                if smart:
                    collect(window.finish(high_detect))
                code = process.wait(timeout=30)
                if code:
                    errors.seek(0)
                    raise RuntimeError("解码失败：" + errors.read().decode(errors="replace")[-1500:])
                errors.seek(0)
                if errors.read(1):
                    raise RuntimeError('录像解码不完整，原片将保留')
            finally:
                if process.poll() is None:
                    process.kill()
                    process.wait()
                process.stdout.close()
        timeline = None
        if not frames:
            raise RuntimeError('录像未解码出有效采样帧，原片将保留')
        if abs(frames - duration * fps) > max(2, fps):
            actual_end = probe_video_end(path, duration, check)
            if abs(frames - actual_end * fps) > max(2, fps):
                raise RuntimeError(f'录像采样不完整：{frames} 帧，实际视频时长 {actual_end:.3f} 秒，原片将保留')
            timeline = dict(status='adjusted', declared_seconds=duration, video_seconds=actual_end)
            duration = actual_end
        progress(frames, reviewed, len(hits))
        return dict(
            frames=frames,
            reviewed_frames=reviewed,
            target_frames=len(hits),
            target_times={target: sorted(times) for target, times in target_times.items()},
            segments=segments_from_hits(
                hits, duration, rules["before_seconds"], rules["after_seconds"], rules["merge_seconds"]
            ),
            elapsed_seconds=time.monotonic() - started,
            peak_pending=window.peak_pending if smart else 0,
            **(dict(timeline=timeline) if timeline else {}),
        )
