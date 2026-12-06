# 新前端静态路由回归（2026-09-28）
# 跑法：在仓库根目录 python3 -m pytest -q tests/test_web_v2.py
# 覆盖：/v2/ 能打开、静态资源 200 且类型正确、逃逸/不存在 404、
#       登录闸与旧 / 一致（未登录 /v2/ 给登录页）、旧 / 行为不变
import atexit
import http.client
import json
import os
import shutil
import sys
import tempfile
import threading
import unittest
from member_fixture import TEST_MEMBERS

APP_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "app")
WEB_DIR = os.path.join(APP_DIR, "web")

# 与 test_app.py 同款沙盒：只复制 .py，合成口令配置，不碰 app/config.json
_SANDBOX = tempfile.mkdtemp(prefix="rn-sandbox-v2-")
for _name in os.listdir(APP_DIR):
    if _name.endswith(".py"):
        shutil.copy(os.path.join(APP_DIR, _name), os.path.join(_SANDBOX, _name))
with open(os.path.join(_SANDBOX, "config.json"), "w", encoding="utf-8") as _f:
    json.dump({"passcode": "unit-test-passcode-9f3k", "host": "127.0.0.1", "members": TEST_MEMBERS}, _f)
sys.path.insert(0, _SANDBOX)
atexit.register(shutil.rmtree, _SANDBOX, True)

import web_static  # noqa: E402

import app  # noqa: E402


class WebV2Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="rn-v2-test-")
        app.BOOKS_DIR = os.path.join(cls.tmp, "books")
        app.PROGRESS_FILE = os.path.join(cls.tmp, "progress.json")
        app.LIBRARY_FILE = os.path.join(cls.tmp, "library.json")
        app.TOPICS_DIR = os.path.join(cls.tmp, "topics")
        app.DRAFTS_DIR = os.path.join(cls.tmp, "drafts")
        app.WRITING_EVENTS_FILE = os.path.join(cls.tmp, "writing_events.json")
        os.makedirs(app.BOOKS_DIR, exist_ok=True)
        os.makedirs(app.TOPICS_DIR, exist_ok=True)
        # 沙盒里只有 .py，静态目录指回真实 app/web（只读）
        web_static.WEB_DIR = WEB_DIR
        cls.server = app.ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        status, headers, _ = cls._req("POST", "/api/login", json.dumps({"passcode": app.PASSCODE}).encode(),
                                      {"Content-Type": "application/json"})
        assert status == 200, f"login failed: {status}"
        cls.cookie = headers["Set-Cookie"].split(";")[0]

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    @classmethod
    def _req(cls, method, path, body=None, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", cls.port, timeout=10)
        conn.request(method, path, body, headers or {})
        resp = conn.getresponse()
        data = resp.read()
        hdrs = {k: v for k, v in resp.getheaders()}
        conn.close()
        return resp.status, hdrs, data

    def get(self, path, auth=True):
        return self._req("GET", path, headers={"Cookie": self.cookie} if auth else {})

    def test_v2_index_opens(self):
        status, headers, page = self.get("/v2/")
        self.assertEqual(status, 200)
        self.assertTrue(headers["Content-Type"].startswith("text/html"))
        self.assertIn("<title>读书角</title>", page.decode("utf-8"))
        self.assertIn("Content-Security-Policy", headers)
        self.assertEqual(headers["Cache-Control"], "no-store")

    def test_v2_without_trailing_slash_is_not_the_app(self):
        # 只映射 /v2/ 前缀；/v2 落到旧路由的 404，不额外发明重定向
        status, _, _ = self.get("/v2")
        self.assertEqual(status, 404)

    def test_static_assets_200_with_right_type(self):
        for path, prefix in (("/v2/css/base.css", "text/css"), ("/v2/js/app.js", "text/javascript"),
                             ("/v2/assets/paper-day-grain.png", "image/png")):
            status, headers, data = self.get(path)
            self.assertEqual(status, 200, path)
            self.assertTrue(headers["Content-Type"].startswith(prefix), path)
            self.assertEqual(headers["X-Content-Type-Options"], "nosniff")
            self.assertGreater(len(data), 0)

    def test_no_bundled_web_font_is_referenced(self):
        # 公开版不打包网页字体：样式里没有 @font-face，也不引用 fonts/ 目录
        for name in os.listdir(os.path.join(WEB_DIR, "css")):
            with open(os.path.join(WEB_DIR, "css", name), encoding="utf-8") as f:
                css = f.read()
            self.assertNotIn("@font-face", css, name)
            self.assertNotIn("fonts/", css, name)
        self.assertFalse(os.path.exists(os.path.join(WEB_DIR, "fonts")))

    def test_every_referenced_asset_exists(self):
        _, _, page = self.get("/v2/")
        html = page.decode("utf-8")
        import re
        # 资源都带 ?v=<代际>，按路径部分核存在
        refs = re.findall(r'(?:href|src)="([^"?]+\.(?:css|js))(?:\?[^"]*)?"', html)
        self.assertTrue(refs)
        for ref in refs:
            status, _, _ = self.get("/v2/" + ref)
            self.assertEqual(status, 200, ref)

    def test_missing_and_escaped_paths_404(self):
        for path in ("/v2/nope.js", "/v2/../app.py", "/v2/%2e%2e/config.json", "/v2/js/"):
            status, _, _ = self.get(path)
            self.assertEqual(status, 404, path)

    def test_python_source_not_served_even_if_placed_under_web(self):
        # 未知扩展名一律 404，不会把 .py/.json 之外的意外文件当资源送出去
        self.assertIsNone(web_static.MIME.get(".py"))

    def test_v2_requires_login_like_root(self):
        status, headers, page = self.get("/v2/", auth=False)
        self.assertEqual(status, 200)
        self.assertIn("口令", page.decode("utf-8"))  # 登录页，不是新前端
        self.assertNotIn("js/app.js", page.decode("utf-8"))
        # 静态资源也在同一道闸后面：未登录拿到的是登录页，不是 js
        status, headers, page = self.get("/v2/js/app.js", auth=False)
        self.assertEqual(status, 200)
        self.assertTrue(headers["Content-Type"].startswith("text/html"))
        self.assertIn("口令", page.decode("utf-8"))

    def test_old_root_unchanged(self):
        status, headers, page = self.get("/")
        self.assertEqual(status, 200)
        self.assertIn("传一本新书", page.decode("utf-8"))
        self.assertEqual(headers["Cache-Control"], "no-store")
        status, _, data = self.get("/api/books")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(data), [])


if __name__ == "__main__":
    unittest.main()
