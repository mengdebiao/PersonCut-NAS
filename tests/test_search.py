import tempfile
import unittest
from pathlib import Path

from personcut.store import Store


class SearchTests(unittest.TestCase):
    def test_literal_filename_characters_match_only_the_requested_recordings_and_clips(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            store = Store(root / "state.db")
            source = store.save_source(dict(name='x', camera='A', path=str(root), enabled=True, recursive=True, output_path=str((root.parent / "out").resolve())))
            names = ["literal_needle%&<中文>.mp4", "literalXneedle.mp4", "100%录像.mp4",
                     "ordinary.mp4", "slash\\_100%.mp4"]
            files, clips = [], []
            for index, name in enumerate(names):
                file = store.observe_file(source["id"], name, str(root / name), 100, 0, 0)
                task = store.enqueue(file["id"])
                clip_name = f"片段{index}.mp4" if index != 3 else "片段100%.mp4"
                clip = dict(id=str(index), path=f"{index}.mp4", thumbnail=f"{index}.jpg", name=clip_name,
                            camera="A", start_at="2026-12-27T12:00:00.000", end_at="2026-12-27T12:00:01.000",
                            start=0, end=1, duration=1, size=100, audio=1, targets=["person"])
                store.finish_task(task["id"], [clip])
                files.append(file)
                clips.append(clip)
            for query in ["literal_needle", "%", "\\_", "中文", "' OR 1=1 --"]:
                with self.subTest(query=query):
                    expected_files = {f["id"] for f in files if query in f["relative_path"]}
                    actual_files = store.list_files(query=query)
                    self.assertEqual({f["id"] for f in actual_files["items"]}, expected_files)
                    self.assertEqual(actual_files["total"], len(expected_files))
                    expected_clips = {c["id"] for c, name in zip(clips, names, strict=True)
                                      if query in c["name"] or query in name}
                    actual_clips = store.list_clips(query=query)
                    self.assertEqual({c["id"] for c in actual_clips["items"]}, expected_clips)
                    self.assertEqual(actual_clips["total"], len(expected_clips))
