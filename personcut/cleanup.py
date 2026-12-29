"""Delete only a recorded, completed source generation after rechecking its exports."""

import hashlib
import json
import math
import os
import stat
import time
from pathlib import Path

from .media import Interrupted, export_record_path, probe
from .paths import clip_path, output_root
from .scanner import VIDEO_EXTENSIONS, allowed_path
from .targets import VISUAL_TARGETS


def validate_cleanup_analysis(task, clips):
    """Require completed coverage for every selected visual or audio target."""
    if task['status'] != 'completed':
        raise ValueError('录像尚未成功处理，原片保留')
    analysis = task['analysis'] or {}
    if analysis.get('timeline', {}).get('status') == 'adjusted':
        raise ValueError('录像时间线异常，原片保留')
    targets = task['snapshot']['targets']
    visual = set(targets) & set(VISUAL_TARGETS)
    if (visual and analysis.get('frames', 0) <= 0
            or not isinstance(analysis.get('segments'), list)
            or len(clips) != len(analysis['segments'])):
        raise ValueError('缺少完整分析或片段记录，原片保留')
    times = analysis.get('target_times')
    if not isinstance(times, dict) or set(times) != visual:
        raise ValueError('缺少完整目标检测记录，原片保留')
    if any(not isinstance(values, list) or any(not isinstance(at, (int, float))
           or not math.isfinite(at) or at < 0 for at in values) for values in times.values()):
        raise ValueError('目标检测时间记录无效，原片保留')
    detected = {at for values in times.values() for at in values}
    if analysis.get('target_frames') != len(detected):
        raise ValueError('目标检测统计不一致，原片保留')
    events = []
    if 'baby_cry' in targets:
        audio = analysis.get('audio') or {}
        if audio.get('status') != 'completed' or audio.get('windows', 0) <= 0:
            raise ValueError('哭声分析未完整完成，原片保留')
        events = audio.get('events')
        if not isinstance(events, list) or any(not isinstance(event, dict)
                or not all(isinstance(event.get(key), (int, float)) and math.isfinite(event[key])
                           for key in ('start', 'end'))
                or not 0 <= event['start'] < event['end'] for event in events):
            raise ValueError('哭声检测记录无效，原片保留')
    if not clips and (detected or events):
        raise ValueError('有目标检测但没有片段，原片保留')
    for interval in analysis['segments']:
        if (not isinstance(interval, (list, tuple)) or len(interval) != 2
                or not all(isinstance(at, (int, float)) and math.isfinite(at) for at in interval)
                or not 0 <= interval[0] < interval[1]):
            raise ValueError('片段区间无效，原片保留')
    return not detected and not events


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
    manual = job['kind'] == 'manual'

    def cleanup_state(task_id, *args, **kwargs):
        return store.cleanup_state(task_id, *args, kind=job['kind'], job_id=job['job_id'], **kwargs)

    def complete_cleanup(task_id):
        return store.complete_cleanup(task_id, kind=job['kind'], job_id=job['job_id'])
    if store.has_active_task(job["file_id"]):
        if job["status"] == "removing":
            try:
                restore_source(job, config)
            except Exception as exc:
                return cleanup_state(task_id, "blocked", "暂存原片恢复失败：" + str(exc))
        return cleanup_state(task_id, "superseded")
    source = store.get_source(snapshot["source_id"])
    configured_path = Path(source["path"]) / snapshot["relative_path"]
    source_moved = configured_path.absolute() != Path(snapshot["path"]).absolute()
    source_keeps_originals = source["rules"] and source["rules"].get("delete_originals") is False
    policy_stopped = (not store.manual_cleanup_active(job['batch_id']) if manual
                      else not settings['delete_originals'] or source_keeps_originals)
    if policy_stopped or not source["enabled"] or source["archived"] or source_moved:
        if job["status"] == "removing":
            try:
                restore_source(job, config)
            except Exception as exc:
                return cleanup_state(task_id, "blocked", "暂存原片恢复失败：" + str(exc))
        return cleanup_state(task_id, "kept", "本批清理已停止、来源已停用或清理策略关闭，原片保留")

    def check():
        current_source = store.get_source(snapshot["source_id"])
        policy_stopped = (not store.manual_cleanup_active(job['batch_id']) if manual
                          else not store.settings()['delete_originals'] or
                          (current_source['rules'] and current_source['rules'].get('delete_originals') is False))
        if (stop_event.is_set() or store.paused() or policy_stopped
                or not current_source["enabled"] or current_source["archived"]
                or (Path(current_source["path"]) / snapshot["relative_path"]).absolute() != Path(snapshot["path"]).absolute()
                ):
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
        clips = store.cleanup_clips(task_id)
        validate_cleanup_analysis(task, clips)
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
                    return complete_cleanup(task_id)
                raise ValueError("原片已经不在原路径，未执行清理") from None
        if not stat.S_ISREG(value.st_mode) or identity(value) != expected:
            raise ValueError("原片身份或大小、修改时间已变化，原片保留")
        wait_seconds = settings['stable_seconds'] if manual else max(
            settings['stable_seconds'], task['rules']['cleanup_delay_minutes'] * 60)
        if now - value.st_mtime < wait_seconds:
            return cleanup_state(task_id, job["status"], ready_at=now + 60)
        with os.fdopen(os.open(name, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=directory_fd), "rb") as stream:
            if identity(os.fstat(stream.fileno())) != expected or digest(stream) != job["digest"]:
                raise ValueError("原片内容已变化，原片保留")
            if not moved:
                check()
                if identity(os.stat(name, dir_fd=directory_fd, follow_symlinks=False)) != expected:
                    raise ValueError("原片路径被替换，原片保留")
                cleanup_state(task_id, "removing")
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
        complete_cleanup(task_id)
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
        if blocked:
            error = '原片恢复受阻：原路径已有新文件或目录不可写，暂存原片保留' + ('；' + error if error else '')
        state = "removing" if removed else "blocked" if blocked else "changed" if isinstance(exc, ValueError) and "原片" in str(exc) and "变化" in str(exc) else "pending"
        if manual and error and not removed:
            state = 'blocked'
        if manual and not removed and not blocked and not store.manual_cleanup_active(job['batch_id']):
            state, error = 'kept', '本批清理已停止，原片保留'
        cleanup_state(task_id, state, error, ready_at=now + 300)
        if error and job["error"] != error:
            store.event("error", "原片清理未完成：" + error, task_id)
    finally:
        if directory_fd is not None:
            os.close(directory_fd)
