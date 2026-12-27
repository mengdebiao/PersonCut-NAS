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

logger = logging.getLogger("personcut")


class Runtime:
    def __init__(self, config, store):
        self.config, self.store = config, store
        self.scanner = Scanner(store, config.roots, config.output)
        self.analyzer = Analyzer(config.model_dir, config.threads)
        self.exporter = Exporter(config.output)
        store.default_output = str(config.output.resolve())
        self.stop_event = threading.Event()
        self.wake = threading.Event()
        self.scan_wake = threading.Event()
        self.duration_wake = threading.Event()
        self.duration_reader = DurationReader(store, config.roots, self.stop_event)
        self.threads = []
        self.worker_error = None

    def start(self):
        self.store.recover()
        for target, name in [(self.work, "processor"), (self.scan_loop, "scanner"),
                             (self.duration_loop, "duration-reader")]:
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
                    self.cleanup_originals()
                    continue
                self.cleanup_originals()
                self.worker_error = None
            except Exception as exc:
                self.worker_error = str(exc)
                logger.exception("后台调度异常")
            self.wake.wait(1)
            self.wake.clear()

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

            def progress(frames, reviewed, person):
                self.store.update_task(
                    task_id,
                    stage="analyzing",
                    frames=frames,
                    reviewed_frames=reviewed,
                    person_frames=person,
                    progress=min(0.8, 0.8 * frames / (info["duration"] * rules["sample_fps"])),
                )

            self.store.update_task(task_id, stage="analyzing")
            result = self.analyzer.analyze(path, info["duration"], rules, check, progress)
            self.store.update_task(task_id, analysis=result, stage="exporting", progress=0.8)
            unchanged()
            check()
            destination = output_root(self.config, snapshot.get("output_path"))
            exporter = self.exporter if destination == self.config.output.resolve() else Exporter(destination)
            identity = hashlib.sha256(
                (
                    task["file_id"] + digest + snapshot["camera"] + clock.isoformat() + "h264-aac-crf23-v1"
                    + (str(destination) if destination != self.config.output.resolve() else "")
                ).encode()
            ).hexdigest()
            clips = []
            for i, segment in enumerate(result["segments"]):
                check()
                unchanged()
                clip = exporter.export(path, snapshot["camera"], clock, segment, identity, check)
                clips.append(clip | {"output_root": str(destination)})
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
            clean_original(self.store, self.config, self.stop_event, now)
        finally:
            self.scanner.lock.release()
