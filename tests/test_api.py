import tempfile
import unittest
from html.parser import HTMLParser
from pathlib import Path


class ApiTests(unittest.TestCase):
    def setUp(self):
        from fastapi.testclient import TestClient

        from personcut.app import create_app
        from personcut.config import Config

        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        (self.root / "recordings").mkdir()
        self.client = TestClient(
            create_app(
                Config(data=self.root / 'data', model_dir=self.root / 'models', workers=False, storage_root=self.root)
            )
        )
        self.client.__enter__()

    def tearDown(self):
        self.client.__exit__(None, None, None)
        self.temp.cleanup()

    def test_source_rules_pause_and_traversal(self):
        c = self.client
        self.assertEqual(c.get("/").status_code, 200)
        path = "/recordings"
        source = c.post(
            "/api/sources", json=dict(name="门口", camera="00", path=path, output_path="/out", enabled=True, recursive=True)
        )
        self.assertEqual(source.status_code, 201, source.text)
        self.assertEqual(
            c.post("/api/sources", json=dict(name="bad", camera="x", path="/tmp", output_path="/out")).status_code, 422
        )
        self.assertEqual(c.get("/api/browse", params={"path": "/etc"}).status_code, 422)
        settings = c.get("/api/settings").json()
        settings["mode"] = "fine"
        self.assertEqual(c.put("/api/settings", json=settings).json()["mode"], "fine")
        self.assertEqual(c.put("/api/settings", json=settings | {"confidence": 2}).status_code, 422)
        self.assertEqual(c.post("/api/control", json={"paused": True}).status_code, 200)
        self.assertTrue(c.get("/api/status").json()["paused"])
        self.assertEqual(c.get("/api/clips", params={"day": "not-a-date"}).status_code, 422)
        self.assertEqual(c.get("/api/clips/unknown/video").status_code, 404)

    def test_csrf_origin_is_rejected(self):
        r = self.client.post(
            "/api/control", json={"paused": True}, headers={"origin": "https://unrelated.invalid"}
        )
        self.assertEqual(r.status_code, 403)

    def test_processing_time_is_exposed_in_all_task_views(self):
        store = self.client.app.state.store
        source = store.save_source(dict(name="测试", camera="儿童房", path=str(self.root / "recordings"),
                                        output_path=str(self.root / "out"), enabled=True, recursive=True))
        file = store.observe_file(source["id"], "sample.mp4", str(self.root / "recordings/sample.mp4"), 1024, 1, 1)
        task = store.enqueue(file["id"])
        queued = self.client.get("/api/tasks/" + task["id"]).json()
        self.assertEqual(queued["processing_seconds"], 0)
        self.assertIsNone(queued["started_at"])
        store.claim_task()
        active = self.client.get("/api/status").json()["active"]
        self.assertEqual(active["id"], task["id"])
        self.assertGreater(active["processing_seconds"], 0)
        store.finish_task(task["id"], [])
        finished = self.client.get("/api/tasks/" + task["id"]).json()
        self.assertGreater(finished["processing_seconds"], active["processing_seconds"])
        for endpoint in ("/api/files", "/api/tasks"):
            with self.subTest(endpoint=endpoint):
                item = self.client.get(endpoint).json()["items"][0]
                self.assertEqual(item["processing_seconds"], finished["processing_seconds"])
                self.assertEqual(item["started_at"], finished["started_at"])
        self.assertIsNone(self.client.get("/api/status").json()["active"])

    def test_page_paths_serve_the_app_and_revalidate_assets(self):
        root = self.client.get("/")
        for path in ("/", "/clips", "/settings"):
            with self.subTest(path=path):
                response = self.client.get(path)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.text, root.text)
                self.assertIn("text/html", response.headers["content-type"])
                self.assertIn("no-cache", response.headers.get("cache-control", ""))
        self.assertEqual(self.client.get("/api/unknown-route").status_code, 404)
        self.assertEqual(self.client.get("/unknown-page").status_code, 404)

    def test_ui_assets_revalidate_and_change_urls_after_an_update(self):
        import shutil
        from unittest.mock import patch

        from fastapi.testclient import TestClient

        import personcut.app as app_module
        from personcut.config import Config

        class Assets(HTMLParser):
            def __init__(self, html):
                super().__init__()
                self.urls = []
                self.feed(html)

            def handle_starttag(self, tag, attrs):
                attrs = dict(attrs)
                url = attrs.get('src') if tag == 'script' else attrs.get('href')
                if url and url.startswith('/assets/') and url.split('?')[0].endswith(('.css', '.js')):
                    self.urls.append(url)

        release = self.root / 'release'
        shutil.copytree(Path(app_module.__file__).parent / 'static', release / 'static')
        config = Config(data=self.root / 'update-data', workers=False, storage_root=self.root)
        with patch.object(app_module, '__file__', str(release / 'app.py')):
            with TestClient(app_module.create_app(config)) as client:
                first = client.get('/')
                urls = Assets(first.text).urls
                self.assertEqual(len(urls), 3)
                self.assertIn('no-cache', first.headers.get('cache-control', ''))
                for url in urls:
                    asset = client.get(url)
                    self.assertEqual(asset.status_code, 200)
                    self.assertIn('no-cache', asset.headers.get('cache-control', ''))
            with (release / 'static' / 'style.css').open('a') as stream:
                stream.write('\n.mode-option { padding: 20px; }\n')
            with TestClient(app_module.create_app(config)) as client:
                updated_urls = Assets(client.get('/').text).urls
                self.assertNotEqual(urls, updated_urls, 'a new stylesheet must bypass the previous release cache')
                style = next(url for url in updated_urls if url.split('?')[0].endswith('/style.css'))
                self.assertIn('padding: 20px', client.get(style).text)

    def test_password_session_protects_api_and_media(self):
        from fastapi.testclient import TestClient

        from personcut.app import create_app
        from personcut.config import Config

        config = Config(data=self.root / 'private', password='test-password', workers=False, storage_root=self.root)
        with TestClient(create_app(config)) as c:
            self.assertEqual(c.get("/api/status").status_code, 401)
            self.assertEqual(c.get("/api/clips/unknown/video").status_code, 401)
            self.assertEqual(c.post("/api/login", json={"password": "wrong"}).status_code, 401)
            self.assertEqual(c.post("/api/login", json={"password": "test-password"}).status_code, 200)
            self.assertEqual(c.get("/api/status").status_code, 200)
            self.assertEqual(c.post("/api/logout").status_code, 200)
            self.assertEqual(c.get("/api/status").status_code, 401)


if __name__ == "__main__":
    unittest.main()
