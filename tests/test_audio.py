"""Audio selection, timeline merging and fail-closed cleanup contracts."""
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient

from personcut.app import create_app
from personcut.config import Config
from personcut.store import Store
from personcut.worker import Runtime


class AudioApiTests(unittest.TestCase):
    def test_cry_is_opt_in_and_settings_survive_edit_and_queue_snapshot(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'recordings').mkdir()
            app = create_app(Config(data=root / 'data', storage_root=root, workers=False))
            body = dict(name='儿童房', camera='儿童房', path='/recordings', output_path='/out')
            with TestClient(app) as client:
                response = client.post('/api/sources', json=body)
                self.assertEqual(response.status_code, 201, response.text)
                source = response.json()
                self.assertEqual(source['targets'], ['person'])
                body |= {'targets': ['person', 'baby_cry'],
                         'rules': {'cry_confidence': .65, 'cry_min_seconds': 2}}
                response = client.put('/api/sources/' + source['id'], json=body)
                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual(response.json()['rules']['cry_confidence'], .65)
                store = app.state.store
                file = store.observe_file(source['id'], 'a.mp4', root / 'recordings/a.mp4', 1, 0, 0)
                queued = store.enqueue(file['id'])
                response = client.put('/api/sources/' + source['id'], json=body | {'targets': ['person']})
                self.assertEqual(response.status_code, 200)
                self.assertEqual(store.get_task(queued['id'])['snapshot']['targets'], ['person', 'baby_cry'])
                self.assertEqual(queued['rules']['cry_min_seconds'], 2)
                store.finish_task(queued['id'], [])
                self.assertEqual(store.enqueue(file['id'], force=True)['snapshot']['targets'], ['person'])

    def test_audio_only_is_allowed_and_invalid_audio_thresholds_are_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'recordings').mkdir()
            with TestClient(create_app(Config(data=root / 'data', storage_root=root, workers=False))) as client:
                body = dict(name='声音', camera='声音', path='/recordings', output_path='/out', targets=['baby_cry'])
                response = client.post('/api/sources', json=body)
                self.assertEqual(response.status_code, 201, response.text)
                for rules in ({'cry_confidence': 0}, {'cry_confidence': 1}, {'cry_min_seconds': 0},
                              {'cry_min_seconds': 11}, {'cry_confidence': 'nan'}):
                    self.assertEqual(client.put('/api/sources/' + response.json()['id'],
                                                json=body | {'rules': rules}).status_code, 422)
                self.assertEqual(client.get('/api/clips', params={'target': 'baby_cry'}).status_code, 200)


class AudioWorkerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.recordings = self.root / 'recordings'
        self.recordings.mkdir()
        self.path = self.recordings / '00_20261228120000_20261228120006.mp4'
        subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', 'color=size=160x90:rate=10',
                        '-f', 'lavfi', '-i', 'sine=frequency=440:sample_rate=16000', '-t', '6',
                        '-c:v', 'libx264', '-c:a', 'aac', str(self.path)], check=True)
        self.store = Store(self.root / 'data/personcut.db')
        self.source = self.store.save_source(dict(name='儿童房', camera='00', path=str(self.recordings),
                                                  output_path=str(self.root / 'out'), enabled=True,
                                                  recursive=True, targets=['person', 'baby_cry']))
        stat = self.path.stat()
        self.file = self.store.observe_file(self.source['id'], self.path.name, self.path,
                                            stat.st_size, stat.st_mtime_ns, 0)
        self.runtime = Runtime(Config(data=self.root / 'data', storage_root=self.root, workers=False), self.store)
        self.runtime.analyzer = SimpleNamespace(analyze=lambda *a, **k: dict(
            frames=6, reviewed_frames=1, target_frames=1, target_times={'person': [1]}, segments=[(0, 4)]))
        self.audio = dict(status='completed', events=[{'start': 3, 'end': 5, 'score': .9}], windows=12, seconds=.1)
        self.runtime.audio_analyzer = SimpleNamespace(analyze=lambda *a, **k: self.audio)

    def process(self):
        self.store.enqueue(self.file['id'], rules=self.store.settings() | {'delete_originals': True})
        task = self.store.claim_task()
        self.runtime.process(task)
        return self.store.get_task(task['id'])

    def test_visual_and_audio_overlap_export_once_with_both_labels(self):
        task = self.process()
        self.assertEqual(task['status'], 'completed', task['error'])
        clips = self.store.list_clips()['items']
        self.assertEqual(len(clips), 1)
        self.assertEqual(clips[0]['targets'], ['person', 'baby_cry'])
        self.assertEqual(clips[0]['duration'], 6)
        self.assertEqual(self.store.list_clips(target='baby_cry')['total'], 1)
        self.assertEqual(task['analysis']['audio']['windows'], 12)
        self.assertEqual(len(list((self.root / 'out').rglob('*.mp4'))), 1)
        self.assertTrue(self.path.exists())

    def test_audio_failure_never_schedules_original_cleanup_or_marks_complete(self):
        def fail(*args, **kwargs):
            raise RuntimeError('音轨解码失败')
        self.runtime.audio_analyzer = SimpleNamespace(analyze=fail)
        task = self.process()
        self.assertEqual(task['status'], 'retrying')
        self.assertIn('音轨解码失败', task['error'])
        with self.store.db() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM original_cleanup').fetchone()[0], 0)
        self.assertEqual(self.store.list_clips()['total'], 0)
        self.assertTrue(self.path.exists())

    def test_audio_only_skips_visual_and_exports_the_cry_event(self):
        self.store.save_source(self.source | {'targets': ['baby_cry']}, self.source['id'])
        def unexpected(*args, **kwargs):
            raise AssertionError('audio-only must not run vision')
        self.runtime.analyzer = SimpleNamespace(analyze=unexpected)
        task = self.process()
        self.assertEqual(task['status'], 'completed', task['error'])
        self.assertEqual(self.store.list_clips()['items'][0]['targets'], ['baby_cry'])

    def test_disabled_audio_never_runs_the_audio_decoder(self):
        self.store.save_source(self.source | {'targets': ['person']}, self.source['id'])
        def unexpected(*args, **kwargs):
            raise AssertionError('disabled audio must not be analyzed')
        self.runtime.audio_analyzer = SimpleNamespace(analyze=unexpected)
        task = self.process()
        self.assertEqual(task['status'], 'completed', task['error'])
        self.assertEqual(self.store.list_clips()['items'][0]['targets'], ['person'])

    def test_selected_cry_on_a_video_without_audio_is_explicitly_skipped(self):
        silent = self.root / 'silent.mp4'
        subprocess.run(['ffmpeg', '-v', 'error', '-i', str(self.path), '-an', '-c:v', 'copy', str(silent)], check=True)
        silent.replace(self.path)
        stat = self.path.stat()
        self.store.observe_file(self.source['id'], self.path.name, self.path, stat.st_size, stat.st_mtime_ns, 1)
        def unexpected(*args, **kwargs):
            raise AssertionError('no audio must skip the decoder')
        self.runtime.audio_analyzer = SimpleNamespace(analyze=unexpected)
        task = self.process()
        self.assertEqual(task['status'], 'completed', task['error'])
        self.assertEqual(task['analysis']['audio']['status'], 'skipped_no_audio')
        self.assertEqual(self.store.list_clips()['items'][0]['targets'], ['person'])
        with self.store.db() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM original_cleanup').fetchone()[0], 0)

    def test_cancel_during_audio_does_not_export_or_schedule_cleanup(self):
        from personcut.media import Interrupted
        def cancel(*args, **kwargs):
            raise Interrupted(cancelled=True)
        self.runtime.audio_analyzer = SimpleNamespace(analyze=cancel)
        task = self.process()
        self.assertEqual(task['status'], 'cancelled')
        self.assertEqual(self.store.list_clips()['total'], 0)
        with self.store.db() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM original_cleanup').fetchone()[0], 0)
        self.assertTrue(self.path.exists())


class AudioTimelineTests(unittest.TestCase):
    def test_sustained_events_reject_spikes_and_clip_the_tail(self):
        from personcut.audio import cry_events
        scores = [(i * .24, .9 if i == 0 or i >= 8 else .1) for i in range(16)]
        self.assertEqual(cry_events(scores, 4, .5, 1.5, .975),
                         [{'start': 1.92, 'end': 4, 'score': .9}])
        self.assertEqual(cry_events([(0, .99)], .2, .5, .5, .975), [])

    def test_visual_and_audio_intervals_merge_with_padding_once(self):
        from personcut.audio import merge_audio_result
        visual = dict(segments=[(7, 13)], target_times={'person': [10]})
        audio = dict(events=[dict(start=12, end=14, score=.9), dict(start=25, end=28, score=.8)])
        merged = merge_audio_result(visual, audio, 30, dict(before_seconds=3, after_seconds=3, merge_seconds=0))
        self.assertEqual(merged['segments'], [(7, 17), (22, 30)])
        self.assertEqual(merged['target_times'], {'person': [10]})

    def test_invalid_scores_fail_instead_of_becoming_no_detections(self):
        from personcut.audio import cry_events
        for score in (float('nan'), float('inf'), -1, 1.1):
            with self.subTest(score=score), self.assertRaisesRegex(RuntimeError, '无效结果'):
                cry_events([(0, score)], 3, .5, .5, .975)


class AudioDecoderTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def video(self, seconds=4, delay=0):
        path = self.root / 'audio.mp4'
        subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', 'color=size=160x90:rate=10',
                        '-itsoffset', str(delay), '-f', 'lavfi', '-i', 'sine=sample_rate=44100:frequency=440',
                        '-t', str(seconds), '-c:v', 'libx264', '-c:a', 'aac', '-ac', '2', str(path)], check=True)
        return path

    def analyzer(self, score=.9):
        from personcut.audio import AudioAnalyzer
        self.waveforms = []
        def predict(waveform):
            self.waveforms.append(waveform.copy())
            return score
        analyzer = AudioAnalyzer(self.root)
        analyzer.model = SimpleNamespace(samples=15600, score=predict)
        return analyzer

    def test_short_audio_is_padded_and_tail_is_analyzed(self):
        import numpy as np

        from personcut.config import DEFAULTS
        analyzer = self.analyzer()
        result = analyzer.analyze(self.video(.3), .3, DEFAULTS, lambda: None, lambda *a: None)
        self.assertEqual(result['windows'], 1)
        self.assertTrue(np.any(self.waveforms[0][:4000]))
        self.assertTrue(np.all(self.waveforms[0][7000:] == 0))
        self.assertEqual(result['events'], [])
        (self.root / 'audio.mp4').unlink()
        self.waveforms.clear()
        result = analyzer.analyze(self.video(), 4, DEFAULTS, lambda: None, lambda *a: None)
        self.assertGreaterEqual(result['windows'], 8)
        self.assertEqual(result['events'][0]['start'], 0)
        self.assertEqual(result['events'][0]['end'], 4)

    def test_audio_start_offset_is_preserved_with_leading_silence(self):
        import numpy as np

        from personcut.config import DEFAULTS
        analyzer = self.analyzer(.1)
        analyzer.analyze(self.video(delay=2), 4, DEFAULTS, lambda: None, lambda *a: None)
        self.assertLess(float(np.max(np.abs(self.waveforms[0]))), .001)
        self.assertGreater(float(np.max(np.abs(self.waveforms[-1]))), .01)

    def test_dense_windows_revisit_the_audio_every_quarter_second(self):
        from personcut.config import DEFAULTS
        progress = []
        result = self.analyzer().analyze(self.video(), 4, DEFAULTS, lambda: None,
                                        lambda seconds, windows: progress.append(seconds))
        self.assertGreaterEqual(result['windows'], 14)
        self.assertAlmostEqual(progress[1] - progress[0], .24)
        self.assertEqual(result['events'][0]['end'], 4)

    def test_decoder_failure_and_invalid_model_output_fail_closed(self):
        from personcut.config import DEFAULTS
        with self.assertRaisesRegex(RuntimeError, '音轨解码失败'):
            self.analyzer().analyze(self.root / 'missing.mp4', 4, DEFAULTS, lambda: None, lambda *a: None)
        with self.assertRaisesRegex(RuntimeError, '无效结果'):
            self.analyzer(float('nan')).analyze(self.video(), 4, DEFAULTS, lambda: None, lambda *a: None)

    def test_cancel_interrupts_the_decoder_and_releases_the_process(self):
        from personcut.config import DEFAULTS
        from personcut.media import Interrupted
        analyzer = self.analyzer()
        def check():
            if self.waveforms:
                raise Interrupted(cancelled=True)
        with self.assertRaises(Interrupted):
            analyzer.analyze(self.video(), 4, DEFAULTS, check, lambda *a: None)
        self.assertEqual(len(self.waveforms), 1)
