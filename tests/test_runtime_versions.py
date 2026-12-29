"""The settings page reports installed core versions without probing on each refresh."""
import importlib.metadata
import platform
import sqlite3
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import fastapi
import numpy
import onnxruntime
import pydantic
import starlette
import uvicorn
from fastapi.testclient import TestClient

from personcut.app import create_app
from personcut.config import Config


class RuntimeVersionTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def app(self):
        return create_app(Config(data=self.root / 'data', storage_root=self.root, workers=False, password=''))

    def versions(self, app):
        with TestClient(app) as client:
            response = client.get('/api/status')
            self.assertEqual(response.status_code, 200, response.text)
            return response.json()['runtime']

    def test_status_reports_actual_core_library_database_and_media_versions(self):
        media = {name: subprocess.check_output([name, '-version'], text=True).splitlines()[0].split()[2]
                 for name in ('ffmpeg', 'ffprobe')}
        expected = dict(python=platform.python_version(), fastapi=fastapi.__version__,
                        uvicorn=uvicorn.__version__, starlette=starlette.__version__,
                        pydantic=pydantic.__version__, sqlite=sqlite3.sqlite_version,
                        onnxruntime=onnxruntime.__version__, numpy=numpy.__version__,
                        litert=importlib.metadata.version('ai-edge-litert')) | media
        self.assertEqual(self.versions(self.app()), expected)

    def test_repeated_status_refreshes_reuse_startup_versions(self):
        app = self.app()
        first = self.versions(app)
        self.assertIn('ffmpeg', first)
        with patch('subprocess.run', side_effect=AssertionError('refresh must not launch media commands')), \
                patch('importlib.metadata.version', side_effect=AssertionError('refresh must not rescan packages')):
            with TestClient(app) as client:
                for _ in range(3):
                    response = client.get('/api/status')
                    self.assertEqual(response.status_code, 200, response.text)
                    self.assertEqual(response.json()['runtime'], first)

    def test_missing_or_unreadable_media_commands_do_not_break_the_service(self):
        cases = [(FileNotFoundError(), '未安装'),
                 (subprocess.TimeoutExpired('ffmpeg', 2), '无法读取'),
                 (subprocess.CalledProcessError(1, 'ffmpeg'), '无法读取')]
        for error, expected in cases:
            with self.subTest(error=type(error).__name__):
                with patch('subprocess.run', side_effect=error):
                    app = self.app()
                versions = self.versions(app)
                self.assertEqual(versions.get('ffmpeg'), expected)
                self.assertEqual(versions.get('ffprobe'), expected)

    def test_invalid_media_version_output_is_reported_as_unreadable(self):
        with patch('subprocess.run', return_value=subprocess.CompletedProcess([], 0, 'unexpected output', '')):
            app = self.app()
        versions = self.versions(app)
        self.assertEqual(versions.get('ffmpeg'), '无法读取')
        self.assertEqual(versions.get('ffprobe'), '无法读取')

    def test_missing_package_metadata_is_explicit_instead_of_a_guessed_version(self):
        with patch('importlib.metadata.version', side_effect=importlib.metadata.PackageNotFoundError):
            app = self.app()
        versions = self.versions(app)
        for name in ('fastapi', 'uvicorn', 'starlette', 'pydantic', 'onnxruntime', 'numpy', 'litert'):
            with self.subTest(package=name):
                self.assertEqual(versions.get(name), '未安装')
        self.assertEqual(versions['sqlite'], sqlite3.sqlite_version)
