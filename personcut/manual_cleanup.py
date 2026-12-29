"""Build a finite, persisted cleanup preview from successful processing records."""

import os
import stat
from pathlib import Path

from .cleanup import source_path_for, validate_cleanup_analysis
from .scanner import allowed_path


class ManualCleanup:
    def __init__(self, config, store):
        self.config, self.store = config, store

    def preview(self, source_id=None):
        limit = 2000
        rows = self.store.manual_cleanup_candidates(source_id, limit)
        items, skipped = [], []
        for file in rows[:limit]:
            try:
                if file['missing']:
                    raise ValueError('原片已清理或已离线')
                if file['task_status'] != 'completed' or self.store.has_active_task(file['id']):
                    raise ValueError('尚未成功处理或仍有活动任务')
                task = self.store.get_task(file['task_id'])
                if file['signature'] != task['file_signature'] or not file['fingerprint']:
                    raise ValueError('缺少对应原片版本的指纹记录')
                source = self.store.get_source(file['source_id'])
                if not source['enabled'] or source['archived']:
                    raise ValueError('录像来源已停用或移除')
                snapshot = task['snapshot']
                path = source_path_for(snapshot, self.config.roots)
                if (Path(source['path']) / file['relative_path']).absolute() != path:
                    raise ValueError('录像来源目录已变化')
                if allowed_path(path, self.config.roots) != path:
                    raise ValueError('原片路径不安全')
                value = os.stat(path, follow_symlinks=False)
                if (not stat.S_ISREG(value.st_mode) or value.st_size != snapshot['size']
                        or value.st_mtime_ns != snapshot['mtime_ns']):
                    raise ValueError('原片大小或修改时间已变化')
                clips = self.store.cleanup_clips(task['id'])
                no_targets = validate_cleanup_analysis(task, clips)
                with self.store.db() as db:
                    if db.execute("SELECT 1 FROM cleanup_jobs WHERE file_id=? "
                                  "AND status IN ('pending','removing')", (file['id'],)).fetchone():
                        raise ValueError('已经有清理计划')
                items.append(dict(file_id=file['id'], task_id=task['id'], source_id=source['id'], name=file['relative_path'],
                                  camera=snapshot['camera'], source_name=source['name'], size=value.st_size,
                                  clip_count=len(clips), no_targets=no_targets,
                                  _job=dict(task_id=task['id'], file_signature=task['file_signature'],
                                            snapshot=snapshot, digest=file['fingerprint'], device=value.st_dev,
                                            inode=value.st_ino, retained_bytes=sum(clip['size'] for clip in clips))))
            except (KeyError, ValueError, OSError) as exc:
                skipped.append(dict(file_id=file['id'], name=file['relative_path'], reason=str(exc)))
        return self.store.create_manual_preview(items, skipped, len(rows) > limit)
