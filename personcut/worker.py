import hashlib
import logging
import threading
import time
from pathlib import Path

from .audio import AudioAnalyzer, merge_audio_result
from .cleanup import clean_original
from .detector import Analyzer
from .duration import DurationReader
from .logic import recording_clock
from .media import Exporter, Interrupted, fingerprint, probe
from .paths import output_root
from .scanner import Scanner, allowed_path
from .targets import VISUAL_TARGETS

logger = logging.getLogger("personcut")


class Runtime:
    def __init__(self, config, store):
        self.config, self.store = config, store
        self.scanner = Scanner(store, config.roots)
        self.analyzer = Analyzer(config.model_dir, config.threads)
        self.audio_analyzer = AudioAnalyzer(config.model_dir)
        self.stop_event = threading.Event()
        self.wake = threading.Event()
        self.scan_wake = threading.Event()
        self.duration_wake = threading.Event()
        self.duration_reader = DurationReader(store, config.roots, self.stop_event)
        self.threads = []
        self.worker_error = None
        self.cleanup_error = None

    def start(self):
        self.store.recover()
        for target, name in [(self.work, "processor"), (self.scan_loop, "scanner"),
                             (self.duration_loop, "duration-reader"), (self.cleanup_loop, "original-cleaner")]:
            thread = threading.Thread(target=target, name=name, daemon=True)
            thread.start()
            self.threads.append(thread)

    def stop(self):
        self.stop_event.set()
        self.wake.set()
        self.scan_wake.set()
        self.duration_wake.set()
        for thread in self.threads:
            thread.join(timeout=8)

    def scan_loop(self):
        while not self.stop_event.is_set():
            settings = self.store.settings()
            try:
                if settings["auto_scan"]:
                    self.scanner.scan()
                    self.wake.set()
                    self.duration_wake.set()
            except Exception:
                logger.exception("扫描线程异常")
            self.scan_wake.wait(settings["scan_seconds"])
            self.scan_wake.clear()

    def duration_loop(self):
        while not self.stop_event.is_set():
            attempted = False
            try:
                attempted = self.duration_reader.poll_once()
            except Exception:
                logger.exception("录像时长统计异常")
            self.duration_wake.wait(1 if attempted else 30)
            self.duration_wake.clear()

    def work(self):
        while not self.stop_event.is_set():
            try:
                task = None if self.store.paused() else self.store.claim_task()
                if task:
                    self.process(task)
                    continue
                self.worker_error = None
            except Exception as exc:
                self.worker_error = str(exc)
                logger.exception("后台调度异常")
            self.wake.wait(1)
            self.wake.clear()

    def cleanup_loop(self):
        while not self.stop_event.is_set():
            try:
                self.cleanup_originals()
                self.cleanup_error = None
            except Exception as exc:
                self.cleanup_error = str(exc)
                logger.exception("原片清理调度异常")
            self.stop_event.wait(1)

    def process(self, task):
        task_id, snapshot, rules = task["id"], task["snapshot"], task["rules"]
        path = Path(snapshot["path"])

        def check():
            if self.stop_event.is_set() or self.store.paused():
                raise Interrupted()
            if self.store.get_task(task_id)["cancel_requested"]:
                raise Interrupted(cancelled=True)

        def unchanged():
            allowed_path(path, self.config.roots)
            stat = path.stat()
            if stat.st_size != snapshot["size"] or stat.st_mtime_ns != snapshot["mtime_ns"]:
                raise RuntimeError("原片在处理中发生变化，等待扫描重新入队")

        try:
            check()
            unchanged()
            source_stat = path.stat()
            info = probe(path)
            digest = fingerprint(path)
            unchanged()
            clock, kind = recording_clock(path.name, info["duration"], snapshot["mtime_ns"] / 1e9)
            if not self.store.update_media(task["file_id"], info["duration"], kind, digest,
                                           file_signature=task["file_signature"]):
                raise RuntimeError("原片已变化，等待新版本处理")
            self.store.event(
                "info",
                f"开始{'智能筛查' if rules['mode'] == 'smart' else '精细筛查'}：{snapshot['relative_path']}",
                task_id,
            )

            audio_enabled = "baby_cry" in snapshot["targets"]
            visual_targets = [target for target in snapshot["targets"] if target in VISUAL_TARGETS]
            visual_share = 0.55 if audio_enabled else 0.8

            def progress(frames, reviewed, detected):
                self.store.update_task(
                    task_id,
                    stage="analyzing",
                    frames=frames,
                    reviewed_frames=reviewed,
                    target_frames=detected,
                    progress=min(visual_share, visual_share * frames / (info["duration"] * rules["sample_fps"])),
                )

            self.store.update_task(task_id, stage="analyzing")
            visual_started = time.monotonic()
            result = (self.analyzer.analyze(path, info["duration"], rules, check, progress, targets=visual_targets)
                      if visual_targets else dict(frames=0, reviewed_frames=0, target_frames=0,
                                                  target_times={}, segments=[]))
            result["visual_seconds"] = round(time.monotonic() - visual_started, 4)
            if result.get('timeline', {}).get('status') == 'adjusted':
                info['duration'] = result['timeline']['video_seconds']
                clock, kind = recording_clock(path.name, info['duration'], snapshot['mtime_ns'] / 1e9)
                unchanged()
                if not self.store.update_media(task['file_id'], info['duration'], kind, digest,
                                               file_signature=task['file_signature']):
                    raise RuntimeError('原片已变化，等待新版本处理')
                self.store.event('warning', f'录像标记时长与实际视频时间线不一致，'
                                 f'已按实际 {info["duration"]:.3f} 秒处理并保留原片', task_id)
            if audio_enabled:
                unchanged()
                check()
                self.store.update_task(task_id, stage="audio_analyzing", progress=visual_share)

                def audio_progress(seconds, windows):
                    self.store.update_task(task_id, progress=visual_share + (0.8 - visual_share)
                                           * min(1, seconds / info["duration"]))

                audio = (self.audio_analyzer.analyze(path, info["duration"], rules, check, audio_progress)
                         if info["audio"] else dict(status="skipped_no_audio", events=[], windows=0, seconds=0))
                if audio["status"] not in ("completed", "skipped_no_audio"):
                    raise RuntimeError("哭声分析未完成，原片将保留")
                if audio["status"] == "skipped_no_audio":
                    self.store.event("info", "原片无音轨，跳过哭声识别并保留原片", task_id)
                result = merge_audio_result(result, audio, info["duration"], rules)
            self.store.update_task(task_id, analysis=result, stage="exporting", progress=0.8)
            unchanged()
            check()
            destination = output_root(self.config, snapshot["output_path"])
            exporter = Exporter(destination, self.config.data)
            identity = hashlib.sha256(
                (
                    task["file_id"] + digest + snapshot["camera"] + clock.isoformat() + "h264-aac-crf23-v1"
                    + str(destination)
                ).encode()
            ).hexdigest()
            clips = []
            export_started = time.monotonic()
            for i, segment in enumerate(result["segments"]):
                check()
                unchanged()
                detected = [target for target in VISUAL_TARGETS if any(
                    segment[0] <= hit <= segment[1] for hit in result["target_times"].get(target, [])
                )]
                hits = sorted({hit for target in detected for hit in result["target_times"][target]
                               if segment[0] <= hit <= segment[1]})
                audio_events = [event for event in result.get("audio", {}).get("events", [])
                                if event["start"] < segment[1] and event["end"] > segment[0]]
                if audio_events:
                    detected.append("baby_cry")
                thumbnail_time = (hits[len(hits) // 2] - segment[0] if hits else
                                  (audio_events[0]["start"] + audio_events[0]["end"]) / 2 - segment[0]
                                  if audio_events else rules["before_seconds"])
                clip = exporter.export(path, snapshot["camera"], clock, segment, identity, check,
                                       thumbnail_time=thumbnail_time)
                clips.append(clip | {"output_root": str(destination), "targets": detected})
                self.store.update_task(task_id, progress=0.8 + 0.19 * (i + 1) / len(result["segments"]))
            unchanged()
            check()
            cleanup = dict(digest=digest, device=source_stat.st_dev, inode=source_stat.st_ino)
            result["export_seconds"] = round(time.monotonic() - export_started, 4)
            self.store.update_task(task_id, analysis=result)
            if (result.get("audio", {}).get("status") == "skipped_no_audio"
                    or result.get('timeline', {}).get('status') == 'adjusted'):
                cleanup = None
            self.store.finish_task(task_id, clips, cleanup=cleanup)
        except Interrupted as exc:
            self.store.interrupt_task(task_id, exc.cancelled)
        except Exception as exc:
            logger.exception("任务失败 %s", task_id)
            self.store.fail_task(task_id, str(exc))

    def cleanup_originals(self, now=None):
        if not self.scanner.lock.acquire(blocking=False):
            return
        try:
            with self.store.task_guard:
                clean_original(self.store, self.config, self.stop_event, now)
        finally:
            self.scanner.lock.release()
