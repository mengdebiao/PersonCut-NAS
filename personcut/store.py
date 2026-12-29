"""Short SQLite transactions; the worker owns processing, the database owns state."""

import hashlib
import json
import sqlite3
import threading
import time
import uuid
from contextlib import contextmanager
from datetime import date, timedelta
from pathlib import Path

from .config import DEFAULTS, MAX_TASK_CONCURRENCY
from .targets import normalize_targets


def uid():
    return uuid.uuid4().hex


def contains_pattern(query):
    return "%" + query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


class Store:
    def __init__(self, path):
        self.path = Path(path)
        self.task_guard = threading.RLock()
        # Independent monotonic clocks survive wall-clock adjustments. Progress
        # updates persist checkpoints, so recovery never counts service downtime.
        self._task_clocks = {}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.db() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript("""
            CREATE TABLE IF NOT EXISTS metadata(key TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS sources(id TEXT PRIMARY KEY, name TEXT NOT NULL, camera TEXT NOT NULL,
              path TEXT NOT NULL UNIQUE, enabled INTEGER NOT NULL, recursive INTEGER NOT NULL,
              rules TEXT, archived INTEGER NOT NULL DEFAULT 0, last_scan REAL, error TEXT,
              output_path TEXT NOT NULL, targets TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS files(id TEXT PRIMARY KEY, source_id TEXT NOT NULL REFERENCES sources(id),
              relative_path TEXT NOT NULL, path TEXT NOT NULL, size INTEGER NOT NULL, mtime_ns INTEGER NOT NULL,
              signature TEXT NOT NULL, stable_since REAL NOT NULL, seen_at REAL NOT NULL, missing INTEGER DEFAULT 0,
              fingerprint TEXT, duration REAL, clock_kind TEXT, duration_signature TEXT,
              duration_retry_at REAL NOT NULL DEFAULT 0, duration_error TEXT, UNIQUE(source_id,relative_path));
            CREATE INDEX IF NOT EXISTS files_duration_pending
              ON files(duration_retry_at,stable_since,id) WHERE missing=0 AND duration_signature IS NULL;
            CREATE TABLE IF NOT EXISTS tasks(id TEXT PRIMARY KEY, file_id TEXT NOT NULL REFERENCES files(id),
              file_signature TEXT NOT NULL, snapshot TEXT NOT NULL, rules TEXT NOT NULL,
              status TEXT NOT NULL, stage TEXT NOT NULL DEFAULT 'waiting', progress REAL DEFAULT 0,
              frames INTEGER DEFAULT 0, target_frames INTEGER DEFAULT 0, reviewed_frames INTEGER DEFAULT 0,
              attempts INTEGER DEFAULT 0, created_at REAL NOT NULL, started_at REAL, finished_at REAL,
              processing_seconds REAL NOT NULL DEFAULT 0,
              due_at REAL DEFAULT 0, cancel_requested INTEGER DEFAULT 0, error TEXT, analysis TEXT);
            CREATE INDEX IF NOT EXISTS tasks_queue ON tasks(status,due_at,created_at);
            CREATE INDEX IF NOT EXISTS tasks_file ON tasks(file_id,file_signature);
            CREATE UNIQUE INDEX IF NOT EXISTS tasks_one_active_file ON tasks(file_id)
              WHERE status IN ('queued','running','retrying') AND cancel_requested=0;
            CREATE TABLE IF NOT EXISTS clips(id TEXT PRIMARY KEY, file_id TEXT NOT NULL REFERENCES files(id),
              task_id TEXT NOT NULL REFERENCES tasks(id), path TEXT NOT NULL, thumbnail TEXT NOT NULL,
              name TEXT NOT NULL, camera TEXT NOT NULL, start_at TEXT NOT NULL, end_at TEXT NOT NULL,
              start REAL NOT NULL, end REAL NOT NULL, duration REAL NOT NULL, size INTEGER NOT NULL,
              audio INTEGER NOT NULL, active INTEGER NOT NULL DEFAULT 1, created_at REAL NOT NULL,
              output_root TEXT NOT NULL, targets TEXT NOT NULL);
            CREATE INDEX IF NOT EXISTS clips_dates ON clips(active,start_at,end_at);
            CREATE INDEX IF NOT EXISTS clips_camera ON clips(active,camera);
            CREATE INDEX IF NOT EXISTS clips_order ON clips(active,start_at,id);
            CREATE TABLE IF NOT EXISTS original_cleanup(task_id TEXT PRIMARY KEY REFERENCES tasks(id),
              file_id TEXT NOT NULL REFERENCES files(id), file_signature TEXT NOT NULL, snapshot TEXT NOT NULL,
              digest TEXT NOT NULL, device INTEGER NOT NULL, inode INTEGER NOT NULL,
              ready_at REAL NOT NULL, status TEXT NOT NULL DEFAULT 'pending',
              source_bytes INTEGER NOT NULL, retained_bytes INTEGER NOT NULL, deleted_at REAL, error TEXT);
            CREATE INDEX IF NOT EXISTS cleanup_due ON original_cleanup(status,ready_at);
            CREATE TABLE IF NOT EXISTS manual_cleanup_batches(id TEXT PRIMARY KEY, created_at REAL NOT NULL,
              expires_at REAL NOT NULL, status TEXT NOT NULL, selection TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS manual_cleanup_jobs(id TEXT PRIMARY KEY,
              batch_id TEXT NOT NULL REFERENCES manual_cleanup_batches(id),
              task_id TEXT NOT NULL REFERENCES tasks(id), file_id TEXT NOT NULL REFERENCES files(id),
              file_signature TEXT NOT NULL, snapshot TEXT NOT NULL, digest TEXT NOT NULL,
              device INTEGER NOT NULL, inode INTEGER NOT NULL, created_at REAL NOT NULL,
              ready_at REAL NOT NULL, status TEXT NOT NULL DEFAULT 'pending',
              source_bytes INTEGER NOT NULL, retained_bytes INTEGER NOT NULL, deleted_at REAL, error TEXT);
            CREATE UNIQUE INDEX IF NOT EXISTS manual_cleanup_one_active
              ON manual_cleanup_jobs(task_id) WHERE status IN ('pending','removing');
            CREATE INDEX IF NOT EXISTS manual_cleanup_due ON manual_cleanup_jobs(status,ready_at);
            CREATE INDEX IF NOT EXISTS manual_cleanup_task ON manual_cleanup_jobs(task_id,created_at DESC);
            CREATE INDEX IF NOT EXISTS manual_cleanup_batch ON manual_cleanup_jobs(batch_id);
            CREATE INDEX IF NOT EXISTS manual_cleanup_recent ON manual_cleanup_batches(created_at DESC);
            CREATE VIEW IF NOT EXISTS cleanup_jobs AS
              SELECT oc.task_id AS job_id, oc.*, 'automatic' AS kind, NULL AS batch_id,
                COALESCE(t.finished_at,t.created_at) AS created_at
              FROM original_cleanup oc JOIN tasks t ON t.id=oc.task_id
              UNION ALL
              SELECT id AS job_id, task_id,file_id,file_signature,snapshot,digest,device,inode,
                ready_at,status,source_bytes,retained_bytes,deleted_at,error,'manual' AS kind,batch_id,created_at
              FROM manual_cleanup_jobs;
            CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY AUTOINCREMENT, at REAL NOT NULL,
              level TEXT NOT NULL, message TEXT NOT NULL, task_id TEXT);
            """)
            db.execute("INSERT OR IGNORE INTO metadata VALUES('schema_version','5')")

    @contextmanager
    def db(self):
        db = sqlite3.connect(self.path, timeout=15)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA synchronous=FULL")
        try:
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    def settings(self):
        with self.db() as db:
            row = db.execute("SELECT value FROM metadata WHERE key='settings'").fetchone()
        return DEFAULTS | (json.loads(row[0]) if row else {})

    def set_settings(self, settings):
        with self.task_guard, self.db() as db:
            db.execute("INSERT OR REPLACE INTO metadata VALUES('settings',?)", (json.dumps(settings),))
        self.event("info", "设置已保存；并发上限立即生效，已入队任务沿用原检测规则")
        return self.settings()

    def paused(self):
        with self.db() as db:
            row = db.execute("SELECT value FROM metadata WHERE key='paused'").fetchone()
        return bool(row and row[0] == "true")

    def set_paused(self, paused):
        with self.task_guard, self.db() as db:
            db.execute("INSERT OR REPLACE INTO metadata VALUES('paused',?)", ("true" if paused else "false",))
        self.event("info", "处理已暂停" if paused else "处理已继续")

    def save_source(self, source, source_id=None):
        targets = normalize_targets(source.get("targets", ["person"]))
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            if source_id is None:
                archived = db.execute(
                    "SELECT id FROM sources WHERE path=? AND archived=1", (source["path"],)
                ).fetchone()
                source_id = archived[0] if archived else uid()
            db.execute(
                """INSERT INTO sources(id,name,camera,path,enabled,recursive,rules,output_path,targets) VALUES(?,?,?,?,?,?,?,?,?)
              ON CONFLICT(id) DO UPDATE SET name=excluded.name,camera=excluded.camera,path=excluded.path,
              enabled=excluded.enabled,recursive=excluded.recursive,rules=excluded.rules,
              output_path=excluded.output_path,targets=excluded.targets,archived=0""",
                (
                    source_id,
                    source["name"],
                    source["camera"],
                    source["path"],
                    source["enabled"],
                    source["recursive"],
                    json.dumps(source.get("rules")) if source.get("rules") else None,
                    source["output_path"],
                    json.dumps(targets),
                ),
            )
        return self.get_source(source_id)

    @staticmethod
    def _source(row):
        d = dict(row)
        d["rules"] = json.loads(d["rules"]) if d["rules"] else None
        d["targets"] = json.loads(d["targets"])
        d["enabled"], d["recursive"] = bool(d["enabled"]), bool(d["recursive"])
        return d

    def get_source(self, source_id):
        with self.db() as db:
            row = db.execute("SELECT * FROM sources WHERE id=?", (source_id,)).fetchone()
        if not row:
            raise KeyError("来源不存在")
        return self._source(row)

    def sources(self):
        with self.db() as db:
            return [
                self._source(r) for r in db.execute("SELECT * FROM sources WHERE archived=0 ORDER BY name")
            ]

    def archive_source(self, source_id):
        self.get_source(source_id)
        with self.db() as db:
            db.execute("UPDATE sources SET enabled=0,archived=1 WHERE id=?", (source_id,))

    def scan_result(self, source_id, error=None):
        with self.db() as db:
            db.execute("UPDATE sources SET last_scan=?,error=? WHERE id=?", (time.time(), error, source_id))

    def observe_file(self, source_id, relative, path, size, mtime_ns, now):
        signature = hashlib.sha256(json.dumps([str(path), size, mtime_ns]).encode()).hexdigest()
        with self.db() as db:
            old = db.execute(
                "SELECT * FROM files WHERE source_id=? AND relative_path=?", (source_id, relative)
            ).fetchone()
            if old:
                changed = old["signature"] != signature
                db.execute(
                    """UPDATE files SET path=?,size=?,mtime_ns=?,signature=?,stable_since=?,seen_at=?,missing=0,
                  fingerprint=CASE WHEN ? THEN NULL ELSE fingerprint END WHERE id=?""",
                    (
                        str(path),
                        size,
                        mtime_ns,
                        signature,
                        now if changed else old["stable_since"],
                        now,
                        changed,
                        old["id"],
                    ),
                )
                if changed:
                    db.execute("UPDATE files SET duration=NULL,duration_signature=NULL,clock_kind=NULL,"
                               "duration_retry_at=0,duration_error=NULL WHERE id=?", (old["id"],))
                    db.execute(
                        "UPDATE tasks SET cancel_requested=1 WHERE file_id=? AND status IN ('queued','running','retrying')",
                        (old["id"],),
                    )
                    db.execute(
                        "UPDATE original_cleanup SET status='changed',error='原片已变化，保留并等待新版本处理' "
                        "WHERE file_id=? AND status='pending'", (old["id"],),
                    )
                file_id = old["id"]
            else:
                file_id = uid()
                db.execute(
                    """INSERT INTO files(id,source_id,relative_path,path,size,mtime_ns,signature,stable_since,seen_at)
                  VALUES(?,?,?,?,?,?,?,?,?)""",
                    (file_id, source_id, relative, str(path), size, mtime_ns, signature, now, now),
                )
            return dict(db.execute("SELECT * FROM files WHERE id=?", (file_id,)).fetchone())

    def mark_missing(self, source_id, seen_ids):
        with self.db() as db:
            rows = db.execute("SELECT id FROM files WHERE source_id=? AND missing=0", (source_id,)).fetchall()
            for row in rows:
                if row[0] not in seen_ids:
                    db.execute("UPDATE files SET missing=1 WHERE id=?", (row[0],))

    def get_file(self, file_id):
        with self.db() as db:
            row = db.execute(
                """SELECT f.*,s.camera,s.name AS source_name FROM files f
              JOIN sources s ON s.id=f.source_id WHERE f.id=?""",
                (file_id,),
            ).fetchone()
        if not row:
            raise KeyError("录像不存在")
        return dict(row)

    def enqueue(self, file_id, force=False, rules=None):
        with self.task_guard, self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            f = db.execute(
                "SELECT f.*,s.camera,s.output_path,s.targets FROM files f JOIN sources s ON s.id=f.source_id WHERE f.id=?", (file_id,)
            ).fetchone()
            if not f or f["missing"]:
                raise ValueError("录像不存在或已离线")
            if db.execute("SELECT 1 FROM cleanup_jobs WHERE file_id=? AND status='removing'",
                          (file_id,)).fetchone():
                raise ValueError("原片正在清理，暂时无法重新筛查")
            old = db.execute(
                "SELECT status FROM tasks WHERE file_id=? AND file_signature=? ORDER BY created_at DESC LIMIT 1",
                (file_id, f["signature"]),
            ).fetchone()
            active = db.execute(
                "SELECT id FROM tasks WHERE file_id=? AND status IN ('queued','running','retrying') AND cancel_requested=0",
                (file_id,),
            ).fetchone()
            if active or (old and not force):
                return None
            if rules is None:
                source = db.execute("SELECT rules FROM sources WHERE id=?", (f["source_id"],)).fetchone()
                rules = self.settings() | (json.loads(source[0]) if source[0] else {})
            task_id = uid()
            snapshot = dict(f)
            snapshot["targets"] = json.loads(snapshot["targets"])
            db.execute(
                "INSERT INTO tasks(id,file_id,file_signature,snapshot,rules,status,created_at) VALUES(?,?,?,?,?,?,?)",
                (
                    task_id,
                    file_id,
                    f["signature"],
                    json.dumps(snapshot),
                    json.dumps(rules),
                    "queued",
                    time.time(),
                ),
            )
            db.execute("UPDATE original_cleanup SET status='superseded',error=NULL "
                       "WHERE file_id=? AND status='pending'", (file_id,))
            db.execute("UPDATE manual_cleanup_jobs SET status='superseded',error=NULL "
                       "WHERE file_id=? AND status='pending'", (file_id,))
        return self.get_task(task_id)

    def _processing_seconds(self, row):
        seconds = row["processing_seconds"]
        clock = self._task_clocks.get(row["id"])
        if row["status"] == "running" and clock:
            seconds = clock[1] + max(0, time.monotonic() - clock[0])
        return round(seconds, 4)

    def _checkpoint_task(self, db, task_id):
        row = db.execute("SELECT id,status,processing_seconds FROM tasks WHERE id=?", (task_id,)).fetchone()
        db.execute("UPDATE tasks SET processing_seconds=? WHERE id=?",
                   (self._processing_seconds(row), task_id))

    def _task(self, row):
        if not row:
            return None
        d = dict(row)
        d["processing_seconds"] = self._processing_seconds(row)
        for key in ("snapshot", "rules", "analysis"):
            if d.get(key):
                d[key] = json.loads(d[key])
        return d

    def get_task(self, task_id):
        with self.task_guard, self.db() as db:
            row = db.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
        if not row:
            raise KeyError("任务不存在")
        return self._task(row)

    def claim_task(self, now=None, *, worker_index=0, respect_pause=False):
        with self.task_guard:
            limit = min(MAX_TASK_CONCURRENCY, max(1, self.settings()["task_concurrency"]))
            if not 0 <= worker_index < limit or respect_pause and self.paused():
                return None
            with self.db() as db:
                db.execute("BEGIN IMMEDIATE")
                db.execute(
                    "UPDATE tasks SET status='cancelled',finished_at=? WHERE cancel_requested=1 AND status IN ('queued','retrying')",
                    (time.time(),),
                )
                running = {r[0] for r in db.execute("SELECT id FROM tasks WHERE status='running'")}
                self._task_clocks = {key: value for key, value in self._task_clocks.items() if key in running}
                if len(running) >= limit:
                    return None
                row = db.execute(
                    "SELECT t.* FROM tasks t WHERE t.status IN ('queued','retrying') AND t.due_at<=? "
                    "AND NOT EXISTS(SELECT 1 FROM tasks r WHERE r.file_id=t.file_id AND r.status='running') "
                    "ORDER BY t.created_at LIMIT 1",
                    (time.time() if now is None else now,),
                ).fetchone()
                if not row:
                    return None
                started = time.monotonic()
                db.execute(
                    "UPDATE tasks SET status='running',stage='loading',attempts=attempts+1,"
                    "started_at=COALESCE(started_at,?),finished_at=NULL,progress=0,error=NULL WHERE id=?",
                    (time.time(), row["id"]),
                )
            self._task_clocks[row["id"]] = (started, row["processing_seconds"])
        return self.get_task(row["id"])

    def has_active_task(self, file_id):
        with self.db() as db:
            return db.execute("SELECT 1 FROM tasks WHERE file_id=? "
                              "AND status IN ('queued','running','retrying')", (file_id,)).fetchone() is not None

    def update_task(self, task_id, **fields):
        allowed = {"stage", "progress", "frames", "target_frames", "reviewed_frames", "analysis"}
        if not fields or fields.keys() - allowed:
            raise ValueError("Invalid task update")
        if "analysis" in fields:
            fields["analysis"] = json.dumps(fields["analysis"])
        with self.task_guard, self.db() as db:
            row = db.execute("SELECT id,status,processing_seconds FROM tasks WHERE id=?", (task_id,)).fetchone()
            fields["processing_seconds"] = self._processing_seconds(row)
            db.execute(
                "UPDATE tasks SET " + ",".join(f"{k}=?" for k in fields) + " WHERE id=?",
                (*fields.values(), task_id),
            )

    def next_duration_file(self, stable_seconds, now):
        with self.db() as db:
            row = db.execute(
                """SELECT f.*,s.path AS source_path FROM files f JOIN sources s ON s.id=f.source_id
                WHERE f.missing=0 AND f.duration_signature IS NULL AND f.duration_retry_at<=?
                  AND f.stable_since<=? AND f.mtime_ns<=? AND f.seen_at>f.stable_since
                  AND s.enabled=1 AND s.archived=0
                  AND NOT EXISTS(SELECT 1 FROM tasks t WHERE t.file_id=f.id
                    AND t.file_signature=f.signature AND t.status='running')
                ORDER BY f.duration_retry_at,f.stable_since,f.id LIMIT 1""",
                (now, now - stable_seconds, int((now - stable_seconds) * 1e9)),
            ).fetchone()
        return dict(row) if row else None

    def save_duration(self, file_id, file_signature, duration):
        if not 0 < duration < 7 * 86400:
            raise ValueError("录像缺少有效时长")
        with self.db() as db:
            result = db.execute(
                """UPDATE files SET duration=?,duration_signature=?,duration_retry_at=0,duration_error=NULL
                WHERE id=? AND signature=? AND missing=0 AND duration_signature IS NULL
                  AND EXISTS(SELECT 1 FROM sources s WHERE s.id=files.source_id AND s.enabled=1 AND s.archived=0)""",
                (duration, file_signature, file_id, file_signature),
            )
            return bool(result.rowcount)

    def defer_duration(self, file_id, file_signature, error, now):
        with self.db() as db:
            db.execute("UPDATE files SET duration_retry_at=?,duration_error=? "
                       "WHERE id=? AND signature=? AND duration_signature IS NULL",
                       (now + 300, str(error)[-500:], file_id, file_signature))

    def update_media(self, file_id, duration, clock_kind, fingerprint, *, file_signature=None):
        with self.db() as db:
            result = db.execute(
                "UPDATE files SET duration=?,duration_signature=signature,clock_kind=?,fingerprint=?,"
                "duration_retry_at=0,duration_error=NULL WHERE id=? AND (? IS NULL OR signature=?)",
                (duration, clock_kind, fingerprint, file_id, file_signature, file_signature),
            )
            return bool(result.rowcount)

    def finish_task(self, task_id, clips, cleanup=None):
        now = time.time()
        with self.task_guard, self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            task = db.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
            current = db.execute("SELECT signature,duration,duration_signature FROM files WHERE id=?",
                                 (task["file_id"],)).fetchone()
            if task["cancel_requested"] or current[0] != task["file_signature"]:
                self._checkpoint_task(db, task_id)
                db.execute(
                    "UPDATE tasks SET status='cancelled',stage='cancelled',finished_at=? WHERE id=?",
                    (now, task_id),
                )
                return False
            db.execute("UPDATE clips SET active=0 WHERE file_id=?", (task["file_id"],))
            for clip in clips:
                keys = [
                    "id",
                    "path",
                    "thumbnail",
                    "name",
                    "camera",
                    "start_at",
                    "end_at",
                    "start",
                    "end",
                    "duration",
                    "size",
                    "audio",
                    "output_root",
                    "targets",
                ]
                clip = clip | {"output_root": json.loads(task["snapshot"])["output_path"],
                               "targets": json.dumps(normalize_targets(clip["targets"]))}
                db.execute(
                    """INSERT INTO clips(id,path,thumbnail,name,camera,start_at,end_at,start,end,duration,size,audio,output_root,targets,file_id,task_id,created_at)
                  VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET task_id=excluded.task_id,active=1,
                  size=excluded.size,duration=excluded.duration,audio=excluded.audio,output_root=excluded.output_root,targets=excluded.targets""",
                    (*[clip[k] for k in keys], task["file_id"], task_id, now),
                )
            analysis = task["analysis"]
            if current["duration_signature"] == task["file_signature"] and current["duration"]:
                analysis = json.dumps((json.loads(analysis) if analysis else {}) |
                                      {"source_duration": current["duration"]})
            self._checkpoint_task(db, task_id)
            db.execute(
                "UPDATE tasks SET status='completed',stage='done',progress=1,finished_at=?,error=NULL,analysis=? WHERE id=?",
                (now, analysis, task_id),
            )
            if cleanup and json.loads(task["rules"]).get("delete_originals", False):
                snapshot = json.loads(task["snapshot"])
                delay = json.loads(task["rules"])["cleanup_delay_minutes"] * 60
                db.execute(
                    "UPDATE original_cleanup SET status='superseded',error=NULL "
                    "WHERE file_id=? AND status='pending'", (task["file_id"],),
                )
                db.execute(
                    """INSERT OR IGNORE INTO original_cleanup
                    (task_id,file_id,file_signature,snapshot,digest,device,inode,ready_at,source_bytes,retained_bytes)
                    VALUES(?,?,?,?,?,?,?,?,?,?)""",
                    (task_id, task["file_id"], task["file_signature"], task["snapshot"], cleanup["digest"],
                     cleanup["device"], cleanup["inode"], max(now, snapshot["mtime_ns"] / 1e9) + delay,
                     snapshot["size"], sum(c["size"] for c in clips)),
                )
        self.event("info", f"处理完成，导出 {len(clips)} 个目标片段", task_id)
        return True

    def manual_cleanup_candidates(self, source_id=None, limit=2000):
        where, args = ('WHERE f.missing=0 AND f.source_id=?', [source_id]) if source_id else ('WHERE f.missing=0', [])
        with self.db() as db:
            return [dict(row) for row in db.execute(f"""SELECT f.*,s.name AS source_name,
              t.id AS task_id,t.status AS task_status,t.file_signature AS task_signature
              FROM files f JOIN sources s ON s.id=f.source_id LEFT JOIN tasks t ON t.id=
                (SELECT id FROM tasks WHERE file_id=f.id ORDER BY created_at DESC LIMIT 1)
              {where} ORDER BY CASE WHEN t.status='completed' THEN 0 ELSE 1 END,f.path LIMIT ?""",
                                                   (*args, limit + 1))]

    def create_manual_preview(self, items, skipped, truncated=False):
        now, batch_id = time.time(), uid()
        with self.db() as db:
            db.execute("DELETE FROM manual_cleanup_batches WHERE status IN ('preview','cancelled') "
                       "AND expires_at<? AND NOT EXISTS (SELECT 1 FROM manual_cleanup_jobs "
                       "WHERE batch_id=manual_cleanup_batches.id)", (now,))
            db.execute("INSERT INTO manual_cleanup_batches VALUES(?,?,?,?,?)",
                       (batch_id, now, now + 900, 'preview', json.dumps(dict(
                           items=items, skipped=skipped, truncated=truncated))))
        return self.get_manual_cleanup(batch_id)

    def get_manual_cleanup(self, batch_id):
        with self.db() as db:
            batch = db.execute('SELECT * FROM manual_cleanup_batches WHERE id=?', (batch_id,)).fetchone()
            if batch is None:
                raise KeyError('清理批次不存在，请重新预览')
            jobs = {row['file_id']: dict(row) for row in db.execute(
                'SELECT * FROM manual_cleanup_jobs WHERE batch_id=?', (batch_id,))}
        selection = json.loads(batch['selection'])
        items = []
        for item in selection['items']:
            visible = {key: value for key, value in item.items() if key != '_job'}
            job = jobs.get(item['file_id'])
            visible.update(status=job['status'] if job else 'ready', error=job['error'] if job else None)
            items.append(visible)
        pending = sum(item['status'] in ('pending', 'removing') for item in items)
        deleted = sum(item['status'] == 'deleted' for item in items)
        blocked = sum(item['status'] in ('blocked', 'changed') for item in items)
        state = batch['status']
        if state == 'confirmed' and not pending:
            state = 'completed'
        return dict(id=batch_id, created_at=batch['created_at'], expires_at=batch['expires_at'], state=state,
                    items=items, skipped=selection.get('skipped', []), truncated=selection.get('truncated', False),
                    total=len(items), total_bytes=sum(item['size'] for item in items),
                    pending=pending, deleted=deleted, blocked=blocked,
                    no_targets=sum(item['no_targets'] for item in items))

    def confirm_manual_cleanup(self, batch_id, file_ids):
        now = time.time()
        with self.task_guard, self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            batch = db.execute('SELECT * FROM manual_cleanup_batches WHERE id=?', (batch_id,)).fetchone()
            if not batch or batch['status'] != 'preview' or batch['expires_at'] <= now:
                raise ValueError('清理预览已失效，请重新预览')
            selection = json.loads(batch['selection'])
            reviewed = {item['file_id']: item for item in selection['items']}
            ids = list(dict.fromkeys(file_ids))
            if not ids or any(file_id not in reviewed for file_id in ids):
                raise ValueError('只能清理本次预览中已选择的原片，新录像不会加入')
            chosen = [reviewed[file_id] for file_id in ids]
            for item in chosen:
                job = item['_job']
                file = db.execute('SELECT f.*,s.path AS source_path,s.enabled,s.archived FROM files f '
                                  'JOIN sources s ON s.id=f.source_id WHERE f.id=?', (item['file_id'],)).fetchone()
                latest = db.execute('SELECT id,status FROM tasks WHERE file_id=? '
                                    'ORDER BY created_at DESC LIMIT 1', (item['file_id'],)).fetchone()
                if (not file or file['missing'] or file['signature'] != job['file_signature']
                        or not latest or latest['id'] != job['task_id'] or latest['status'] != 'completed'
                        or not file['enabled'] or file['archived']
                        or (Path(file['source_path']) / file['relative_path']).absolute()
                        != Path(job['snapshot']['path']).absolute()):
                    raise ValueError('原片或处理记录已变化，请重新预览后确认')
                if db.execute("SELECT 1 FROM cleanup_jobs WHERE file_id=? AND status IN ('pending','removing')",
                              (item['file_id'],)).fetchone():
                    raise ValueError('部分原片已有清理计划，请重新预览')
            for item in chosen:
                job = item['_job']
                db.execute('''INSERT INTO manual_cleanup_jobs
                  (id,batch_id,task_id,file_id,file_signature,snapshot,digest,device,inode,created_at,
                   ready_at,source_bytes,retained_bytes) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)''',
                           (uid(), batch_id, job['task_id'], item['file_id'], job['file_signature'],
                            json.dumps(job['snapshot']), job['digest'], job['device'], job['inode'],
                            now, now, item['size'], job['retained_bytes']))
            selection['items'] = chosen
            db.execute("UPDATE manual_cleanup_batches SET status='confirmed',selection=? WHERE id=?",
                       (json.dumps(selection), batch_id))
        self.event('info', f'手动清理已确认：固定清理 {len(chosen)} 个已处理原片，新增录像不加入')
        return self.get_manual_cleanup(batch_id)

    def cancel_manual_cleanup(self, batch_id):
        with self.db() as db:
            if not db.execute('SELECT 1 FROM manual_cleanup_batches WHERE id=?', (batch_id,)).fetchone():
                raise KeyError('清理批次不存在')
            db.execute("UPDATE manual_cleanup_batches SET status='cancelled' WHERE id=?", (batch_id,))
            db.execute("UPDATE manual_cleanup_jobs SET status='kept',error='本批清理已停止，原片保留' "
                       "WHERE batch_id=? AND status='pending'", (batch_id,))
        self.event('info', '手动清理已停止，尚未删除的原片继续保留')
        return self.get_manual_cleanup(batch_id)

    def manual_cleanup_active(self, batch_id):
        with self.db() as db:
            row = db.execute('SELECT status FROM manual_cleanup_batches WHERE id=?', (batch_id,)).fetchone()
        return bool(row and row[0] == 'confirmed')

    def recent_manual_cleanup(self):
        with self.db() as db:
            row = db.execute("""SELECT b.id,b.status AS state,COUNT(j.id) AS total,
              SUM(j.status IN ('pending','removing')) AS pending,SUM(j.status='deleted') AS deleted,
              SUM(j.status IN ('blocked','changed')) AS blocked FROM manual_cleanup_batches b
              JOIN manual_cleanup_jobs j ON j.batch_id=b.id WHERE b.id=(
                SELECT id FROM manual_cleanup_batches WHERE EXISTS(
                  SELECT 1 FROM manual_cleanup_jobs WHERE batch_id=manual_cleanup_batches.id)
                ORDER BY created_at DESC LIMIT 1) GROUP BY b.id""").fetchone()
        if row is None:
            return None
        result = dict(row)
        if result['state'] == 'confirmed' and not result['pending']:
            result['state'] = 'completed'
        return result

    def due_cleanup(self, now):
        with self.db() as db:
            row = db.execute(
                "SELECT * FROM cleanup_jobs WHERE status IN ('pending','removing') AND ready_at<=? "
                "ORDER BY status='removing' DESC,ready_at LIMIT 1", (now,),
            ).fetchone()
        if row is None:
            return None
        job = dict(row)
        job["snapshot"] = json.loads(job["snapshot"])
        return job

    def cleanup_clips(self, task_id):
        with self.db() as db:
            return [dict(r) for r in db.execute("SELECT * FROM clips WHERE task_id=? AND active=1", (task_id,))]

    def cleanup_state(self, task_id, status, error=None, ready_at=None, *, kind='automatic', job_id=None):
        table, key = ('manual_cleanup_jobs', 'id') if kind == 'manual' else ('original_cleanup', 'task_id')
        with self.db() as db:
            db.execute(
                f"UPDATE {table} SET status=?,error=?,ready_at=COALESCE(?,ready_at) WHERE {key}=?",
                (status, error, ready_at, job_id if kind == 'manual' else task_id),
            )

    def complete_cleanup(self, task_id, *, kind='automatic', job_id=None):
        table, key = ('manual_cleanup_jobs', 'id') if kind == 'manual' else ('original_cleanup', 'task_id')
        identity = job_id if kind == 'manual' else task_id
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            job = db.execute(f"SELECT * FROM {table} WHERE {key}=?", (identity,)).fetchone()
            db.execute(
                f"UPDATE {table} SET status='deleted',deleted_at=?,error=NULL WHERE {key}=?",
                (time.time(), identity),
            )
            db.execute(
                "UPDATE files SET missing=1 WHERE id=? AND signature=?", (job["file_id"], job["file_signature"]),
            )
        self.event("info", "原片已清理，已验证的目标片段继续保留", task_id)

    def fail_task(self, task_id, error, now=None):
        task = self.get_task(task_id)
        now = time.time() if now is None else now
        status = "retrying" if task["attempts"] < 3 else "failed"
        with self.task_guard, self.db() as db:
            self._checkpoint_task(db, task_id)
            db.execute(
                "UPDATE tasks SET status=?,stage=?,error=?,due_at=?,finished_at=? WHERE id=?",
                (
                    status,
                    "waiting" if status == "retrying" else "error",
                    error[:2000],
                    now + 30 * 2 ** task["attempts"],
                    now if status == "failed" else None,
                    task_id,
                ),
            )
        self.event("error", error[:1000], task_id)

    def cancel_task(self, task_id):
        task = self.get_task(task_id)
        if task["status"] in ("completed", "failed", "cancelled"):
            return task
        with self.task_guard, self.db() as db:
            db.execute(
                "UPDATE tasks SET cancel_requested=1,"
                "finished_at=CASE WHEN status='running' THEN finished_at ELSE ? END,"
                "status=CASE WHEN status='running' THEN status ELSE 'cancelled' END WHERE id=?",
                (time.time(), task_id),
            )
        return self.get_task(task_id)

    def interrupt_task(self, task_id, cancelled=False):
        with self.task_guard, self.db() as db:
            self._checkpoint_task(db, task_id)
            db.execute(
                "UPDATE tasks SET status=?,stage=?,progress=0,attempts=MAX(0,attempts-1),finished_at=? WHERE id=?",
                (
                    "cancelled" if cancelled else "queued",
                    "cancelled" if cancelled else "waiting",
                    time.time() if cancelled else None,
                    task_id,
                ),
            )

    def retry_task(self, task_id):
        with self.task_guard:
            return self._retry_task(task_id)

    def _retry_task(self, task_id):
        task = self.get_task(task_id)
        if task["status"] not in ("failed", "cancelled"):
            raise ValueError("仅可重试失败或取消的任务")
        file = self.get_file(task["file_id"])
        if file["missing"]:
            raise ValueError("录像不存在或已离线")
        if file["signature"] != task["file_signature"]:
            result = self.enqueue(task["file_id"], force=True)
            if result is None:
                raise ValueError("此录像已有活动任务，无需重复重试")
            return result
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT 1 FROM cleanup_jobs WHERE file_id=? AND status='removing'",
                          (task["file_id"],)).fetchone():
                raise ValueError("原片正在清理，暂时无法重试")
            if db.execute(
                "SELECT 1 FROM tasks WHERE file_id=? AND status IN ('queued','running','retrying') AND cancel_requested=0",
                (task["file_id"],),
            ).fetchone():
                raise ValueError("此录像已有活动任务，无需重复重试")
            db.execute(
                "UPDATE tasks SET status='queued',stage='waiting',progress=0,attempts=0,cancel_requested=0,due_at=0,error=NULL,finished_at=NULL WHERE id=?",
                (task_id,),
            )
            db.execute("UPDATE original_cleanup SET status='superseded',error=NULL "
                       "WHERE file_id=? AND status='pending'", (task["file_id"],))
        return self.get_task(task_id)

    def recover(self):
        with self.task_guard:
            with self.db() as db:
                running = db.execute("SELECT id FROM tasks WHERE status='running'").fetchall()
                count = len(running)
                for row in running:
                    self._checkpoint_task(db, row["id"])
                db.execute(
                    "UPDATE tasks SET status=CASE WHEN cancel_requested=1 THEN 'cancelled' ELSE 'queued' END,"
                    "stage='waiting',progress=0,attempts=MAX(0,attempts-1),"
                    "finished_at=CASE WHEN cancel_requested=1 THEN ? ELSE NULL END WHERE status='running'",
                    (time.time(),),
                )
            self._task_clocks.clear()
        if count:
            self.event("info", f"重启恢复：{count} 个中断任务已重新排队")

    def list_tasks(self, status=None, limit=50, offset=0):
        where, args = ("WHERE t.status=?", [status]) if status else ("", [])
        with self.db() as db:
            total = db.execute(f"SELECT COUNT(*) FROM tasks t {where}", args).fetchone()[0]
            rows = db.execute(
                f"""SELECT t.*,f.relative_path,s.name AS source_name,s.camera FROM tasks t
              JOIN files f ON f.id=t.file_id JOIN sources s ON s.id=f.source_id {where}
              ORDER BY t.created_at DESC LIMIT ? OFFSET ?""",
                (*args, limit, offset),
            ).fetchall()
        return dict(total=total, items=[self._task(r) for r in rows])

    def list_files(self, source_id=None, query="", limit=50, offset=0):
        where, args = ["1=1"], []
        if source_id:
            where.append("f.source_id=?")
            args.append(source_id)
        if query:
            where.append("f.relative_path LIKE ? ESCAPE '\\'")
            args.append(contains_pattern(query))
        joined = """FROM files f JOIN sources s ON s.id=f.source_id LEFT JOIN tasks t ON t.id=
          (SELECT id FROM tasks WHERE file_id=f.id ORDER BY created_at DESC LIMIT 1)
          LEFT JOIN cleanup_jobs oc ON oc.job_id=(SELECT job_id FROM cleanup_jobs
            WHERE task_id=t.id ORDER BY created_at DESC,kind='manual' DESC LIMIT 1)"""
        condition = " AND ".join(where)
        with self.db() as db:
            total = db.execute(f"SELECT COUNT(*) FROM files f WHERE {condition}", args).fetchone()[0]
            rows = db.execute(
                f"""SELECT f.*,s.name AS source_name,s.camera,t.status,t.progress,t.id AS task_id,t.error,
                t.started_at,t.processing_seconds,
                oc.status AS cleanup_status,oc.ready_at AS cleanup_at,oc.error AS cleanup_error,
                oc.deleted_at AS cleanup_deleted_at,oc.kind AS cleanup_kind
              {joined} WHERE {condition} ORDER BY f.path LIMIT ? OFFSET ?""",
                (*args, limit, offset),
            ).fetchall()
        items = []
        for row in rows:
            item = dict(row)
            if item["task_id"]:
                item["processing_seconds"] = self._processing_seconds(item | {"id": item["task_id"]})
            items.append(item)
        return dict(total=total, items=items)

    @staticmethod
    def _clip_query(day, camera, query, target):
        where, args = ["c.active=1"], []
        if day:
            parsed = date.fromisoformat(day)
            where += ["c.start_at < ?", "c.end_at > ?"]
            args += [(parsed + timedelta(days=1)).isoformat() + "T00:00:00.000", day + "T00:00:00.000"]
        if camera:
            where.append("c.camera=?")
            args.append(camera)
        if query:
            where.append("(c.name LIKE ? ESCAPE '\\' OR f.relative_path LIKE ? ESCAPE '\\')")
            args += [contains_pattern(query)] * 2
        if target is not None:
            normalize_targets([target])
            where.append("EXISTS (SELECT 1 FROM json_each(c.targets) WHERE value=?)")
            args.append(target)
        joined = "FROM clips c JOIN files f ON f.id=c.file_id JOIN tasks t ON t.id=c.task_id"
        condition = " AND ".join(where)
        return joined, condition, args

    @staticmethod
    def _clip_direction(order):
        if order not in ("asc", "desc"):
            raise ValueError("排序必须为 asc 或 desc")
        return "ASC" if order == "asc" else "DESC"

    @staticmethod
    def _clip_item(row):
        if row is None:
            return None
        item = dict(row)
        item["rules"] = json.loads(item["rules"])
        item["audio"] = bool(item["audio"])
        item["targets"] = json.loads(item["targets"])
        return item

    def list_clips(self, day=None, camera=None, query="", limit=50, offset=0, order="desc", target=None):
        direction = self._clip_direction(order)
        joined, condition, args = self._clip_query(day, camera, query, target)
        with self.db() as db:
            total = db.execute(f"SELECT COUNT(*) {joined} WHERE {condition}", args).fetchone()[0]
            rows = db.execute(
                f"""SELECT c.*,f.relative_path AS source_file,f.clock_kind,t.rules
              {joined} WHERE {condition} ORDER BY c.start_at {direction},c.id {direction} LIMIT ? OFFSET ?""",
                (*args, limit, offset),
            ).fetchall()
        return dict(total=total, items=[self._clip_item(row) for row in rows])

    def clip_navigation(self, clip_id, day=None, camera=None, query="", order="desc", target=None):
        direction = self._clip_direction(order)
        reverse = "DESC" if direction == "ASC" else "ASC"
        before, after = ("<", ">") if order == "asc" else (">", "<")
        joined, condition, args = self._clip_query(day, camera, query, target)
        select = f"SELECT c.*,f.relative_path AS source_file,f.clock_kind,t.rules {joined} WHERE {condition}"
        with self.db() as db:
            db.execute("BEGIN")
            current = db.execute(select + " AND c.id=?", (*args, clip_id)).fetchone()
            if current is None:
                raise KeyError("当前片段不在筛选结果中或已不存在")
            key = (current["start_at"], current["id"])
            total = db.execute(f"SELECT COUNT(*) {joined} WHERE {condition}", args).fetchone()[0]
            index = db.execute(
                f"SELECT COUNT(*) {joined} WHERE {condition} AND (c.start_at,c.id) {before} (?,?)",
                (*args, *key),
            ).fetchone()[0]
            previous = db.execute(
                select + f" AND (c.start_at,c.id) {before} (?,?) ORDER BY c.start_at {reverse},c.id {reverse} LIMIT 1",
                (*args, *key),
            ).fetchone()
            following = db.execute(
                select + f" AND (c.start_at,c.id) {after} (?,?) ORDER BY c.start_at {direction},c.id {direction} LIMIT 1",
                (*args, *key),
            ).fetchone()
        return dict(current=self._clip_item(current), previous=self._clip_item(previous),
                    next=self._clip_item(following), index=index, total=total)

    def get_clip(self, clip_id, include_inactive=False):
        with self.db() as db:
            row = db.execute("SELECT * FROM clips WHERE id=?" + ("" if include_inactive else " AND active=1"),
                             (clip_id,)).fetchone()
        if not row:
            raise KeyError("片段不存在")
        clip = dict(row)
        clip["targets"] = json.loads(clip["targets"])
        return clip

    def event(self, level, message, task_id=None):
        with self.db() as db:
            db.execute(
                "INSERT INTO events(at,level,message,task_id) VALUES(?,?,?,?)",
                (time.time(), level, message, task_id),
            )
            db.execute("DELETE FROM events WHERE id <= (SELECT MAX(id)-2000 FROM events)")

    def events(self, limit=50):
        with self.db() as db:
            return [dict(r) for r in db.execute("SELECT * FROM events ORDER BY id DESC LIMIT ?", (limit,))]

    def stats(self):
        with self.db() as db:
            cleanup = db.execute(
                """SELECT COALESCE(SUM(status IN ('pending','removing')),0) AS pending,
                COALESCE(SUM(status='deleted'),0) AS deleted,
                COALESCE(SUM(status IN ('pending','removing','blocked') AND error IS NOT NULL),0) AS errors,
                COALESCE(SUM(CASE WHEN status='deleted' THEN source_bytes ELSE 0 END),0) AS source_bytes,
                COALESCE(SUM(CASE WHEN status='deleted' THEN retained_bytes ELSE 0 END),0) AS retained_bytes
                FROM cleanup_jobs"""
            ).fetchone()
            files = db.execute("""SELECT COUNT(*),COALESCE(SUM(size),0),
                COALESCE(SUM(CASE WHEN duration_signature=signature THEN duration ELSE 0 END),0),
                COALESCE(SUM(duration_signature=signature),0)
                FROM files WHERE missing=0""").fetchone()
            pending = db.execute("""SELECT COUNT(*),COALESCE(SUM(size),0),
                COALESCE(SUM(CASE WHEN duration_signature=signature THEN duration ELSE 0 END),0),
                COALESCE(SUM(duration_signature=signature),0)
                FROM files f WHERE missing=0 AND COALESCE((SELECT status FROM tasks t
                  WHERE t.file_id=f.id AND t.file_signature=f.signature
                  ORDER BY t.created_at DESC LIMIT 1),'waiting')!='completed'""").fetchone()
            clips = db.execute(
                "SELECT COUNT(*),COALESCE(SUM(duration),0),COALESCE(SUM(size),0) FROM clips WHERE active=1"
            ).fetchone()
            processed = db.execute("""WITH history AS (
                SELECT t.file_id,t.file_signature,
                  MAX(CAST(json_extract(t.snapshot,'$.size') AS INTEGER)) AS size,
                  MAX(COALESCE(json_extract(t.analysis,'$.source_duration'),
                      json_extract(t.snapshot,'$.duration'),
                      CASE WHEN f.duration_signature=t.file_signature THEN f.duration END)) AS duration
                FROM tasks t JOIN files f ON f.id=t.file_id WHERE t.status='completed'
                GROUP BY t.file_id,t.file_signature)
                SELECT COUNT(*),COALESCE(SUM(duration),0),COALESCE(SUM(size),0),COUNT(duration)
                FROM history""").fetchone()
            counts = {r[0]: r[1] for r in db.execute("SELECT status,COUNT(*) FROM tasks GROUP BY status")}
        return dict(
            files=files[0],
            source_bytes=files[1],
            source_seconds=files[2],
            source_duration_known=files[3],
            source_duration_pending=files[0] - files[3],
            pending_files=pending[0],
            pending_bytes=pending[1],
            pending_seconds=pending[2],
            pending_duration_known=pending[3],
            pending_duration_pending=pending[0] - pending[3],
            clips=clips[0],
            keep_seconds=clips[1],
            export_bytes=clips[2],
            processed_files=processed[0],
            analyzed_seconds=processed[1],
            processed_bytes=processed[2],
            processed_duration_known=processed[3],
            processed_duration_pending=processed[0] - processed[3],
            tasks=counts,
            cleanup=dict(cleanup) | {"net_bytes": cleanup["source_bytes"] - cleanup["retained_bytes"]},
        )

    def cameras(self):
        with self.db() as db:
            return [
                r[0]
                for r in db.execute(
                    "SELECT camera FROM sources WHERE archived=0 UNION SELECT camera FROM clips WHERE active=1 ORDER BY camera"
                )
            ]
