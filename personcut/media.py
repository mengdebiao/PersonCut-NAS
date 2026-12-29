"""Bounded subprocesses and validated, atomic exports. Source recordings are read-only."""

import hashlib
import json
import math
import os
import subprocess
import tempfile
import threading
import time
from pathlib import Path

from .logic import clip_identity, safe_component


class Interrupted(Exception):
    def __init__(self, cancelled=False):
        self.cancelled = cancelled


def fingerprint(path):
    digest = hashlib.sha256()
    with open(path, "rb") as stream:
        while chunk := stream.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def run_process(command, check=lambda: None, timeout=600):
    with tempfile.TemporaryFile() as errors:
        process = subprocess.Popen(
            command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=errors
        )
        start = time.monotonic()
        try:
            while process.poll() is None:
                check()
                if time.monotonic() - start > timeout:
                    raise RuntimeError("媒体处理超时")
                time.sleep(0.15)
            if process.returncode:
                errors.seek(0)
                raise RuntimeError(errors.read().decode(errors="replace")[-2000:] or "媒体处理失败")
            check()
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()


def probe(path):
    result = subprocess.run(
        ["ffprobe", "-v", "error", "-show_format", "-show_streams", "-of", "json", str(path)],
        capture_output=True,
        timeout=30,
    )
    if result.returncode:
        raise RuntimeError("无法读取录像：" + result.stderr.decode(errors="replace")[-1200:])
    data = json.loads(result.stdout)
    videos = [
        s
        for s in data.get("streams", [])
        if s["codec_type"] == "video" and not s.get("disposition", {}).get("attached_pic")
    ]
    duration = float(
        data.get("format", {}).get("duration") or (videos[0].get("duration") if videos else 0) or 0
    )
    if not videos or not 0 < duration < 7 * 86400:
        raise RuntimeError("录像缺少有效视频或时长")
    return dict(
        duration=duration,
        audio=any(s["codec_type"] == "audio" for s in data["streams"]),
        width=videos[0]["width"],
        height=videos[0]["height"],
        codec=videos[0]["codec_name"],
    )


def probe_duration(path, check=lambda: None, timeout=10):
    """Read only duration metadata, with one probe thread and interruptible I/O."""
    check()
    command = ["ffprobe", "-v", "error", "-threads", "1", "-probesize", "2097152",
               "-analyzeduration", "1000000", "-show_entries",
               "format=duration:stream=codec_type,duration:stream_disposition=attached_pic",
               "-of", "json", str(path)]
    with tempfile.TemporaryFile() as errors:
        process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=errors)
        deadline = time.monotonic() + timeout
        try:
            while True:
                check()
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise RuntimeError("读取录像时长超时")
                try:
                    output, _ = process.communicate(timeout=min(.2, remaining))
                    break
                except subprocess.TimeoutExpired:
                    continue
            check()
            if process.returncode:
                errors.seek(0)
                raise RuntimeError("无法读取录像时长：" + errors.read().decode(errors="replace")[-500:])
            data = json.loads(output)
            videos = [stream for stream in data.get("streams", [])
                      if stream.get("codec_type") == "video" and not stream.get("disposition", {}).get("attached_pic")]
            duration = float(data.get("format", {}).get("duration") or
                             (videos[0].get("duration") if videos else 0) or 0)
            if not videos or not 0 < duration < 7 * 86400:
                raise RuntimeError("录像缺少有效视频或时长")
            return duration
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=1)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
            if process.stdout:
                process.stdout.close()


def probe_video_end(path, duration, check=lambda: None, timeout=10):
    """Read a bounded tail of the video packet timeline, without decoding again."""
    check()
    limit = 20000
    command = ['ffprobe', '-v', 'error', '-threads', '1', '-select_streams', 'v:0',
               '-read_intervals', f'{max(0, duration - 30):.6f}%+#{limit}',
               '-show_packets', '-show_entries', 'packet=pts_time,duration_time:format=start_time',
               '-of', 'json', str(path)]
    with tempfile.TemporaryFile() as errors:
        process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=errors)
        deadline = time.monotonic() + timeout
        try:
            while True:
                check()
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise RuntimeError('核对录像时间线超时，原片将保留')
                try:
                    output, _ = process.communicate(timeout=min(.2, remaining))
                    break
                except subprocess.TimeoutExpired:
                    continue
            check()
            errors.seek(0)
            if process.returncode or errors.read(1):
                raise RuntimeError('录像时间线不完整，原片将保留')
            data = json.loads(output)
            packets = data.get('packets', [])
            if not packets or len(packets) >= limit:
                raise RuntimeError('无法确认录像时间线结束位置，原片将保留')
            start = float(data.get('format', {}).get('start_time') or 0)
            end = 0
            for packet in packets:
                at = float(packet['pts_time'])
                length = float(packet.get('duration_time') or 0)
                if not math.isfinite(at) or not math.isfinite(length) or length < 0:
                    raise RuntimeError('录像时间线含无效时间戳，原片将保留')
                end = max(end, at + length)
            end -= start
            if not math.isfinite(start) or not 0 < end < 7 * 86400:
                raise RuntimeError('录像缺少有效视频时间线，原片将保留')
            return end
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=1)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
            process.stdout.close()


def atomic_json(path, value):
    temp = path.with_suffix(path.suffix + ".part")
    with open(temp, "w") as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temp, path)


def export_record_path(data, output):
    key = hashlib.sha256(str(Path(output).absolute()).encode()).hexdigest()
    return Path(data).resolve() / "export-records" / (key + ".json")


class Exporter:
    _reservation_guard = threading.Lock()

    def __init__(self, root, data):
        self.root = Path(root).resolve()
        self.data = Path(data).resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        (self.data / "export-records").mkdir(parents=True, exist_ok=True)
        (self.data / "thumbnails").mkdir(parents=True, exist_ok=True)

    def export(self, source, camera, clock, interval, identity, check, *, thumbnail_time):
        start, end = interval
        start_at, end_at, name, day = clip_identity(camera, clock, start, end)
        clip_id = hashlib.sha256(f"{identity}:{start:.6f}:{end:.6f}".encode()).hexdigest()[:32]
        directory = (self.root / safe_component(camera) / day).resolve()
        if self.root not in directory.parents:
            raise ValueError("导出目录不能通过软链接指向映射范围以外")
        directory.mkdir(parents=True, exist_ok=True)
        # Reserve ownership before creating video: a crash after rename can safely reuse it.
        # All task threads share the allocation lock; encoding stays parallel.
        with self._reservation_guard:
            path = directory / name
            for collision in range(1000):
                manifest = export_record_path(self.data, path)
                owner = None
                if manifest.exists():
                    try:
                        owner = json.loads(manifest.read_text()).get("id")
                    except (ValueError, OSError):
                        pass
                if owner == clip_id or (not path.exists() and not manifest.exists()):
                    break
                suffix = "-" + clip_id[:8] + ("" if collision == 0 else f"-{collision}")
                path = directory / (Path(name).stem + suffix + ".mp4")
            else:
                raise RuntimeError("无法分配导出文件名")
            if owner != clip_id:
                atomic_json(manifest, dict(id=clip_id, state="reserved"))
        thumb = self.data / "thumbnails" / (clip_id + ".jpg")
        temp = path.with_suffix(".mp4.part")
        thumbnail_temp = thumb.with_suffix(".jpg.part")
        metadata = None
        old = {}
        if path.exists():
            try:
                metadata = probe(path)
                old = json.loads(manifest.read_text())
                if old.get("sha256") and fingerprint(path) != old["sha256"]:
                    metadata = None
                if metadata and abs(metadata["duration"] - (end - start)) > 0.25:
                    metadata = None
            except (OSError, ValueError, RuntimeError):
                metadata = None
        encoded = metadata is None
        try:
            if metadata is None:
                run_process(
                    [
                        "ffmpeg",
                        "-hide_banner",
                        "-v",
                        "error",
                        "-nostdin",
                        "-y",
                        "-threads",
                        "1",
                        "-ss",
                        f"{start:.6f}",
                        "-i",
                        str(source),
                        "-t",
                        f"{end - start:.6f}",
                        "-map",
                        "0:v:0",
                        "-map",
                        "0:a:0?",
                        "-sn",
                        "-dn",
                        "-map_metadata",
                        "-1",
                        "-c:v",
                        "libx264",
                        "-preset",
                        "veryfast",
                        "-crf",
                        "23",
                        "-pix_fmt",
                        "yuv420p",
                        "-vf",
                        "scale=trunc(iw/2)*2:trunc(ih/2)*2",
                        "-filter_threads",
                        "1",
                        "-threads",
                        "1",
                        "-c:a",
                        "aac",
                        "-b:a",
                        "128k",
                        "-movflags",
                        "+faststart",
                        "-f",
                        "mp4",
                        str(temp),
                    ],
                    check,
                    timeout=max(600, (end - start) * 30),
                )
                metadata = probe(temp)
                if abs(metadata["duration"] - (end - start)) > 0.25:
                    raise RuntimeError("导出时长与区间不一致")
                if probe(source)["audio"] and not metadata["audio"]:
                    raise RuntimeError("导出丢失音轨")
                with open(temp, "rb") as stream:
                    os.fsync(stream.fileno())
                check()
                os.replace(temp, path)
            thumbnail_time = max(0, min(thumbnail_time, max(0, metadata["duration"] - 0.1)))
            if encoded or not thumb.exists() or old.get("thumbnail_time") != thumbnail_time:
                run_process(
                    [
                        "ffmpeg",
                        "-v",
                        "error",
                        "-nostdin",
                        "-y",
                        "-threads",
                        "1",
                        "-ss",
                        f"{thumbnail_time:.6f}",
                        "-i",
                        str(path),
                        "-frames:v",
                        "1",
                        "-vf",
                        "scale=480:-2",
                        "-filter_threads",
                        "1",
                        "-threads",
                        "1",
                        "-f",
                        "image2",
                        str(thumbnail_temp),
                    ],
                    check,
                )
                os.replace(thumbnail_temp, thumb)
            clip = dict(
                id=clip_id,
                name=path.name,
                path=str(path.relative_to(self.root)),
                thumbnail=str(thumb.relative_to(self.data)),
                camera=camera,
                start_at=start_at,
                end_at=end_at,
                start=start,
                end=end,
                duration=metadata["duration"],
                size=path.stat().st_size,
                audio=metadata["audio"],
            )
            atomic_json(manifest, clip | dict(state="complete", sha256=fingerprint(path),
                                             thumbnail_time=thumbnail_time))
            return clip
        finally:
            temp.unlink(missing_ok=True)
            thumbnail_temp.unlink(missing_ok=True)
