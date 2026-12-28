"""Delete only a recorded, completed source generation after rechecking its exports."""

import hashlib
import json
import os
import stat
import time
from pathlib import Path

from .media import Interrupted, export_record_path, probe
from .paths import clip_path, output_root
from .scanner import VIDEO_EXTENSIONS, allowed_path


def source_path_for(snapshot, roots):
    path = Path(snapshot["path"])
    for root in roots:
        try:
            relative = path.absolute().relative_to(root.absolute())
        except ValueError:
            continue
        return root.resolve() / relative
    raise ValueError("原片不在录像根目录内")


def restore_source(job, config):
    path = source_path_for(job["snapshot"], config.roots)
    if allowed_path(path.parent, config.roots) != path.parent:
        raise ValueError("原片目录已变化，不能恢复暂存原片")
    descriptor = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        name = ".personcut-cleanup-" + job["task_id"]
        try:
            value = os.stat(name, dir_fd=descriptor, follow_symlinks=False)
        except FileNotFoundError:
            return
        if (value.st_dev, value.st_ino) != (job["device"], job["inode"]):
            raise ValueError("暂存原片身份不匹配，停止恢复")
        os.link(name, path.name, src_dir_fd=descriptor, dst_dir_fd=descriptor, follow_symlinks=False)
        os.unlink(name, dir_fd=descriptor)
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def clean_original(store, config, stop_event, now=None):
    now = time.time() if now is None else now
    settings = store.settings()
    if stop_event.is_set() or store.paused():
        return
    job = store.due_cleanup(now)
    if job is None:
        return
    task_id, snapshot = job["task_id"], job["snapshot"]
    if store.has_active_task(job["file_id"]):
        if job["status"] == "removing":
            try:
                restore_source(job, config)
            except Exception as exc:
                return store.cleanup_state(task_id, "blocked", "暂存原片恢复失败：" + str(exc))
        return store.cleanup_state(task_id, "superseded")
    source = store.get_source(snapshot["source_id"])
    configured_path = Path(source["path"]) / snapshot["relative_path"]
    source_moved = configured_path.absolute() != Path(snapshot["path"]).absolute()
    source_keeps_originals = source["rules"] and source["rules"].get("delete_originals") is False
    if not settings["delete_originals"] or not source["enabled"] or source["archived"] or source_moved or source_keeps_originals:
        if job["status"] == "removing":
            try:
                restore_source(job, config)
            except Exception as exc:
                return store.cleanup_state(task_id, "blocked", "暂存原片恢复失败：" + str(exc))
        return store.cleanup_state(task_id, "kept", "原片清理已关闭或来源已停用，原片保留")

    def check():
        current_source = store.get_source(snapshot["source_id"])
        if (stop_event.is_set() or store.paused() or not store.settings()["delete_originals"]
                or not current_source["enabled"] or current_source["archived"]
                or (Path(current_source["path"]) / snapshot["relative_path"]).absolute() != Path(snapshot["path"]).absolute()
                or (current_source["rules"] and current_source["rules"].get("delete_originals") is False)):
            raise Interrupted()

    def digest(stream):
        value = hashlib.sha256()
        while block := stream.read(1024 * 1024):
            check()
            value.update(block)
        return value.hexdigest()

    def identity(value):
        return (value.st_dev, value.st_ino, value.st_size, value.st_mtime_ns)

    expected = (job["device"], job["inode"], snapshot["size"], snapshot["mtime_ns"])
    directory_fd = None
    moved = False
    removed = False
    source_path = Path(snapshot["path"])
    quarantine = ".personcut-cleanup-" + task_id
    try:
        task = store.get_task(task_id)
        if task["status"] != "completed" or store.get_file(job["file_id"])["signature"] != job["file_signature"]:
            raise ValueError("任务或原片版本已变化，原片保留")
        analysis = task["analysis"] or {}
        clips = store.cleanup_clips(task_id)
        if analysis.get("frames", 0) <= 0 or len(clips) != len(analysis.get("segments", [])):
            raise ValueError("缺少完整分析或片段记录，原片保留")
        target_times = analysis.get("target_times")
        if not isinstance(target_times, dict) or set(target_times) != set(snapshot["targets"]):
            raise ValueError("缺少完整目标检测记录，原片保留")
        detected_times = {hit for times in target_times.values() for hit in times}
        if analysis.get("target_frames") != len(detected_times):
            raise ValueError("目标检测统计不一致，原片保留")
        if not clips and analysis.get("target_frames") != 0:
            raise ValueError("有目标检测但没有片段，原片保留")
        for clip in clips:
            check()
            output = clip_path(config, clip)
            manifest_path = export_record_path(config.data, output)
            if manifest_path.is_symlink():
                raise ValueError("片段校验记录不安全，原片保留")
            manifest = json.loads(manifest_path.read_text())
            if manifest.get("id") != clip["id"] or manifest.get("state") != "complete":
                raise ValueError("片段尚未验证完成，原片保留")
            with output.open("rb") as stream:
                if not manifest.get("sha256") or digest(stream) != manifest["sha256"]:
                    raise ValueError("片段内容校验失败，原片保留")
            info = probe(output)
            if abs(info["duration"] - clip["duration"]) > 0.25 or bool(info["audio"]) != bool(clip["audio"]):
                raise ValueError("片段媒体校验失败，原片保留")
        source_path = source_path_for(snapshot, config.roots)
        allowed = allowed_path(source_path, config.roots)
        if allowed != source_path.absolute() or source_path.suffix.lower() not in VIDEO_EXTENSIONS:
            raise ValueError("原片路径不安全，拒绝清理")
        destination = output_root(config, snapshot["output_path"])
        if destination == allowed or destination in allowed.parents:
            raise ValueError("不能将导出片段作为原片清理")
        directory_fd = os.open(source_path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            value = os.stat(quarantine, dir_fd=directory_fd, follow_symlinks=False)
            if job["status"] != "removing":
                raise ValueError("清理暂存路径已存在，原片保留")
            moved = True
            name = quarantine
        except FileNotFoundError:
            try:
                value = os.stat(source_path.name, dir_fd=directory_fd, follow_symlinks=False)
                name = source_path.name
            except FileNotFoundError:
                if job["status"] == "removing":
                    return store.complete_cleanup(task_id)
                raise ValueError("原片已经不在原路径，未执行清理") from None
        if not stat.S_ISREG(value.st_mode) or identity(value) != expected:
            raise ValueError("原片身份或大小、修改时间已变化，原片保留")
        if now - value.st_mtime < max(settings["stable_seconds"], task["rules"]["cleanup_delay_minutes"] * 60):
            return store.cleanup_state(task_id, job["status"], ready_at=now + 60)
        with os.fdopen(os.open(name, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=directory_fd), "rb") as stream:
            if identity(os.fstat(stream.fileno())) != expected or digest(stream) != job["digest"]:
                raise ValueError("原片内容已变化，原片保留")
            if not moved:
                check()
                if identity(os.stat(name, dir_fd=directory_fd, follow_symlinks=False)) != expected:
                    raise ValueError("原片路径被替换，原片保留")
                store.cleanup_state(task_id, "removing")
                os.rename(name, quarantine, src_dir_fd=directory_fd, dst_dir_fd=directory_fd)
                moved = True
            # Recheck the captured inode; a replacement at the original name is never removed.
            if identity(os.stat(quarantine, dir_fd=directory_fd, follow_symlinks=False)) != expected:
                raise ValueError("暂存的原片版本不匹配，停止清理")
            stream.seek(0)
            if digest(stream) != job["digest"] or identity(os.fstat(stream.fileno())) != expected:
                raise ValueError("原片在清理期间继续写入，原片保留")
            check()
            os.unlink(quarantine, dir_fd=directory_fd)
            moved = False
            removed = True
            os.fsync(directory_fd)
        store.complete_cleanup(task_id)
    except Exception as exc:
        blocked = False
        if moved and directory_fd is not None:
            try:
                # link creates the original name without overwriting a newly written camera file.
                os.link(quarantine, source_path.name, src_dir_fd=directory_fd, dst_dir_fd=directory_fd,
                        follow_symlinks=False)
                os.unlink(quarantine, dir_fd=directory_fd)
                moved = False
            except OSError:
                blocked = True
        error = None if isinstance(exc, Interrupted) else str(exc)[:2000]
        state = "removing" if removed else "blocked" if blocked else "changed" if isinstance(exc, ValueError) and "原片" in str(exc) and "变化" in str(exc) else "pending"
        store.cleanup_state(task_id, state, error, ready_at=now + 300)
        if error and job["error"] != error:
            store.event("error", "原片清理未完成：" + error, task_id)
    finally:
        if directory_fd is not None:
            os.close(directory_fd)
