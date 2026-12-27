import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from personcut.app import create_app
from personcut.config import Config


class CleanupConfirmationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        recordings = root / 'recordings'
        recordings.mkdir()
        self.client = TestClient(create_app(Config(data=root / 'data', output=root / 'out', roots=[recordings], workers=False, password='')))
        self.client.__enter__()
        self.before = self.client.get('/api/settings').json()

    def tearDown(self):
        self.client.__exit__(None, None, None)
        self.temp.cleanup()

    def test_enabling_without_explicit_confirmation_is_rejected_and_keeps_settings(self):
        for extra in ({}, {'confirm_delete_originals': False}):
            with self.subTest(extra=extra):
                response = self.client.put('/api/settings', json=self.before | {'delete_originals': True} | extra)
                self.assertEqual(response.status_code, 400)
                self.assertIn('确认', response.json()['detail'])
                self.assertEqual(self.client.get('/api/settings').json(), self.before)

    def test_explicit_confirmation_enables_cleanup_without_persisting_the_acknowledgement(self):
        response = self.client.put('/api/settings', json=self.before | {'delete_originals': True, 'confirm_delete_originals': True})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), self.before | {'delete_originals': True})
        self.assertNotIn('confirm_delete_originals', self.client.get('/api/settings').json())

    def test_editing_enabled_rules_and_disabling_need_no_ack_but_reenabling_does(self):
        response = self.client.put('/api/settings', json=self.before | {'delete_originals': True, 'confirm_delete_originals': True})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.client.put('/api/settings', json=self.before | {'delete_originals': True, 'confidence': 0.35}).status_code, 200)
        self.assertEqual(self.client.put('/api/settings', json=self.before).status_code, 200)
        self.assertEqual(self.client.put('/api/settings', json=self.before | {'delete_originals': True}).status_code, 400)
        self.assertEqual(self.client.get('/api/settings').json(), self.before)

    def test_confirmation_requires_a_boolean_and_cannot_be_a_truthy_string(self):
        response = self.client.put('/api/settings', json=self.before | {'delete_originals': True, 'confirm_delete_originals': 'true'})
        self.assertEqual(response.status_code, 422)
        self.assertEqual(self.client.get('/api/settings').json(), self.before)
