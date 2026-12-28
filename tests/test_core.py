import importlib.util
import os
import tempfile
import unittest
from pathlib import Path


class CoreTests(unittest.TestCase):
    def test_production_core_exists(self):
        self.assertIsNotNone(importlib.util.find_spec("personcut"), "生产模块尚未实现")

    def test_probe_hit_recovers_independent_event_and_reuses_prediction(self):
        from personcut.logic import CascadeWindow

        window = CascadeWindow(radius=2, probe_every=5)
        reviewed, detected = [], []
        for i in range(12):

            def high(frame):
                reviewed.append(frame)
                return frozenset({"person"} if frame in (3, 5, 6) else set())

            detected.extend(window.push(i, frozenset(), i, high))
        detected.extend(window.finish(high))
        self.assertEqual([i for i, hit in detected if hit], [3, 5, 6])
        self.assertEqual(sorted(reviewed), [0, 3, 4, 5, 6, 7, 10])
        self.assertEqual(len(reviewed), len(set(reviewed)))
        self.assertLessEqual(window.peak_pending, 3)

    def test_tiny_hit_reviews_both_sides_and_union(self):
        from personcut.logic import CascadeWindow

        w = CascadeWindow(2, 0)
        calls, result = [], []

        def high(i):
            calls.append(i)
            return frozenset({"person"} if i == 2 else set())

        for i in range(9):
            result.extend(w.push(i, frozenset({"person"} if i == 4 else set()), i, high))
        result.extend(w.finish(high))
        self.assertEqual(calls, [2, 3, 4, 5, 6])
        self.assertEqual([i for i, hit in result if hit], [2, 4])

    def test_windows_match_independent_oracle_at_all_boundaries(self):
        import random

        from personcut.logic import CascadeWindow

        rng = random.Random(47)
        for radius in range(6):
            for interval in (0, 1, 3, 10):
                low = [rng.random() < 0.15 for _ in range(31)]
                high = [rng.random() < 0.2 for _ in range(31)]
                probes = {i for i in range(31) if interval and i % interval == 0}
                triggers = {i for i in range(31) if low[i] or i in probes and high[i]}
                selected = probes | {
                    j for i in triggers for j in range(max(0, i - radius), min(31, i + radius + 1))
                }
                called = []
                result = []
                window = CascadeWindow(radius, interval)

                def detect(i, calls=called, values=high):
                    calls.append(i)
                    return frozenset({"person"} if values[i] else set())

                for i in range(31):
                    result.extend(window.push(i, frozenset({"person"} if low[i] else set()), i, detect))
                result.extend(window.finish(detect))
                self.assertEqual(set(called), selected)
                self.assertEqual(len(called), len(selected))
                self.assertEqual(
                    [bool(hit) for _, hit in result], [low[i] or i in selected and high[i] for i in range(31)]
                )

    def test_concurrent_requests_create_and_claim_one_task(self):
        from concurrent.futures import ThreadPoolExecutor

        from personcut.store import Store

        with tempfile.TemporaryDirectory() as tmp:
            s = Store(Path(tmp) / "state.db")
            source = s.save_source(dict(name='x', camera='x', path='/recordings', enabled=True, recursive=True, output_path="/out"))
            f = s.observe_file(source["id"], "a.mp4", "/recordings/a.mp4", 3, 9, 10)
            with ThreadPoolExecutor(max_workers=8) as pool:
                queued = list(pool.map(lambda _: s.enqueue(f["id"], force=True), range(8)))
                claimed = list(pool.map(lambda _: s.claim_task(), range(8)))
            self.assertEqual(sum(t is not None for t in queued), 1)
            self.assertEqual(sum(t is not None for t in claimed), 1)

    def test_retry_cannot_duplicate_a_new_active_task_for_the_same_file(self):
        from personcut.store import Store

        with tempfile.TemporaryDirectory() as tmp:
            s = Store(Path(tmp) / "state.db")
            src = s.save_source(dict(name='x', camera='x', path='/recordings', enabled=True, recursive=True, output_path="/out"))
            f = s.observe_file(src["id"], "a.mp4", "/recordings/a.mp4", 3, 9, 10)
            old = s.enqueue(f["id"])
            s.cancel_task(old["id"])
            active = s.enqueue(f["id"], force=True)
            with self.assertRaises(ValueError):
                s.retry_task(old["id"])
            self.assertEqual(s.get_task(active["id"])["status"], "queued")

    def test_segments_clamp_and_merge(self):
        from personcut.logic import segments_from_hits

        self.assertEqual(segments_from_hits([0, 2, 7, 8.8], 9, 1, 2, 1), [(0, 4), (6, 9)])
        self.assertEqual(segments_from_hits([], 9, 1, 2, 1), [])

    def test_default_retention_merges_twenty_second_gaps_and_clamps_file_edges(self):
        from personcut.logic import segments_from_hits

        # Padding puts the first gap exactly at 20 s and the next at 20.001 s.
        self.assertEqual(
            segments_from_hits([0, 26, 52.001, 60], 60), [(0, 29), (49.001, 60)]
        )

    def test_long_unicode_prefix_fits_filesystem_limit(self):
        from datetime import datetime

        from personcut.logic import clip_identity

        _, _, name, _ = clip_identity("摄像头" * 30, datetime(2026, 10, 28), 0, 1)
        self.assertLessEqual(len(name.encode()), 255)

    def test_removed_source_can_be_added_again_without_losing_history(self):
        from personcut.store import Store

        with tempfile.TemporaryDirectory() as tmp:
            s = Store(Path(tmp) / "state.db")
            values = dict(name="x", camera="00", path="/recordings", output_path="/out", enabled=True, recursive=True)
            first = s.save_source(values)
            f = s.observe_file(first["id"], "a.mp4", "/recordings/a.mp4", 3, 9, 10)
            s.archive_source(first["id"])
            second = s.save_source(values)
            self.assertEqual(second["id"], first["id"])
            self.assertEqual(s.get_file(f["id"])["source_id"], second["id"])
            self.assertEqual(len(s.sources()), 1)

    def test_moving_source_root_cannot_reuse_another_files_completed_task(self):
        from personcut.store import Store

        with tempfile.TemporaryDirectory() as tmp:
            s = Store(Path(tmp) / "state.db")
            src = s.save_source(dict(name='x', camera='00', path='/recordings/old', enabled=True, recursive=True, output_path="/recordings/out"))
            first = s.observe_file(src["id"], "a.mp4", "/recordings/old/a.mp4", 3, 9, 10)
            task = s.enqueue(first["id"])
            s.finish_task(task["id"], [])
            s.save_source(dict(name='x', camera='00', path='/recordings/new', enabled=True, recursive=True, output_path="/recordings/out"), src['id'])
            changed = s.observe_file(src["id"], "a.mp4", "/recordings/new/a.mp4", 3, 9, 20)
            self.assertNotEqual(first["signature"], changed["signature"])
            self.assertIsNotNone(s.enqueue(changed["id"]))

    def test_camera_clock_rounds_outward_across_midnight(self):
        from personcut.logic import clip_identity, recording_clock

        clock, kind = recording_clock("门口_00_20261028235930_20261029000030.mp4", 60, 0)
        self.assertEqual(kind, "filename")
        start, end, name, day = clip_identity("门口_00", clock, 29.3, 31.2)
        self.assertEqual(name, "门口_00_20261028235959_20261029000002.mp4")
        self.assertEqual(day, "2026-10-28")
        self.assertTrue(start < "2026-10-29T00:00:00" < end)

    def test_stability_identity_queue_snapshot_and_restart(self):
        from personcut.scanner import Scanner
        from personcut.store import Store

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            recordings = root / "recordings"
            recordings.mkdir()
            file = recordings / "00_20261028120000_20261028120100.mp4"
            file.write_bytes(b"video")
            os.utime(file, (50, 50))
            store = Store(root / "state.db")
            store.save_source(dict(name='门口', camera='00', path=str(recordings), enabled=True, recursive=True, output_path=str((root / "out").resolve())))
            scanner = Scanner(store, [root])
            scanner.scan(now=100, stable_seconds=30)
            self.assertEqual(store.list_tasks()["total"], 0)
            scanner.scan(now=131, stable_seconds=30)
            task = store.claim_task()
            self.assertEqual(task["rules"]["mode"], "smart")
            settings = store.settings()
            settings["mode"] = "fine"
            store.set_settings(settings)
            self.assertEqual(store.get_task(task["id"])["rules"]["mode"], "smart")
            scanner.scan(now=132, stable_seconds=30)
            self.assertEqual(store.list_tasks()["total"], 1)
            store.recover()
            self.assertEqual(store.get_task(task["id"])["status"], "queued")
            task = store.claim_task()
            store.finish_task(task["id"], [])
            scanner.scan(now=140, stable_seconds=30)
            self.assertEqual(store.list_tasks()["total"], 1)
            file.write_bytes(b"changed-video")
            os.utime(file, (140, 140))
            scanner.scan(now=150, stable_seconds=30)
            scanner.scan(now=181, stable_seconds=30)
            self.assertEqual(store.list_tasks()["total"], 2)

    def test_cross_midnight_query_and_generation_replacement(self):
        from personcut.store import Store

        with tempfile.TemporaryDirectory() as tmp:
            s = Store(Path(tmp) / "state.db")
            src = s.save_source(dict(name='门口', camera='00', path='/recordings', enabled=True, recursive=True, output_path="/out"))
            f = s.observe_file(src["id"], "test.mp4", "/recordings/test.mp4", 3, 9, 10)
            task = s.enqueue(f["id"])
            clip = dict(
                id="clip1",
                path="00/2026-10-28/a.mp4",
                thumbnail="00/2026-10-28/a.jpg",
                name="a.mp4",
                camera="00",
                start_at="2026-10-28T23:59:59.300",
                end_at="2026-10-29T00:00:01.200",
                start=29.3,
                end=31.2,
                duration=1.9,
                size=123,
                audio=True,
                targets=["person"],
            )
            s.finish_task(task["id"], [clip])
            self.assertEqual(s.list_clips(day="2026-10-28")["total"], 1)
            self.assertEqual(s.list_clips(day="2026-10-29")["total"], 1)
            task2 = s.enqueue(f["id"], force=True)
            s.finish_task(task2["id"], [])
            self.assertEqual(s.list_clips()["total"], 0)

    def test_midnight_endpoint_does_not_overlap_the_next_date(self):
        from personcut.store import Store

        with tempfile.TemporaryDirectory() as tmp:
            s = Store(Path(tmp) / "state.db")
            src = s.save_source(dict(name='门口', camera='00', path='/recordings', enabled=True, recursive=True, output_path="/out"))
            f = s.observe_file(src["id"], "a.mp4", "/recordings/a.mp4", 3, 9, 10)
            task = s.enqueue(f["id"])
            clip = dict(
                id="edge",
                path="a.mp4",
                thumbnail="a.jpg",
                name="a.mp4",
                camera="00",
                start_at="2026-10-28T23:59:59.000",
                end_at="2026-10-29T00:00:00.000",
                start=0,
                end=1,
                duration=1,
                size=1,
                audio=True,
                targets=["person"],
            )
            s.finish_task(task["id"], [clip])
            self.assertEqual(s.list_clips(day="2026-10-28")["total"], 1)
            self.assertEqual(s.list_clips(day="2026-10-29")["total"], 0)
            s.archive_source(src["id"])
            self.assertEqual(s.cameras(), ["00"])

    def test_retry_budget_cancel_and_no_auto_requeue(self):
        from personcut.store import Store

        with tempfile.TemporaryDirectory() as tmp:
            s = Store(Path(tmp) / "state.db")
            src = s.save_source(dict(name='x', camera='x', path='/recordings', enabled=True, recursive=True, output_path="/out"))
            f = s.observe_file(src["id"], "a.mp4", "/recordings/a.mp4", 3, 9, 10)
            task = s.enqueue(f["id"])
            for i in range(3):
                running = s.claim_task(now=10**12)
                self.assertIsNotNone(running)
                s.fail_task(task["id"], "损坏文件", now=0)
            self.assertEqual(s.get_task(task["id"])["status"], "failed")
            self.assertIsNone(s.enqueue(f["id"]))
            retried = s.retry_task(task["id"])
            self.assertEqual(retried["status"], "queued")
            s.cancel_task(task["id"])
            self.assertEqual(s.get_task(task["id"])["status"], "cancelled")
            self.assertIsNone(s.enqueue(f["id"]))

    def test_cancel_at_publication_preserves_previous_generation(self):
        from personcut.store import Store

        with tempfile.TemporaryDirectory() as tmp:
            s = Store(Path(tmp) / "state.db")
            source = s.save_source(dict(name='x', camera='x', path='/recordings', enabled=True, recursive=True, output_path="/out"))
            f = s.observe_file(source["id"], "a.mp4", "/recordings/a.mp4", 3, 9, 10)
            t = s.enqueue(f["id"])
            s.claim_task()
            s.cancel_task(t["id"])
            self.assertFalse(s.finish_task(t["id"], []))
            self.assertEqual(s.get_task(t["id"])["status"], "cancelled")


if __name__ == "__main__":
    unittest.main()
