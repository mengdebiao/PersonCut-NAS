import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

import numpy as np
from fastapi.testclient import TestClient

from personcut.app import create_app
from personcut.config import DEFAULTS, Config
from personcut.detector import Analyzer, Detector
from personcut.logic import CascadeWindow
from personcut.store import Store


class TargetApiTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        (self.root / 'recordings').mkdir()
        self.client = TestClient(create_app(Config(data=self.root / 'data', storage_root=self.root, workers=False)))
        self.addCleanup(self.client.close)
        self.body = dict(name='门口', camera='门口', path='/recordings', output_path='/out')

    def test_new_camera_defaults_to_people_and_edit_preserves_selected_groups(self):
        response = self.client.post('/api/sources', json=self.body)
        self.assertEqual(response.status_code, 201, response.text)
        source = response.json()
        self.assertEqual(source['targets'], ['person'])
        edited = self.client.put('/api/sources/' + source['id'], json=self.body | {'targets': ['animal', 'vehicle', 'animal']})
        self.assertEqual(edited.status_code, 200, edited.text)
        self.assertEqual(edited.json()['targets'], ['vehicle', 'animal'])
        self.assertEqual(self.client.get('/api/sources').json()[0]['targets'], ['vehicle', 'animal'])

    def test_empty_unknown_or_non_array_targets_are_rejected(self):
        for targets in ([], ['rabbit'], ['person', 'sound'], 'person', None):
            with self.subTest(targets=targets):
                response = self.client.post('/api/sources', json=self.body | {'targets': targets})
                self.assertEqual(response.status_code, 422, response.text)
        self.assertEqual(self.client.get('/api/sources').json(), [])

    def test_target_filter_rejects_unknown_groups(self):
        for path in ('/api/clips', '/api/clips/missing/navigation'):
            self.assertEqual(self.client.get(path, params={'target': 'rabbit'}).status_code, 422)


class TargetPipelineTests(unittest.TestCase):
    def test_queue_snapshots_range_and_recheck_uses_current_camera_range(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp) / 'state.db')
            body = dict(name='门口', camera='00', path='/recordings', output_path='/out', enabled=True, recursive=True,
                        targets=['vehicle'])
            source = store.save_source(body)
            file = store.observe_file(source['id'], 'a.mp4', '/recordings/a.mp4', 2, 0, 0)
            task = store.enqueue(file['id'], rules=DEFAULTS | {'mode': 'fine'})
            store.save_source(body | {'targets': ['animal']}, source['id'])
            self.assertEqual(store.get_task(task['id'])['snapshot']['targets'], ['vehicle'])
            store.finish_task(task['id'], [])
            recheck = store.enqueue(file['id'], force=True)
            self.assertEqual(recheck['snapshot']['targets'], ['animal'])

    def test_cascade_preserves_tiny_and_review_categories_including_probe_events(self):
        window = CascadeWindow(radius=1, probe_every=3)
        low = [set(), set(), {'vehicle'}, set(), set(), set()]
        high = [set(), {'animal'}, {'person'}, {'animal'}, set(), set()]
        result, calls = [], []

        def detect(i):
            calls.append(i)
            return frozenset(high[i])

        for i in range(6):
            result.extend(window.push(i, frozenset(low[i]), i, detect))
        result.extend(window.finish(detect))
        self.assertEqual(dict(result), {0: set(), 1: {'animal'}, 2: {'vehicle', 'person'}, 3: {'animal'}, 4: set(), 5: set()})
        self.assertEqual(sorted(calls), [0, 1, 2, 3, 4])
        self.assertEqual(len(calls), len(set(calls)))
        self.assertLessEqual(window.peak_pending, 2)

    def test_detector_filters_classes_and_keeps_overlapping_cross_class_objects(self):
        detector = Detector.__new__(Detector)
        detector.name = 'images'
        detector.grid = np.zeros((4, 2))
        detector.strides = np.ones((4, 1)) * 8
        output = np.zeros((1, 4, 85), np.float32)
        # Identical boxes: person, car, cat and unsupported chair. One class per candidate.
        for i, class_id in enumerate([0, 2, 15, 56]):
            output[0, i, 4] = .9
            output[0, i, 5 + class_id] = .9
        detector.session = SimpleNamespace(run=lambda *args: [output])
        frame = np.zeros((32, 32, 3), np.uint8)
        for targets, expected in [(['person'], {'person'}), (['vehicle'], {'vehicle'}),
                                  (['animal'], {'animal'}), (['person', 'vehicle', 'animal'], {'person', 'vehicle', 'animal'})]:
            with self.subTest(targets=targets):
                self.assertEqual(detector.detect(frame, .5, .45, targets), expected)
        self.assertEqual(detector.detect(frame, .85, .45, ['person', 'vehicle', 'animal']), set())
        output[:] = 0
        output[0, 0, 4] = .99
        output[0, 0, 5 + 56] = .99
        self.assertEqual(detector.detect(frame, .5, .45, ['person', 'vehicle', 'animal']), set())

    def test_supported_coco_classes_are_grouped_and_other_objects_are_ignored(self):
        detector = Detector.__new__(Detector)
        detector.name = 'images'
        detector.grid, detector.strides = np.zeros((1, 2)), np.ones((1, 1)) * 8
        output = np.zeros((1, 1, 85), np.float32)
        detector.session = SimpleNamespace(run=lambda *args: [output])
        expected = {0: 'person', 1: 'vehicle', 2: 'vehicle', 3: 'vehicle', 4: 'vehicle', 5: 'vehicle',
                    6: 'vehicle', 7: 'vehicle', 8: 'vehicle', 14: 'animal', 15: 'animal', 16: 'animal',
                    17: 'animal', 18: 'animal', 19: 'animal', 20: 'animal', 21: 'animal', 22: 'animal', 23: 'animal'}
        for class_id in range(80):
            with self.subTest(class_id=class_id):
                output[:] = 0
                output[0, 0, 4], output[0, 0, 5 + class_id] = .9, .9
                self.assertEqual(detector.detect(np.zeros((32, 32, 3), np.uint8), .5, .45,
                                                 ['person', 'vehicle', 'animal']),
                                 {expected[class_id]} if class_id in expected else set())

    def test_analyzer_merges_all_selected_events_once_and_reports_real_category_times(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'empty.mp4'
            subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', 'color=size=160x90:rate=10',
                            '-t', '6', '-c:v', 'libx264', str(path)], check=True)
            for mode in ['smart', 'fine']:
                counts = {'tiny': 0, 'high': 0}

                def tiny(frame, confidence, nms, targets, counts=counts):
                    self.assertEqual(targets, ['vehicle', 'animal'])
                    i = counts['tiny']
                    counts['tiny'] += 1
                    return frozenset({'vehicle'} if i == 2 else set())

                def high(frame, confidence, nms, targets, counts=counts):
                    self.assertEqual(targets, ['vehicle', 'animal'])
                    i = counts['high']
                    counts['high'] += 1
                    return frozenset({'animal'} if i == 3 else set())

                analyzer = Analyzer(Path(tmp), 1)
                analyzer.models = {'yolox-tiny': SimpleNamespace(height=416, width=416, detect=tiny),
                                   'yolox-m': SimpleNamespace(height=640, width=640, detect=high)}
                result = analyzer.analyze(path, 6, DEFAULTS | {'mode': mode, 'probe_seconds': 1}, lambda: None,
                                          lambda *args: None, targets=['vehicle', 'animal'])
                self.assertEqual(result['segments'], [(0, 6)])
                self.assertEqual(result['target_times'], {'vehicle': [2.0] if mode == 'smart' else [], 'animal': [3.0]})
                self.assertEqual(result['target_frames'], 2 if mode == 'smart' else 1)

    def test_target_filter_and_navigation_use_actual_clip_labels(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp) / 'personcut.db')
            source = store.save_source(dict(name='门口', camera='00', path='/recordings', output_path='/out',
                                            enabled=True, recursive=True, targets=['person', 'vehicle', 'animal']))
            for index, targets in enumerate([['person'], ['vehicle'], ['vehicle', 'animal'], ['animal']]):
                file = store.observe_file(source['id'], f'{index}.mp4', f'/recordings/{index}.mp4', 1, 0, 0)
                task = store.enqueue(file['id'])
                clip = dict(id=f'clip{index}', path=f'{index}.mp4', thumbnail=f'{index}.jpg', name=f'{index}.mp4',
                            camera='00', start_at=f'2026-12-28T00:00:0{index}.000', end_at=f'2026-12-28T00:00:0{index+1}.000',
                            start=0, end=1, duration=1, size=1, audio=False, targets=targets)
                store.finish_task(task['id'], [clip])
            self.assertEqual([c['id'] for c in store.list_clips(target='vehicle')['items']], ['clip2', 'clip1'])
            self.assertEqual(store.list_clips(target='animal', limit=1)['total'], 2)
            self.assertEqual(store.get_clip('clip2')['targets'], ['vehicle', 'animal'])
            nav = store.clip_navigation('clip1', target='vehicle', order='asc')
            self.assertEqual(nav['total'], 2)
            self.assertIsNone(nav['previous'])
            self.assertEqual(nav['next']['id'], 'clip2')
            with self.assertRaises(KeyError):
                store.clip_navigation('clip0', target='animal')
            with TestClient(create_app(Config(data=Path(tmp), storage_root=Path(tmp), workers=False))) as client:
                response = client.get('/api/clips', params={'target': 'animal', 'camera': '00', 'day': '2026-12-28'})
                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual([c['id'] for c in response.json()['items']], ['clip3', 'clip2'])
                nav = client.get('/api/clips/clip2/navigation', params={'target': 'animal', 'order': 'asc'}).json()
                self.assertEqual(nav['next']['id'], 'clip3')
                self.assertEqual(nav['total'], 2)
