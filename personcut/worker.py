import hashlib
import logging
import threading
from pathlib import Path

from .cleanup import clean_original
from .detector import Analyzer
from .duration import DurationReader
from .logic import recording_clock
from .media import Exporter, Interrupted, fingerprint, probe
from .paths import output_root
from .scanner import Scanner, allowed_path
from .targets import TARGETS

logger = logging.getLogger("personcut")


class Runtime:
    def __init__(self, config, store):
        self.config, self.store = config, store
        self.scanner = Scanner(store, config.roots)
        self.analyzer = Analyzer(config.model_dir, config.threads)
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

            def progress(frames, reviewed, detected):
                self.store.update_task(
                    task_id,
                    stage="analyzing",
                    frames=frames,
                    reviewed_frames=reviewed,
                    target_frames=detected,
                    progress=min(0.8, 0.8 * frames / (info["duration"] * rules["sample_fps"])),
                )

            self.store.update_task(task_id, stage="analyzing")
            result = self.analyzer.analyze(path, info["duration"], rules, check, progress, targets=snapshot["targets"])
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
            for i, segment in enumerate(result["segments"]):
                check()
                unchanged()
                detected = [target for target in TARGETS if any(
                    segment[0] <= hit <= segment[1] for hit in result["target_times"].get(target, [])
                )]
                hits = sorted({hit for target in detected for hit in result["target_times"][target]
                               if segment[0] <= hit <= segment[1]})
                thumbnail_time = hits[len(hits) // 2] - segment[0] if hits else rules["before_seconds"]
                clip = exporter.export(path, snapshot["camera"], clock, segment, identity, check,
                                       thumbnail_time=thumbnail_time)
                clips.append(clip | {"output_root": str(destination), "targets": detected})
                self.store.update_task(task_id, progress=0.8 + 0.19 * (i + 1) / len(result["segments"]))
            unchanged()
            check()
            cleanup = dict(digest=digest, device=source_stat.st_dev, inode=source_stat.st_ino)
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
