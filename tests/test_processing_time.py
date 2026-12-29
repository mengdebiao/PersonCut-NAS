"""Processing time counts active attempts, never queue delays or service downtime."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from personcut.store import Store


class ProcessingTimeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = Store(Path(self.temp.name) / "personcut.db")
        self.source = self.store.save_source(dict(name="测试", camera="儿童房", path="/camera",
                                                  output_path="/out", enabled=True, recursive=True))
        self.file = self.store.observe_file(self.source["id"], "sample.mp4", "/camera/sample.mp4", 1024, 1, 1)
        self.task = self.store.enqueue(self.file["id"])
        self.seconds = 100.0
        self.wall = 1000.0
        self.addCleanup(patch.stopall)
        patch("personcut.store.time.monotonic", side_effect=lambda: self.seconds).start()
        patch("personcut.store.time.time", side_effect=lambda: self.wall).start()

    def elapsed(self):
        return self.store.get_task(self.task["id"])["processing_seconds"]

    def claim(self):
        return self.store.claim_task(now=10**12)

    def test_queue_is_free_and_all_views_show_live_and_final_time(self):
        self.seconds += 60
        self.assertEqual(self.elapsed(), 0)
        self.assertIsNone(self.store.get_task(self.task["id"])["started_at"])
        self.claim()
        self.seconds += 142.25
        self.assertEqual(self.elapsed(), 142.25)
        self.assertEqual(self.store.list_tasks()["items"][0]["processing_seconds"], 142.25)
        self.assertEqual(self.store.list_files()["items"][0]["processing_seconds"], 142.25)
        self.store.update_task(self.task["id"], progress=0.5)
        self.seconds += 17.75
        self.store.finish_task(self.task["id"], [])
        self.seconds += 86400
        self.assertEqual(self.elapsed(), 160)
        self.assertEqual(Store(self.store.path).get_task(self.task["id"])["processing_seconds"], 160)

    def test_pause_resume_excludes_pause_and_retains_first_start(self):
        self.claim()
        started = self.store.get_task(self.task["id"])["started_at"]
        self.seconds += 10
        self.store.interrupt_task(self.task["id"])
        self.seconds += 3600
        self.assertEqual(self.elapsed(), 10)
        self.wall += 3600
        self.claim()
        self.seconds += 5
        self.store.finish_task(self.task["id"], [])
        self.assertEqual(self.elapsed(), 15)
        self.assertEqual(self.store.get_task(self.task["id"])["started_at"], started)

    def test_auto_and_manual_retries_accumulate_only_work(self):
        for attempt in range(3):
            self.claim()
            self.seconds += attempt + 1
            self.store.fail_task(self.task["id"], "测试失败")
            self.seconds += 1000
            self.assertEqual(self.elapsed(), sum(range(1, attempt + 2)))
        self.assertEqual(self.store.get_task(self.task["id"])["status"], "failed")
        self.store.retry_task(self.task["id"])
        self.assertEqual(self.elapsed(), 6)
        self.seconds += 1000
        self.claim()
        self.assertIsNone(self.store.get_task(self.task["id"])["finished_at"])
        self.seconds += 4
        self.store.finish_task(self.task["id"], [])
        self.assertEqual(self.elapsed(), 10)

    def test_cancellation_stops_timer_after_worker_acknowledges(self):
        self.claim()
        self.seconds += 3
        self.store.cancel_task(self.task["id"])
        self.seconds += 2
        self.store.interrupt_task(self.task["id"], cancelled=True)
        self.seconds += 1000
        self.assertEqual(self.elapsed(), 5)
        self.store.retry_task(self.task["id"])
        self.store.cancel_task(self.task["id"])
        self.assertEqual(self.elapsed(), 5)

    def test_cancellation_at_publication_keeps_time(self):
        self.claim()
        self.seconds += 7
        self.store.cancel_task(self.task["id"])
        self.assertFalse(self.store.finish_task(self.task["id"], []))
        self.seconds += 1000
        self.assertEqual(self.elapsed(), 7)

    def test_changed_original_stops_time_without_publishing(self):
        self.claim()
        self.seconds += 8
        self.store.observe_file(self.source["id"], "sample.mp4", "/camera/sample.mp4", 2048, 2, 2)
        self.assertFalse(self.store.finish_task(self.task["id"], []))
        self.seconds += 1000
        self.assertEqual(self.elapsed(), 8)

    def test_recheck_starts_new_timer(self):
        self.claim()
        self.seconds += 20
        self.store.finish_task(self.task["id"], [])
        previous = self.task
        self.task = self.store.enqueue(self.file["id"], force=True)
        self.assertNotEqual(self.task["id"], previous["id"])
        self.assertEqual(self.elapsed(), 0)
        self.claim()
        self.seconds += 2
        self.store.finish_task(self.task["id"], [])
        self.assertEqual(self.elapsed(), 2)
        self.assertEqual(self.store.get_task(previous["id"])["processing_seconds"], 20)

    def test_restart_uses_saved_checkpoint_without_counting_downtime(self):
        self.claim()
        self.seconds += 12
        self.store.update_task(self.task["id"], progress=0.25)
        self.seconds += 5
        self.store = Store(self.store.path)
        self.seconds += 86400
        self.store.recover()
        self.assertEqual(self.elapsed(), 12)
        self.claim()
        self.seconds += 3
        self.store.finish_task(self.task["id"], [])
        self.assertEqual(self.elapsed(), 15)

    def test_recovery_in_same_process_preserves_current_attempt(self):
        self.claim()
        self.seconds += 9
        self.store.recover()
        self.seconds += 1000
        self.assertEqual(self.elapsed(), 9)
        self.claim()
        self.seconds += 1
        self.store.finish_task(self.task["id"], [])
        self.assertEqual(self.elapsed(), 10)

    def test_wall_clock_adjustments_do_not_change_processing_time(self):
        self.claim()
        self.seconds += 7
        self.wall -= 86400
        self.assertEqual(self.elapsed(), 7)
        self.seconds += 3
        self.wall += 172800
        self.store.finish_task(self.task["id"], [])
        self.assertEqual(self.elapsed(), 10)

    def test_multiple_progress_checkpoints_do_not_double_count(self):
        self.claim()
        for index in range(5):
            self.seconds += 2
            self.store.update_task(self.task["id"], progress=index / 5)
        self.store.finish_task(self.task["id"], [])
        self.assertEqual(self.elapsed(), 10)

    def test_timer_belongs_to_one_task_and_unprocessed_file_has_none(self):
        self.claim()
        self.seconds += 10
        self.store.finish_task(self.task["id"], [])
        file = self.store.observe_file(self.source["id"], "second.mp4", "/camera/second.mp4", 1024, 1, 1)
        unprocessed = next(row for row in self.store.list_files()["items"] if row["id"] == file["id"])
        self.assertIsNone(unprocessed["processing_seconds"])
        self.store.enqueue(file["id"])
        second = self.claim()
        self.seconds += 4
        self.assertEqual(self.elapsed(), 10)
        self.assertEqual(self.store.get_task(second["id"])["processing_seconds"], 4)


if __name__ == "__main__":
    unittest.main()
