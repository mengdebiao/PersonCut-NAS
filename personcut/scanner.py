import os
import threading
import time
from pathlib import Path

from .paths import overlaps

VIDEO_EXTENSIONS = {".mp4", ".mkv", ".mov", ".avi", ".ts", ".m4v", ".webm", ".mts", ".m2ts"}


def allowed_path(path, roots):
    path = Path(path).resolve()
    if not any(path == root.resolve() or root.resolve() in path.parents for root in roots):
        raise ValueError("目录必须位于已映射的录像根目录内")
    return path


class Scanner:
    def __init__(self, store, roots, output):
        self.store, self.roots, self.output = store, roots, Path(output).resolve()
        self.lock = threading.Lock()

    def validate_source(self, source):
        path = allowed_path(source["path"], self.roots)
        output = Path(source.get("output_path") or self.output).resolve()
        destinations = {output, self.output}
        destinations.update(Path(s["output_path"]).resolve() for s in self.store.sources() if s.get("output_path"))
        with self.store.db() as db:
            destinations.update(Path(r[0]).resolve() for r in db.execute(
                "SELECT DISTINCT output_root FROM clips WHERE output_root IS NOT NULL"))
            destinations.update(Path(r[0]).resolve() for r in db.execute(
                "SELECT DISTINCT json_extract(snapshot,'$.output_path') FROM tasks "
                "WHERE status IN ('queued','running','retrying') AND json_extract(snapshot,'$.output_path') IS NOT NULL"))
        if any(overlaps(path, destination) for destination in destinations):
            raise ValueError("录像来源不能与导出目录重叠")
        if not path.is_dir():
            raise ValueError("来源目录不存在或不可读")
        for old in self.store.sources():
            old_path = Path(old["path"])
            if overlaps(output, old_path):
                raise ValueError("生成目录不能与任何录像来源重叠")
            if old.get("id") == source.get("id"):
                continue
            if path == old_path or path in old_path.parents or old_path in path.parents:
                raise ValueError("来源目录不能重叠，以免重复处理同一录像")
        return str(path)

    def scan(self, now=None, stable_seconds=None):
        if not self.lock.acquire(blocking=False):
            return dict(busy=True, seen=0, queued=0)
        now = time.time() if now is None else now
        stable_seconds = self.store.settings()["stable_seconds"] if stable_seconds is None else stable_seconds
        seen, queued = 0, 0
        try:
            for source in self.store.sources():
                if not source["enabled"]:
                    continue
                seen_ids = set()
                try:
                    root = allowed_path(source["path"], self.roots)
                    self.validate_source(source)
                    if not root.is_dir():
                        raise ValueError("来源目录离线或不可读")
                    errors = []
                    for current, dirs, files in os.walk(root, followlinks=False, onerror=errors.append):
                        dirs[:] = [
                            d
                            for d in sorted(dirs)
                            if not d.startswith(".") and not (Path(current) / d).is_symlink()
                        ]
                        for name in sorted(files):
                            path = Path(current) / name
                            if (
                                path.suffix.lower() not in VIDEO_EXTENSIONS
                                or name.startswith(".")
                                or path.is_symlink()
                            ):
                                continue
                            try:
                                stat = path.stat()
                                if stat.st_size <= 0:
                                    continue
                                f = self.store.observe_file(
                                    source["id"],
                                    str(path.relative_to(root)),
                                    str(path),
                                    stat.st_size,
                                    stat.st_mtime_ns,
                                    now,
                                )
                                seen_ids.add(f["id"])
                                seen += 1
                                if (
                                    now - f["stable_since"] >= stable_seconds
                                    and now - stat.st_mtime >= stable_seconds
                                ):
                                    if self.store.enqueue(f["id"]):
                                        queued += 1
                            except FileNotFoundError:
                                continue
                        if not source["recursive"]:
                            break
                    if errors:
                        raise errors[0]
                    self.store.mark_missing(source["id"], seen_ids)
                    self.store.scan_result(source["id"])
                except Exception as exc:
                    message = f"{source['name']}：{exc}"
                    if source.get("error") != message:
                        self.store.event("error", message)
                    self.store.scan_result(source["id"], message)
            if queued:
                self.store.event("info", f"扫描发现 {queued} 个稳定录像，已自动入队")
            return dict(busy=False, seen=seen, queued=queued)
        finally:
            self.lock.release()
