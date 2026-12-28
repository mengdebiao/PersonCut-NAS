import tempfile
import unittest
from pathlib import Path

from personcut.store import Store


class HistoryStatsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.temp.name) / "personcut.db")
        self.source = self.store.save_source(dict(name="测试", camera="TEST", path="/camera",
                                                   output_path="/out", enabled=True, recursive=True))

    def tearDown(self):
        self.temp.cleanup()

    def observe(self, name, size, mtime=100):
        return self.store.observe_file(self.source["id"], name, "/camera/" + name, size, mtime, 1000)

    def complete(self, file, duration):
        task = self.store.enqueue(file["id"], force=True) or self.store.claim_task()
        self.store.update_media(file["id"], duration, "estimated", "hash", file_signature=file["signature"])
        self.store.update_task(task["id"], analysis=dict(frames=1, target_frames=0, target_times={"person": []}, segments=[]))
        self.store.finish_task(task["id"], [])
        return task

    def test_cleaned_original_stays_in_history_and_not_in_pending(self):
        file = self.observe("completed.mp4", 1024)
        self.complete(file, 120)
        with self.store.db() as db:
            db.execute("UPDATE files SET missing=1 WHERE id=?", (file["id"],))
        stats = self.store.stats()
        self.assertEqual(stats["files"], 0)
        self.assertEqual(stats.get("pending_files"), 0)
        self.assertEqual(stats["processed_files"], 1)
        self.assertEqual(stats.get("processed_bytes"), 1024)
        self.assertEqual(stats["analyzed_seconds"], 120)

    def test_pending_excludes_completed_and_keeps_partial_duration_coverage(self):
        self.complete(self.observe("completed.mp4", 100), 500)
        known = self.observe("known.mp4", 200)
        self.store.update_media(known["id"], 60, "estimated", "hash")
        self.observe("unknown.mp4", 300)
        offline = self.observe("offline.mp4", 400)
        with self.store.db() as db:
            db.execute("UPDATE files SET missing=1 WHERE id=?", (offline["id"],))
        stats = self.store.stats()
        self.assertEqual(stats.get("pending_files"), 2)
        self.assertEqual(stats.get("pending_bytes"), 500)
        self.assertEqual(stats.get("pending_seconds"), 60)
        self.assertEqual(stats.get("pending_duration_known"), 1)
        self.assertEqual(stats.get("pending_duration_pending"), 1)

    def test_recheck_is_pending_without_counting_original_twice(self):
        file = self.observe("recheck.mp4", 1024)
        self.complete(file, 120)
        self.store.enqueue(file["id"], force=True)
        self.assertEqual(self.store.stats().get("pending_files"), 1)
        task = self.store.claim_task()
        self.store.finish_task(task["id"], [])
        stats = self.store.stats()
        self.assertEqual(stats.get("pending_files"), 0)
        self.assertEqual(stats["processed_files"], 1)
        self.assertEqual(stats.get("processed_bytes"), 1024)
        self.assertEqual(stats["analyzed_seconds"], 120)

    def test_replaced_file_keeps_previous_generation_size_and_duration(self):
        first = self.observe("replaced.mp4", 1024)
        self.complete(first, 120)
        second = self.observe("replaced.mp4", 2048, mtime=200)
        stats = self.store.stats()
        self.assertEqual(stats.get("pending_files"), 1)
        self.assertEqual(stats["processed_files"], 1)
        self.assertEqual(stats.get("processed_bytes"), 1024)
        self.assertEqual(stats["analyzed_seconds"], 120)
        self.complete(second, 240)
        stats = self.store.stats()
        self.assertEqual(stats["processed_files"], 2)
        self.assertEqual(stats.get("processed_bytes"), 3072)
        self.assertEqual(stats["analyzed_seconds"], 360)
        reopened = Store(self.store.path)
        self.assertEqual(reopened.stats(), stats)

    def test_empty_statistics_and_failed_task_do_not_add_history(self):
        empty = self.store.stats()
        self.assertEqual(empty.get("processed_bytes"), 0)
        self.assertEqual(empty.get("pending_files"), 0)
        file = self.observe("failed.mp4", 4096)
        self.store.enqueue(file["id"])
        task = self.store.claim_task()
        self.store.update_media(file["id"], 300, "estimated", "hash")
        self.store.fail_task(task["id"], "测试失败")
        stats = self.store.stats()
        self.assertEqual(stats["processed_files"], 0)
        self.assertEqual(stats.get("processed_bytes"), 0)
        self.assertEqual(stats.get("pending_files"), 1)


if __name__ == "__main__":
    unittest.main()
