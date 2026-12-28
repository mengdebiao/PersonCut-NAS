import os
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from personcut.config import Config
from personcut.store import Store
from personcut.worker import Runtime


class OriginalCleanupTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.recordings = self.root / "recordings"
        self.recordings.mkdir()
        self.path = self.recordings / "00_20261028120000_20261028120002.mp4"
        subprocess.run(
            ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=160x90:rate=10",
             "-t", "2", "-c:v", "libx264", str(self.path)], check=True,
        )
        self.store = Store(self.root / "data" / "state.db")
        self.store.set_settings(self.store.settings() | {"delete_originals": True})
        source = self.store.save_source(dict(name='测试', camera='00', path=str(self.recordings), enabled=True, recursive=True, output_path=str((self.root / "out").resolve())))
        self.source_id = source["id"]
        stat = self.path.stat()
        self.file = self.store.observe_file(
            source["id"], self.path.name, str(self.path), stat.st_size, stat.st_mtime_ns, 0
        )
        self.config = Config(data=self.root / 'data', workers=False, storage_root=self.root)
        self.runtime = Runtime(self.config, self.store)
        # Only replace slow ML prediction; source files, SQLite and FFmpeg exports stay real.
        self.runtime.analyzer = SimpleNamespace(analyze=lambda *args, **kwargs: dict(
            frames=2, reviewed_frames=2, target_frames=1, target_times={"person": [0]}, segments=[(0, 1)]
        ))

    def tearDown(self):
        self.temp.cleanup()

    def process(self, rules=None):
        self.store.enqueue(self.file["id"], rules=rules)
        task = self.store.claim_task()
        self.runtime.process(task)
        return self.store.get_task(task["id"])

    def cleanup(self):
        self.runtime.cleanup_originals(now=time.time() + 3700)

    def test_success_schedules_cleanup_after_validated_exports(self):
        task = self.process()
        self.assertEqual(task["status"], "completed")
        self.assertTrue(self.path.exists())
        self.assertEqual(self.store.list_files()["items"][0].get("cleanup_status"), "pending")
        clips = self.store.list_clips()["items"]
        self.assertEqual(len(clips), 1)
        exported = self.root / "out" / clips[0]["path"]
        before = exported.read_bytes()
        self.cleanup()
        self.assertFalse(self.path.exists())
        self.assertEqual(exported.read_bytes(), before)
        self.assertEqual(self.store.list_files()["items"][0]["cleanup_status"], "deleted")

    def test_export_directory_has_only_mp4_and_internal_data_survives_recheck(self):
        self.assertEqual(self.process()["status"], "completed")
        clip = self.store.list_clips()["items"][0]
        output = self.root / "out"
        self.assertEqual([path for path in output.rglob("*") if path.is_file()], [output / clip["path"]])
        thumbnail = self.config.data / clip["thumbnail"]
        self.assertTrue(thumbnail.is_file())
        video_mtime = (output / clip["path"]).stat().st_mtime_ns
        thumbnail.unlink()
        self.store.enqueue(self.file["id"], force=True)
        self.runtime.process(self.store.claim_task())
        self.assertEqual((output / clip["path"]).stat().st_mtime_ns, video_mtime)
        self.assertTrue(thumbnail.is_file())
        self.cleanup()
        self.assertFalse(self.path.exists())

    def test_missing_internal_export_record_keeps_original(self):
        self.assertEqual(self.process()["status"], "completed")
        records = list(self.config.data.rglob("*.json"))
        self.assertEqual(len(records), 1)
        records[0].unlink()
        self.cleanup()
        self.assertTrue(self.path.exists())
        self.assertEqual(self.store.stats()["cleanup"]["errors"], 1)

    def test_default_policy_keeps_original_until_the_switch_is_enabled(self):
        from personcut.config import DEFAULTS

        self.store.set_settings(DEFAULTS.copy())
        self.process()
        self.cleanup()
        self.assertTrue(self.path.exists())
        self.assertEqual(self.store.stats()["cleanup"]["pending"], 0)

    def test_enabling_cleanup_only_affects_new_tasks(self):
        self.store.set_settings(self.store.settings() | {"delete_originals": False})
        self.process()
        self.store.set_settings(self.store.settings() | {"delete_originals": True})
        self.cleanup()
        self.assertTrue(self.path.exists())
        self.assertEqual(self.store.stats()["cleanup"]["pending"], 0)
        self.store.enqueue(self.file["id"], force=True)
        self.runtime.process(self.store.claim_task())
        self.cleanup()
        self.assertFalse(self.path.exists())

    def test_no_person_releases_original_without_creating_empty_video(self):
        self.runtime.analyzer.analyze = lambda *args, **kwargs: dict(
            frames=2, reviewed_frames=2, target_frames=0, target_times={"person": []}, segments=[]
        )
        self.assertEqual(self.process()["status"], "completed")
        self.cleanup()
        self.assertFalse(self.path.exists())
        self.assertEqual(self.store.list_clips()["total"], 0)
        self.assertEqual(self.store.stats()["cleanup"]["source_bytes"], self.file["size"])

    def test_missing_or_inconsistent_target_records_keep_original(self):
        self.runtime.analyzer.analyze = lambda *args, **kwargs: dict(
            frames=2, reviewed_frames=2, target_frames=0, target_times={"person": []}, segments=[])
        task = self.process()
        self.assertEqual(task["status"], "completed")
        self.store.update_task(task["id"], analysis=dict(
            frames=2, reviewed_frames=2, target_frames=0, target_times={"animal": [1]}, segments=[]))
        self.cleanup()
        self.assertTrue(self.path.exists(), "invalid target records cannot authorize deleting originals")
        self.assertEqual(self.store.stats()["cleanup"]["errors"], 1)

    def test_keep_policy_does_not_schedule_or_delete_original(self):
        self.process(self.store.settings() | {"delete_originals": False})
        self.cleanup()
        self.assertTrue(self.path.exists())
        self.assertEqual(self.store.stats()["cleanup"]["pending"], 0)

    def test_cleanup_waits_for_the_observation_delay(self):
        self.process()
        self.runtime.cleanup_originals(now=time.time() + 59 * 60)
        self.assertTrue(self.path.exists())
        self.assertEqual(self.store.stats()["cleanup"]["pending"], 1)

    def test_recheck_cancels_the_previous_cleanup_before_processing(self):
        old = self.process()
        queued = self.store.enqueue(self.file["id"], force=True)
        self.cleanup()
        self.assertTrue(self.path.exists(), "a queued recheck must retain its original")
        self.assertEqual(self.store.get_task(queued["id"])["status"], "queued")
        with self.store.db() as db:
            status = db.execute("SELECT status FROM original_cleanup WHERE task_id=?", (old["id"],)).fetchone()[0]
        self.assertEqual(status, "superseded")

    def test_retry_rejects_an_original_that_was_cleaned(self):
        old = self.process()
        self.cleanup()
        with self.store.db() as db:
            db.execute("UPDATE tasks SET status='cancelled' WHERE id=?", (old["id"],))
        with self.assertRaisesRegex(ValueError, "离线"):
            self.store.retry_task(old["id"])
        self.assertEqual(self.store.get_task(old["id"])["status"], "cancelled")

    def test_retry_rejects_an_original_being_captured_for_cleanup(self):
        old = self.process()
        with self.store.db() as db:
            db.execute("UPDATE tasks SET status='cancelled' WHERE id=?", (old["id"],))
            db.execute("UPDATE original_cleanup SET status='removing' WHERE task_id=?", (old["id"],))
        with self.assertRaisesRegex(ValueError, "正在清理"):
            self.store.retry_task(old["id"])
        self.assertEqual(self.store.get_task(old["id"])["status"], "cancelled")

    def test_retry_cancels_a_previous_pending_cleanup(self):
        old = self.process()
        with self.store.db() as db:
            db.execute("UPDATE tasks SET status='cancelled' WHERE id=?", (old["id"],))
        self.store.retry_task(old["id"])
        with self.store.db() as db:
            status = db.execute("SELECT status FROM original_cleanup WHERE task_id=?", (old["id"],)).fetchone()[0]
        self.assertEqual(status, "superseded")
        self.cleanup()
        self.assertTrue(self.path.exists())

    def test_cleanup_and_recheck_cannot_capture_the_same_original(self):
        self.process()
        captured, release, queued = threading.Event(), threading.Event(), threading.Event()
        outcomes, errors = [], []
        from personcut.cleanup import probe as real_probe

        def hold_export_check(path):
            captured.set()
            if not release.wait(5):
                raise RuntimeError("test did not release cleanup")
            return real_probe(path)

        def enqueue():
            try:
                outcomes.append(self.store.enqueue(self.file["id"], force=True))
            except ValueError as exc:
                errors.append(str(exc))
            finally:
                queued.set()

        with patch("personcut.cleanup.probe", side_effect=hold_export_check):
            cleaner = threading.Thread(target=self.cleanup)
            cleaner.start()
            submitter = None
            try:
                self.assertTrue(captured.wait(5))
                submitter = threading.Thread(target=enqueue)
                submitter.start()
                self.assertFalse(queued.wait(0.2), "enqueue must wait for the cleanup capture")
            finally:
                release.set()
                cleaner.join(5)
                if submitter:
                    submitter.join(5)
        self.assertFalse(self.path.exists())
        self.assertEqual(outcomes, [])
        self.assertEqual(len(errors), 1)
        self.assertEqual(self.store.list_tasks(status="queued")["total"], 0)

    def test_corrupt_export_keeps_original_and_reports_cleanup_error(self):
        self.process()
        clip = self.store.list_clips()["items"][0]
        (self.root / "out" / clip["path"]).write_bytes(b"corrupt")
        self.cleanup()
        self.assertTrue(self.path.exists())
        self.assertEqual(self.store.stats()["cleanup"]["errors"], 1)

    def test_source_growth_after_completion_keeps_the_new_file(self):
        self.process()
        with self.path.open("ab") as stream:
            stream.write(b"camera continues writing")
        self.cleanup()
        self.assertTrue(self.path.exists())
        self.assertTrue(self.path.read_bytes().endswith(b"camera continues writing"))
        self.assertEqual(self.store.stats()["cleanup"]["deleted"], 0)

    def test_same_size_and_mtime_content_change_is_not_deleted(self):
        self.process()
        stat = self.path.stat()
        data = bytearray(self.path.read_bytes())
        data[-1] ^= 1
        self.path.write_bytes(data)
        os.utime(self.path, ns=(stat.st_atime_ns, stat.st_mtime_ns))
        self.cleanup()
        self.assertEqual(self.path.read_bytes(), data)
        self.assertEqual(self.store.stats()["cleanup"]["deleted"], 0)

    def test_replaced_inode_with_identical_bytes_is_not_deleted(self):
        self.process()
        stat = self.path.stat()
        replacement = self.recordings / "new-file"
        replacement.write_bytes(self.path.read_bytes())
        os.utime(replacement, ns=(stat.st_atime_ns, stat.st_mtime_ns))
        os.replace(replacement, self.path)
        self.cleanup()
        self.assertTrue(self.path.exists())
        self.assertEqual(self.store.stats()["cleanup"]["deleted"], 0)

    def test_symlink_replacement_cannot_delete_another_file(self):
        self.process()
        outside = self.root / "outside.mp4"
        outside.write_bytes(b"must remain")
        self.path.unlink()
        self.path.symlink_to(outside)
        self.cleanup()
        self.assertEqual(outside.read_bytes(), b"must remain")
        self.assertTrue(self.path.is_symlink())

    def test_global_disable_stops_pending_cleanup(self):
        self.process()
        self.store.set_settings(self.store.settings() | {"delete_originals": False})
        self.cleanup()
        self.assertTrue(self.path.exists())

    def test_pause_stops_pending_cleanup(self):
        self.process()
        self.store.set_paused(True)
        self.cleanup()
        self.assertTrue(self.path.exists())

    def test_removed_source_stops_pending_cleanup(self):
        self.process()
        self.store.archive_source(self.source_id)
        self.cleanup()
        self.assertTrue(self.path.exists())

    def test_moved_source_configuration_keeps_the_old_directory_original(self):
        self.process()
        new_root = self.recordings / "new-source"
        new_root.mkdir()
        self.store.save_source(dict(name='测试', camera='00', path=str(new_root), enabled=True, recursive=True,
                                    output_path=str(self.root / 'out')), self.source_id)
        self.cleanup()
        self.assertTrue(self.path.exists())
        self.assertEqual(self.store.stats()["cleanup"]["deleted"], 0)

    def test_restart_can_resume_pending_cleanup(self):
        self.process()
        self.runtime = Runtime(self.config, Store(self.store.path))
        self.cleanup()
        self.assertFalse(self.path.exists())
        self.assertEqual(self.store.list_clips()["total"], 1)

    def test_analysis_failure_keeps_original_without_cleanup(self):
        def fail(*args):
            raise RuntimeError("incomplete decoding")
        self.runtime.analyzer.analyze = fail
        with self.assertLogs("personcut", level="ERROR"):
            self.assertEqual(self.process()["status"], "retrying")
        self.cleanup()
        self.assertTrue(self.path.exists())
        self.assertEqual(self.store.stats()["cleanup"]["pending"], 0)

    def test_export_failure_keeps_original_without_cleanup(self):
        def fail(*args):
            raise RuntimeError("export failed")
        with patch("personcut.worker.Exporter.export", side_effect=fail), self.assertLogs("personcut", level="ERROR"):
            self.assertEqual(self.process()["status"], "retrying")
        self.cleanup()
        self.assertTrue(self.path.exists())
        self.assertEqual(self.store.stats()["cleanup"]["pending"], 0)

    def test_missing_cleanup_authorization_never_deletes_original(self):
        rules = {k: v for k, v in self.store.settings().items() if k not in {"delete_originals", "cleanup_delay_minutes"}}
        self.process(rules)
        self.cleanup()
        self.assertTrue(self.path.exists())

    def test_space_counter_subtracts_retained_exports(self):
        self.process()
        retained = sum(c["size"] for c in self.store.list_clips()["items"])
        self.cleanup()
        cleanup = self.store.stats()["cleanup"]
        self.assertEqual(cleanup["source_bytes"], self.file["size"])
        self.assertEqual(cleanup["retained_bytes"], retained)
        self.assertEqual(cleanup["net_bytes"], self.file["size"] - retained)

    def test_read_only_source_directory_reports_error_and_keeps_original(self):
        if os.getuid() == 0:
            self.skipTest("root can bypass directory permissions")
        self.process()
        os.chmod(self.recordings, 0o500)
        try:
            self.cleanup()
            self.assertTrue(self.path.exists())
            self.assertEqual(self.store.stats()["cleanup"]["errors"], 1)
        finally:
            os.chmod(self.recordings, 0o700)

    def test_interrupt_after_capture_restores_original(self):
        self.process()
        data = self.path.read_bytes()
        rename = os.rename
        def pause_after_rename(*args, **kwargs):
            rename(*args, **kwargs)
            self.store.set_paused(True)
        with patch("personcut.cleanup.os.rename", side_effect=pause_after_rename):
            self.cleanup()
        self.assertEqual(self.path.read_bytes(), data)
        self.assertEqual(list(self.recordings.glob(".personcut-cleanup-*")), [])
        self.assertEqual(self.store.stats()["cleanup"]["deleted"], 0)

    def test_new_camera_file_created_after_capture_is_preserved(self):
        self.process()
        rename = os.rename
        def create_after_rename(*args, **kwargs):
            rename(*args, **kwargs)
            self.path.write_bytes(b"new camera generation")
        with patch("personcut.cleanup.os.rename", side_effect=create_after_rename):
            self.cleanup()
        self.assertEqual(self.path.read_bytes(), b"new camera generation")
        self.assertEqual(self.store.stats()["cleanup"]["deleted"], 1)

    def test_restart_after_capture_completes_the_recorded_deletion(self):
        self.process()
        rename = os.rename
        def crash_after_rename(*args, **kwargs):
            rename(*args, **kwargs)
            raise SystemExit("simulated process crash")
        with patch("personcut.cleanup.os.rename", side_effect=crash_after_rename):
            with self.assertRaises(SystemExit):
                self.cleanup()
        self.assertFalse(self.path.exists())
        self.assertEqual(len(list(self.recordings.glob(".personcut-cleanup-*"))), 1)
        self.runtime = Runtime(self.config, Store(self.store.path))
        self.cleanup()
        self.assertEqual(list(self.recordings.glob(".personcut-cleanup-*")), [])
        self.assertEqual(self.store.stats()["cleanup"]["deleted"], 1)

    def test_disable_after_capture_restores_original(self):
        self.process()
        data = self.path.read_bytes()
        rename = os.rename
        def crash_after_rename(*args, **kwargs):
            rename(*args, **kwargs)
            raise SystemExit("simulated process crash")
        with patch("personcut.cleanup.os.rename", side_effect=crash_after_rename):
            with self.assertRaises(SystemExit):
                self.cleanup()
        self.store.set_settings(self.store.settings() | {"delete_originals": False})
        self.runtime = Runtime(self.config, Store(self.store.path))
        self.cleanup()
        self.assertEqual(self.path.read_bytes(), data)
        self.assertEqual(self.store.stats()["cleanup"]["deleted"], 0)

    def test_database_error_after_unlink_is_recovered_without_double_counting(self):
        self.process()
        with patch.object(self.store, "complete_cleanup", side_effect=RuntimeError("database interrupted")):
            self.cleanup()
        self.assertFalse(self.path.exists())
        self.runtime = Runtime(self.config, Store(self.store.path))
        self.runtime.cleanup_originals(now=time.time() + 4100)
        self.runtime.cleanup_originals(now=time.time() + 4100)
        self.assertEqual(self.store.stats()["cleanup"]["deleted"], 1)


if __name__ == "__main__":
    unittest.main()
