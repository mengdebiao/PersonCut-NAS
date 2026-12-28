import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

from personcut.store import Store


class ClipNavigationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = Store(Path(self.temp.name) / 'personcut.db')
        self.sources = {
            camera: self.store.save_source(dict(name=camera, camera=camera, path='/recordings/' + camera, enabled=True, recursive=True, output_path="/recordings/out"))
            for camera in ['A', 'B']
        }
        self.clips = [self.add_clip(index) for index in range(32)]

    def add_clip(self, index):
        camera = 'A' if index % 3 else 'B'
        name = ('needle%_' if index % 2 else 'plain_') + str(index) + '.mp4'
        file = self.store.observe_file(self.sources[camera]['id'], name, '/recordings/' + name, 10, 0, 0)
        task = self.store.enqueue(file['id'])
        at = datetime(2026, 12, 27, 12) + timedelta(seconds=index // 2)
        clip = dict(id=f'clip-{index:03}', path=name, thumbnail=name + '.jpg', name=name, camera=camera,
                    start_at=at.isoformat(timespec='milliseconds'),
                    end_at=(at + timedelta(seconds=1)).isoformat(timespec='milliseconds'),
                    start=0, end=1, duration=1, size=10, audio=1, targets=["person"])
        self.store.finish_task(task['id'], [clip])
        return clip

    def expected(self, order, camera=None, query=''):
        return sorted([c for c in self.clips if (not camera or c['camera'] == camera) and query in c['name']],
                      key=lambda c: (c['start_at'], c['id']), reverse=order == 'desc')

    def test_sort_and_pagination_are_stable_with_equal_timestamps_and_filters(self):
        for order in ['desc', 'asc']:
            for camera, query in [(None, ''), ('A', 'needle%')]:
                with self.subTest(order=order, camera=camera):
                    wanted = self.expected(order, camera, query)
                    pages = [self.store.list_clips(camera=camera, query=query, order=order, limit=24, offset=offset)
                             for offset in range(0, len(wanted), 24)]
                    self.assertEqual([c['id'] for page in pages for c in page['items']], [c['id'] for c in wanted])
                    self.assertTrue(all(page['total'] == len(wanted) for page in pages))
        self.assertEqual(self.store.list_clips()['items'][0]['id'], self.expected('desc')[0]['id'])
        with self.assertRaises(ValueError):
            self.store.list_clips(order='DESC; DELETE FROM clips')

    def test_neighbors_use_filtered_order_across_pages_and_disable_at_edges(self):
        for order in ['desc', 'asc']:
            for camera, query in [(None, ''), ('A', 'needle%')]:
                wanted = self.expected(order, camera, query)
                for index in sorted({0, min(23, len(wanted)-1), min(24, len(wanted)-1), len(wanted)-1}):
                    with self.subTest(order=order, camera=camera, index=index):
                        nav = self.store.clip_navigation(wanted[index]['id'], camera=camera, query=query, order=order)
                        self.assertEqual(nav['index'], index)
                        self.assertEqual(nav['total'], len(wanted))
                        self.assertEqual(nav['current']['id'], wanted[index]['id'])
                        self.assertEqual(nav['previous']['id'] if nav['previous'] else None,
                                         wanted[index-1]['id'] if index else None)
                        self.assertEqual(nav['next']['id'] if nav['next'] else None,
                                         wanted[index+1]['id'] if index+1 < len(wanted) else None)
        with self.assertRaises(KeyError):
            self.store.clip_navigation(self.clips[0]['id'], camera='A')
        self.assertEqual(self.store.clip_navigation(self.clips[0]['id'], query='plain_0')['total'], 1)

    def test_new_clip_does_not_shift_the_current_clip_to_its_own_next(self):
        wanted = self.expected('desc')
        anchor, next_id = wanted[23]['id'], wanted[24]['id']
        self.clips.append(self.add_clip(100))
        nav = self.store.clip_navigation(anchor)
        self.assertEqual(nav['next']['id'], next_id)
        self.assertEqual(nav['index'], 24)

    def test_api_sort_navigation_filters_and_invalid_orders(self):
        from fastapi.testclient import TestClient

        from personcut.app import create_app
        from personcut.config import Config

        root = Path(self.temp.name)
        with TestClient(create_app(Config(data=root, workers=False, storage_root=root))) as client:
            for order in ['asc', 'desc']:
                params = dict(order=order, camera='A', q='needle%', day='2026-12-27')
                wanted = self.expected(order, 'A', 'needle%')
                response = client.get('/api/clips', params=params)
                self.assertEqual(response.status_code, 200)
                self.assertEqual([c['id'] for c in response.json()['items']], [c['id'] for c in wanted])
                nav = client.get('/api/clips/' + wanted[1]['id'] + '/navigation', params=params)
                self.assertEqual(nav.status_code, 200)
                self.assertEqual(nav.json()['previous']['id'], wanted[0]['id'])
                self.assertEqual(nav.json()['next']['id'], wanted[2]['id'])
            for path in ['/api/clips', '/api/clips/clip-001/navigation']:
                self.assertEqual(client.get(path, params={'order': 'invalid'}).status_code, 422)
            self.assertEqual(client.get('/api/clips/missing/navigation').status_code, 404)
            self.assertEqual(client.get('/api/clips/clip-000/navigation', params={'camera': 'A'}).status_code, 404)
