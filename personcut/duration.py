"""Sequential duration backfill for stable recordings; never starts detection tasks."""

import time
from pathlib import Path

from .media import Interrupted, probe_duration
from .scanner import allowed_path


class DurationReader:
    def __init__(self, store, roots, stop_event):
        self.store, self.roots, self.stop_event = store, roots, stop_event

    def check(self):
        if self.stop_event.is_set() or self.store.paused():
            raise Interrupted()

    def poll_once(self, now=None):
        now = time.time() if now is None else now
        if self.stop_event.is_set() or self.store.paused():
            return False
        file = self.store.next_duration_file(self.store.settings()["stable_seconds"], now)
        if not file:
            return False
        try:
            path = Path(file["path"])
            if path.is_symlink():
                raise ValueError("录像路径不可使用软链接")
            allowed_path(path, self.roots)
            allowed_path(path, [Path(file["source_path"])])
            before = path.stat()
            if (before.st_size, before.st_mtime_ns) != (file["size"], file["mtime_ns"]):
                raise ValueError("录像仍在写入，等待扫描重新确认")
            duration = probe_duration(path, check=self.check)
            self.check()
            after = path.stat()
            if (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns) != (
                    after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns):
                raise ValueError("读取时录像发生变化，等待扫描重新确认")
            self.store.save_duration(file["id"], file["signature"], duration)
        except Interrupted:
            return False
        except Exception as exc:
            self.store.defer_duration(file["id"], file["signature"], exc, now)
        return True
