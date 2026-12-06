# 回归测试（复核审计 2026-08-25/26 两轮后补的持久化测试）
# 跑法：在仓库根目录 python3 -m unittest discover tests -v
#       或直接 python3 tests/test_app.py
# 覆盖：配置 fail-closed / 签名会话 / 上传 symlink 拒绝 / 四层体积上限 /
#       坏 JSON / 并发 progress+annotation / 安全头 / DeepSeek 默认关闭 / slug 穿越
import atexit
import http.client
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from urllib.parse import quote
from member_fixture import TEST_MEMBERS

APP_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "app")

# 自包含配置（2026-09-27 复核补正）：app.py 在 import 时读同目录 config.json，
# 现役是去口令态（public_access=true），直接 import 会没有口令可登录。
# 这里把 app 全部 .py 复制到临时沙盒、写入合成口令配置后从沙盒导入，
# 不依赖、不触碰 app/config.json 现役文件。
_SANDBOX = tempfile.mkdtemp(prefix="rn-sandbox-")
for _name in os.listdir(APP_DIR):
    if _name.endswith(".py"):
        shutil.copy(os.path.join(APP_DIR, _name), os.path.join(_SANDBOX, _name))
with open(os.path.join(_SANDBOX, "config.json"), "w", encoding="utf-8") as _f:
    json.dump({"passcode": "unit-test-passcode-9f3k", "host": "127.0.0.1", "members": TEST_MEMBERS}, _f)
sys.path.insert(0, _SANDBOX)
atexit.register(shutil.rmtree, _SANDBOX, True)

import app  # noqa: E402


class ServerFixture(unittest.TestCase):
    """起真实 HTTP 服务（临时数据目录，绝不碰 demo 真数据）。"""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="rn-test-")
        app.BOOKS_DIR = os.path.join(cls.tmp, "books")
        app.PROGRESS_FILE = os.path.join(cls.tmp, "progress.json")
        app.LIBRARY_FILE = os.path.join(cls.tmp, "library.json")
        app.DS_LOG = os.path.join(cls.tmp, "ds_log.json")
        app.TOPICS_DIR = os.path.join(cls.tmp, "topics")
        app.DRAFTS_DIR = os.path.join(cls.tmp, "drafts")
        app.WRITING_EVENTS_FILE = os.path.join(cls.tmp, "writing_events.json")
        app.WRITER_TOKENS = {
            "alder": "test-alder-writer-token",
            "birch": "test-birch-writer-token",
            "cedar": "test-cedar-writer-token",
        }
        app.NOTIFIER_TOKEN = "test-reading-notifier-token"
        os.makedirs(app.BOOKS_DIR, exist_ok=True)
        os.makedirs(app.TOPICS_DIR, exist_ok=True)
        os.makedirs(app.DRAFTS_DIR, exist_ok=True)
        cls.server = app.NookServer(("127.0.0.1", 0), app.Handler)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.cookie = cls._login()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    @classmethod
    def _login(cls):
        conn, resp = cls._raw("POST", "/api/login",
                              json.dumps({"passcode": app.PASSCODE}).encode(),
                              {"Content-Type": "application/json"})
        assert resp.status == 200, f"login failed: {resp.status}"
        cookie = resp.getheader("Set-Cookie").split(";")[0]
        conn.close()
        return cookie

    @classmethod
    def _raw(cls, method, path, body=None, headers=None, send_body=True):
        """底层请求。send_body=False 时只发头不发体（测 Content-Length 预检）。"""
        conn = http.client.HTTPConnection("127.0.0.1", cls.port, timeout=10)
        conn.putrequest(method, path)
        for k, v in (headers or {}).items():
            conn.putheader(k, v)
        if body is not None and send_body and "Content-Length" not in (headers or {}):
            conn.putheader("Content-Length", str(len(body)))
        conn.endheaders()
        if body is not None and send_body:
            conn.send(body)
        return conn, conn.getresponse()

    def req(self, method, path, body=None, headers=None, auth=True):
        h = dict(headers or {})
        if auth:
            h["Cookie"] = self.cookie
        conn, resp = self._raw(method, path, body, h)
        data = resp.read()
        conn.close()
        return resp.status, data

    # ---- 认证/会话 ----

    def test_api_requires_auth(self):
        status, _ = self.req("GET", "/api/books", auth=False)
        self.assertEqual(status, 401)

    def test_index_html_is_home_alias_after_login(self):
        status, page = self.req("GET", "/index.html")
        self.assertEqual(status, 200)
        self.assertIn("读书角", page.decode())

    def test_login_wrong_passcode_403(self):
        conn, resp = self._raw("POST", "/api/login",
                               json.dumps({"passcode": "definitely-wrong"}).encode(),
                               {"Content-Type": "application/json"})
        self.assertEqual(resp.status, 403)
        resp.read()
        conn.close()

    def test_login_sets_signed_httponly_cookie(self):
        conn, resp = self._raw("POST", "/api/login",
                               json.dumps({"passcode": app.PASSCODE}).encode(),
                               {"Content-Type": "application/json"})
        cookie = resp.getheader("Set-Cookie")
        self.assertEqual(resp.status, 200)
        self.assertIn("HttpOnly", cookie)
        self.assertIn("SameSite=Strict", cookie)
        resp.read()
        conn.close()

    def test_plaintext_passcode_cookie_rejected(self):
        # 加固前的旧式明文 cookie 必须失效
        status, _ = self.req("GET", "/api/books",
                             headers={"Cookie": f"rk={app.PASSCODE}"}, auth=False)
        self.assertEqual(status, 401)

    def test_tampered_session_cookie_rejected(self):
        good = self.cookie.split("=", 1)[1]
        tampered = good[:-2] + ("aa" if not good.endswith("aa") else "bb")
        status, _ = self.req("GET", "/api/books",
                             headers={"Cookie": f"rk={tampered}"}, auth=False)
        self.assertEqual(status, 401)

    # ---- 体积上限（读取前拦截） ----

    def test_login_body_over_4kb_rejected(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        conn.putrequest("POST", "/api/login")
        conn.putheader("Content-Type", "application/json")
        conn.putheader("Content-Length", str(5 * 1024))
        conn.endheaders()
        resp = conn.getresponse()
        self.assertEqual(resp.status, 400)
        resp.read()
        conn.close()

    def test_upload_over_64mb_rejected_before_read(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        conn.putrequest("POST", "/api/upload")
        conn.putheader("Cookie", self.cookie)
        conn.putheader("X-Filename", "big.txt")
        conn.putheader("Content-Length", str(65 * 1024 * 1024))
        conn.endheaders()
        resp = conn.getresponse()  # 服务器应在读体之前直接 413
        self.assertEqual(resp.status, 413)
        resp.read()
        conn.close()

    def test_bg_over_8mb_rejected_before_read(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        conn.putrequest("POST", "/api/bg")
        conn.putheader("Cookie", self.cookie)
        conn.putheader("Content-Length", str(9 * 1024 * 1024))
        conn.endheaders()
        resp = conn.getresponse()
        self.assertEqual(resp.status, 413)
        resp.read()
        conn.close()

    def test_bad_json_400(self):
        status, _ = self.req("POST", "/api/progress", b"{bad",
                             {"Content-Type": "application/json"})
        self.assertEqual(status, 400)

    def test_negative_content_length_400(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        conn.putrequest("POST", "/api/progress")
        conn.putheader("Cookie", self.cookie)
        conn.putheader("Content-Type", "application/json")
        conn.putheader("Content-Length", "-1")
        conn.endheaders()
        resp = conn.getresponse()
        self.assertEqual(resp.status, 400)
        resp.read()
        conn.close()

    def test_csrf_origin_mismatch_403(self):
        status, _ = self.req("POST", "/api/progress",
                             json.dumps({"slug": "x", "ch": 0, "page": 0, "mode": 2}).encode(),
                             {"Content-Type": "application/json",
                              "Origin": "https://evil.example.com"})
        self.assertEqual(status, 403)

    # ---- slug 穿越 ----

    def test_traversal_slug_rejected(self):
        status, _ = self.req("GET", "/api/annotations/..%2F..%2Fetc/0")
        self.assertIn(status, (400, 404))
        status, _ = self.req("GET", "/api/chapter/..%2F..%2Fetc%2Fpasswd/0")
        self.assertIn(status, (400, 404))

    def test_dotdot_slug_400(self):
        status, _ = self.req("GET", "/api/annotations/../0")
        self.assertEqual(status, 400)

    # ---- 上传 symlink 防护 + 并发锁 ----

    def test_upload_symlink_target_rejected(self):
        outside = tempfile.mkdtemp(prefix="rn-outside-")
        self.addCleanup(shutil.rmtree, outside, True)
        link = os.path.join(app.BOOKS_DIR, "evilbook")
        os.symlink(outside, link)
        status, data = self.req(
            "POST", "/api/upload", "第1章 啊\n\n正文正文。".encode(),
            {"X-Filename": "evilbook.txt"})
        self.assertEqual(status, 200)
        self.assertFalse(json.loads(data)["ok"], "symlink 目标上传必须失败")
        self.assertEqual(os.listdir(outside), [], "不得写到 symlink 目标里")
        os.unlink(link)

    def test_upload_and_read_book(self):
        text = "第1章 起\n\n" + "正文。" * 300 + "\n\n第2章 承\n\n" + "正文。" * 300 + \
               "\n\n第3章 合\n\n" + "正文。" * 300
        status, data = self.req("POST", "/api/upload", text.encode(),
                                {"X-Filename": quote("并发测试书.txt")})
        self.assertEqual(json.loads(data)["ok"], True)
        status, data = self.req("GET", "/api/chapter/%s/0" % quote("并发测试书"))
        self.assertEqual(status, 200)

    def test_concurrent_progress_no_corruption(self):
        def write(i):
            self.req("POST", "/api/progress",
                     json.dumps({"slug": "并发测试书", "ch": 0, "page": i, "mode": 2}).encode(),
                     {"Content-Type": "application/json"})
        threads = [threading.Thread(target=write, args=(i,)) for i in range(20)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        with open(app.PROGRESS_FILE, encoding="utf-8") as f:
            prog = json.load(f)  # 文件必须是合法 JSON（无撕裂写）
        self.assertIn("并发测试书", prog)

    def test_concurrent_annotations_no_lost_update(self):
        text = "第1章 起\n\n" + "正文。" * 300 + "\n\n第2章 承\n\n" + "正文。" * 300 + \
               "\n\n第3章 合\n\n" + "正文。" * 300
        status, data = self.req("POST", "/api/upload", text.encode(),
                                {"X-Filename": quote("批注并发书.txt")})
        self.assertTrue(json.loads(data)["ok"])
        slug = "批注并发书"
        qslug = quote(slug)
        n = 12

        def post(i):
            self.req("POST", f"/api/annotations/{qslug}/0",
                     json.dumps({"anchor": f"a{i}", "note": f"n{i}"}).encode(),
                     {"Content-Type": "application/json"})
        threads = [threading.Thread(target=post, args=(i,)) for i in range(n)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        status, data = self.req("GET", f"/api/annotations/{qslug}/0")
        self.assertEqual(len(json.loads(data)), n, "并发写批注不得丢更新")
        # 全书一次拉，只列有批注的章，和单章读口同值
        status, data = self.req("GET", f"/api/annotations/{qslug}")
        self.assertEqual(status, 200)
        whole = json.loads(data)
        self.assertEqual([x["ch"] for x in whole], [0])
        self.assertEqual(len(whole[0]["annos"]), n)
        status, _ = self.req("GET", "/api/annotations/" + quote("不存在的书"))
        self.assertEqual(status, 400)

    # ---- XSS（存储型不可信数据必须转义） ----

    def test_book_title_escaped_on_home(self):
        # 书名含 HTML payload：上传后 slug 被服务端净化，标题原文保留但首页模板必须走 esc
        payload_title = '<img src=x onerror=alert(1)>'
        text = "第1章 起\n\n" + "正文。" * 300 + "\n\n第2章 承\n\n" + "正文。" * 300 + \
               "\n\n第3章 合\n\n" + "正文。" * 300
        status, data = self.req(
            "POST", "/api/upload", text.encode(),
            {"X-Filename": quote(payload_title + ".txt")})
        j = json.loads(data)
        self.assertTrue(j["ok"])
        # slug 被净化（不含 < > 引号），不可信标题只以数据形态存在
        self.assertNotIn("<", j["slug"])
        self.assertNotIn(">", j["slug"])
        status, home = self.req("GET", "/")
        self.assertEqual(status, 200)
        self.assertNotIn("月亮邮局", home.decode("utf-8"), "生产首页不得保留 demo 书名钩子")
        # 首页模板必须对所有书名/章节名/时间走 esc（防回归删 esc 的静态钉）
        status, home = self.req("GET", "/")
        home = home.decode()
        for pinned in ("esc(b.title)", "esc(b.chapters[ch])", "esc(b.created)"):
            self.assertIn(pinned, home, f"首页模板缺少转义点：{pinned}")

    def test_chapter_title_escaped_in_toc_data(self):
        # 章名含 HTML 的书可正常读取（JSON 返回原文，前端渲染层 esc 兜底）
        slug = "img-src-x-onerror-alert-1"
        status, data = self.req("GET", "/api/chapter/%s/0" % quote(slug))
        self.assertEqual(status, 200)
        # 阅读页/目录模板必须有 esc 钉
        status, page = self.req("GET", "/read/%s/0" % quote(slug))
        page = page.decode()
        self.assertIn("function esc(", page)
        self.assertIn("esc(t)", page, "目录渲染必须转义章节名")

    def test_bg_rejects_non_image(self):
        status, data = self.req("POST", "/api/bg", b"this is not an image")
        self.assertEqual(status, 200)
        self.assertFalse(json.loads(data)["ok"], "非图片字节必须被拒")

    def test_concurrent_same_slug_upload(self):
        text = "第1章 起\n\n" + "正文。" * 300 + "\n\n第2章 承\n\n" + "正文。" * 300 + \
               "\n\n第3章 合\n\n" + "正文。" * 300
        results = []

        def up():
            results.append(self.req("POST", "/api/upload", text.encode(),
                                    {"X-Filename": quote("同名单并发书.txt")}))
        threads = [threading.Thread(target=up) for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        oks = [json.loads(d).get("ok") for _, d in results]
        self.assertTrue(all(oks), f"并发同 slug 上传不应互踩：{results}")
        status, data = self.req("GET", "/api/chapter/%s/0" % quote("同名单并发书"))
        self.assertEqual(status, 200)

    # ---- 二期写书：选题 → 认领 → 草稿 → 上架 ----

    def _create_topic(self, **overrides):
        payload = {"prompt": "三个朋友在停电后的书房里发现一封信。", **overrides}
        status, data = self.req(
            "POST", "/api/topics", json.dumps(payload).encode(),
            {"Content-Type": "application/json"})
        self.assertEqual(status, 201, data)
        return json.loads(data)

    def test_writing_topic_requires_complete_typed_input(self):
        status, _ = self.req(
            "POST", "/api/topics",
            json.dumps({"prompt": ""}).encode(),
            {"Content-Type": "application/json"})
        self.assertEqual(status, 400)

    def test_writing_draft_hidden_until_publish_and_publish_is_idempotent(self):
        topic = self._create_topic(prompt="写一场只出现一次的雨。")
        topic_id = topic["id"]
        alder_headers = {"Authorization": "Bearer test-alder-writer-token",
                         "Content-Type": "application/json"}

        status, data = self.req(
            "POST", f"/api/writer/topics/{topic_id}/claim",
            json.dumps({"title": "只出现一次的书", "genre": "城市日常",
                        "cadence": "free", "serial": False, "private": False}).encode(),
            alder_headers, auth=False)
        self.assertEqual(status, 200, data)
        claimed = json.loads(data)
        slug = claimed["claim"]["book_slug"]
        status, birch_claimed = self.req(
            "POST", f"/api/writer/topics/{topic_id}/claim",
            json.dumps({"title": "同一场雨的另一种写法", "genre": "幻想",
                        "cadence": "alternate", "serial": True, "private": False}).encode(),
            {"Authorization": "Bearer test-birch-writer-token",
             "Content-Type": "application/json"}, auth=False)
        self.assertEqual(status, 200, birch_claimed)
        self.assertNotEqual(json.loads(birch_claimed)["claim"]["book_slug"], slug)
        status, public_data = self.req("GET", "/api/topics")
        public_topic = next(t for t in json.loads(public_data) if t["id"] == topic_id)
        self.assertIsNone(public_topic["claims"]["alder"]["title"])
        self.assertIsNone(public_topic["claims"]["birch"]["title"])
        status, private_view = self.req(
            "GET", "/api/writer/topics",
            headers={"Authorization": "Bearer test-alder-writer-token"}, auth=False)
        my_topic = next(t for t in json.loads(private_view) if t["id"] == topic_id)
        self.assertEqual(my_topic["my_claim"]["title"], "只出现一次的书")
        self.assertNotIn("claims", my_topic, "作者接口不得暴露其他人的计划")

        chapter = {"chapter_title": "第一章 灯灭了", "text": "雨落在窗上。"}
        status, _ = self.req(
            "POST", f"/api/writer/topics/{topic_id}/draft", json.dumps(chapter).encode(),
            alder_headers, auth=False)
        self.assertEqual(status, 200)
        status, books = self.req("GET", "/api/books")
        self.assertNotIn(slug, [b["slug"] for b in json.loads(books)], "草稿不得出现在书架")

        chapter["publish_key"] = "publish-once-001"
        status, data = self.req(
            "POST", f"/api/writer/topics/{topic_id}/publish", json.dumps(chapter).encode(),
            alder_headers, auth=False)
        self.assertEqual(status, 200, data)
        self.assertEqual(json.loads(data)["chapter"], 1)
        status, replay = self.req(
            "POST", f"/api/writer/topics/{topic_id}/publish", json.dumps(chapter).encode(),
            alder_headers, auth=False)
        self.assertEqual(status, 200, replay)
        self.assertTrue(json.loads(replay)["replayed"])

        status, books = self.req("GET", "/api/books")
        book = next(b for b in json.loads(books) if b["slug"] == slug)
        self.assertEqual(book["chapters"], ["第一章 灯灭了"])
        self.assertEqual(book["author"], "桤木")
        self.assertEqual(book["latest_chapter"], 1)
        status, content = self.req("GET", f"/api/chapter/{quote(slug)}/0")
        self.assertEqual(json.loads(content)["text"], "雨落在窗上。")

        birch_chapter = {"chapter_title": "第一章 另一扇窗", "text": "白桦写下另一种雨。",
                       "publish_key": "birch-publish-once-001"}
        status, birch_published = self.req(
            "POST", f"/api/writer/topics/{topic_id}/publish", json.dumps(birch_chapter).encode(),
            {"Authorization": "Bearer test-birch-writer-token",
             "Content-Type": "application/json"}, auth=False)
        self.assertEqual(status, 200, birch_published)
        status, books = self.req("GET", "/api/books")
        authored = {b.get("author"): b["slug"] for b in json.loads(books)
                    if b.get("source") == "writing_nook" and b.get("topic_id") == topic_id}
        self.assertEqual(set(authored), {"桤木", "白桦"})
        self.assertNotEqual(authored["桤木"], authored["白桦"])
        status, alder_queue = self.req(
            "GET", "/api/writer/topics",
            headers={"Authorization": "Bearer test-alder-writer-token"}, auth=False)
        self.assertNotIn(topic_id, [t["id"] for t in json.loads(alder_queue)])
        status, cedar_queue = self.req(
            "GET", "/api/writer/topics",
            headers={"Authorization": "Bearer test-cedar-writer-token"}, auth=False)
        self.assertIn(topic_id, [t["id"] for t in json.loads(cedar_queue)])
        status, public_data = self.req("GET", "/api/topics")
        public_topic = next(t for t in json.loads(public_data) if t["id"] == topic_id)
        self.assertEqual(public_topic["claims"]["alder"]["title"], "只出现一次的书")
        self.assertEqual(public_topic["claims"]["birch"]["title"], "同一场雨的另一种写法")

    def test_writer_token_is_actor_bound_and_cannot_open_general_api(self):
        topic = self._create_topic(prompt="让机器自己决定怎么写。")
        token_headers = {"Authorization": "Bearer test-alder-writer-token",
                         "Content-Type": "application/json"}
        status, _ = self.req("GET", "/api/writer/topics", auth=False)
        self.assertEqual(status, 401)
        status, queue = self.req("GET", "/api/writer/topics",
                                 headers={"Authorization": "Bearer test-alder-writer-token"}, auth=False)
        self.assertEqual(status, 200, queue)
        status, claimed = self.req(
            "POST", f"/api/writer/topics/{topic['id']}/claim",
            json.dumps({"actor": "birch", "title": "机器接口认领",
                        "genre": "测试", "cadence": "free",
                        "serial": False, "private": False}).encode(), token_headers, auth=False)
        self.assertEqual(status, 200, claimed)
        self.assertEqual(json.loads(claimed)["claim"]["actor"], "alder")
        status, _ = self.req("GET", "/api/books",
                             headers={"Authorization": "Bearer test-alder-writer-token"}, auth=False)
        self.assertEqual(status, 401, "写作 token 不得扩大为网页全站会话")

    def test_writer_can_start_book_without_human_topic(self):
        headers = {"Authorization": "Bearer test-alder-writer-token",
                   "Content-Type": "application/json"}
        plan = {
            "start_key": "alder-standalone-001",
            "title": "没有选题也想写的书",
            "genre": "随笔",
            "cadence": "free",
            "serial": False,
            "private": False,
            "prompt": "这是桤木自己想写下的。",
        }
        status, data = self.req(
            "POST", "/api/writer/books", json.dumps(plan).encode(), headers, auth=False)
        self.assertEqual(status, 201, data)
        started = json.loads(data)
        topic_id = started["topic"]["id"]
        slug = started["claim"]["book_slug"]
        self.assertFalse(started["replayed"])
        self.assertEqual(started["topic"]["origin"], "writer")
        self.assertEqual(started["topic"]["created_by"], "alder")

        status, replay = self.req(
            "POST", "/api/writer/books", json.dumps(plan).encode(), headers, auth=False)
        self.assertEqual(status, 200, replay)
        self.assertTrue(json.loads(replay)["replayed"])
        changed = dict(plan, title="拿同一把钥匙开的另一本")
        status, _ = self.req(
            "POST", "/api/writer/books", json.dumps(changed).encode(), headers, auth=False)
        self.assertEqual(status, 409)

        status, public = self.req("GET", "/api/topics")
        self.assertNotIn(topic_id, [t["id"] for t in json.loads(public)])
        status, own = self.req(
            "GET", "/api/writer/topics", headers=headers, auth=False)
        self.assertIn(topic_id, [t["id"] for t in json.loads(own)])
        birch_headers = {"Authorization": "Bearer test-birch-writer-token",
                       "Content-Type": "application/json"}
        status, other = self.req(
            "GET", "/api/writer/topics", headers=birch_headers, auth=False)
        self.assertNotIn(topic_id, [t["id"] for t in json.loads(other)])
        status, _ = self.req(
            "POST", f"/api/writer/topics/{topic_id}/claim",
            json.dumps({"title": "越界认领", "genre": "测试", "cadence": "free",
                        "serial": False, "private": False}).encode(),
            birch_headers, auth=False)
        self.assertEqual(status, 409)

        chapter = {
            "chapter_title": "第一章",
            "text": "没有人投题，我也可以把想写的故事放上书架。",
            "publish_key": "alder-standalone-publish-001",
        }
        status, published = self.req(
            "POST", f"/api/writer/topics/{topic_id}/publish",
            json.dumps(chapter).encode(), headers, auth=False)
        self.assertEqual(status, 200, published)
        status, books = self.req("GET", "/api/books")
        book = next(item for item in json.loads(books) if item["slug"] == slug)
        self.assertEqual(len(book["chapter_dates"]), 1)
        self.assertRegex(book["chapter_dates"][0], r"^\d{4}-\d{2}-\d{2}$")

    def test_owner_delete_book_cleans_indexes_and_autonomous_topic(self):
        writer_headers = {"Authorization": "Bearer test-alder-writer-token",
                          "Content-Type": "application/json"}
        plan = {
            "start_key": "delete-standalone-001",
            "title": "待删除测试书",
            "genre": "测试",
            "cadence": "free",
            "serial": False,
            "private": False,
        }
        status, data = self.req(
            "POST", "/api/writer/books", json.dumps(plan).encode(),
            writer_headers, auth=False)
        self.assertEqual(status, 201, data)
        started = json.loads(data)
        topic_id = started["topic"]["id"]
        slug = started["claim"]["book_slug"]
        publish = {"chapter_title": "第一章", "text": "测试正文。",
                   "publish_key": "delete-publish-001"}
        status, _ = self.req(
            "POST", f"/api/writer/topics/{topic_id}/publish",
            json.dumps(publish).encode(), writer_headers, auth=False)
        self.assertEqual(status, 200)
        status, _ = self.req(
            "POST", "/api/library",
            json.dumps({"slug": slug, "status": "reading"}).encode(),
            {"Content-Type": "application/json"})
        self.assertEqual(status, 200)
        status, _ = self.req(
            "POST", "/api/progress",
            json.dumps({"slug": slug, "ch": 0, "page": 0, "mode": 1}).encode(),
            {"Content-Type": "application/json"})
        self.assertEqual(status, 200)

        status, _ = self.req("DELETE", f"/api/books/{quote(slug)}", auth=False)
        self.assertEqual(status, 401)
        status, deleted = self.req("DELETE", f"/api/books/{quote(slug)}")
        self.assertEqual(status, 200, deleted)
        result = json.loads(deleted)
        self.assertEqual(result["slug"], slug)
        self.assertEqual(result["removed_claims"], 1)
        self.assertEqual(result["removed_topics"], 1)
        self.assertFalse(os.path.exists(os.path.join(app.BOOKS_DIR, slug)))
        self.assertNotIn(slug, app.library_statuses())
        self.assertNotIn(slug, app.load_json(app.PROGRESS_FILE, {}))
        self.assertIsNone(app.get_topic(topic_id))
        events = app.load_json(app.WRITING_EVENTS_FILE, [])
        self.assertFalse(any(e.get("topic_id") == topic_id for e in events))
        status, _ = self.req("DELETE", f"/api/books/{quote(slug)}")
        self.assertEqual(status, 404)

    def test_owner_delete_uploaded_book_cleans_reader_state(self):
        status, uploaded = self.req(
            "POST", "/api/upload", "第一段。\n\n第二段。".encode(),
            {"X-Filename": quote("待删除基线.txt")})
        self.assertEqual(status, 200, uploaded)
        slug = json.loads(uploaded)["slug"]
        self.req(
            "POST", "/api/library",
            json.dumps({"slug": slug, "status": "finished"}).encode(),
            {"Content-Type": "application/json"})
        self.req(
            "POST", "/api/progress",
            json.dumps({"slug": slug, "ch": 0, "page": 0, "mode": 1}).encode(),
            {"Content-Type": "application/json"})
        status, deleted = self.req("DELETE", f"/api/books/{quote(slug)}")
        self.assertEqual(status, 200, deleted)
        result = json.loads(deleted)
        self.assertEqual(result["removed_claims"], 0)
        self.assertEqual(result["removed_topics"], 0)
        self.assertNotIn(slug, app.library_statuses())
        self.assertNotIn(slug, app.load_json(app.PROGRESS_FILE, {}))

    def test_owner_delete_one_shared_topic_book_does_not_remove_other_author(self):
        topic = self._create_topic(prompt="同一个选题长出两本书。")
        topic_id = topic["id"]
        slugs = {}
        for actor, token, title in (
                ("alder", "test-alder-writer-token", "桤木的版本"),
                ("birch", "test-birch-writer-token", "白桦的版本")):
            payload = {
                "title": title, "genre": "测试", "cadence": "free",
                "serial": False, "private": False,
                "chapter_title": "第一章", "text": f"{title}正文。",
                "publish_key": f"shared-delete-{actor}-001",
            }
            status, data = self.req(
                "POST", f"/api/writer/topics/{topic_id}/publish",
                json.dumps(payload).encode(),
                {"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
                auth=False)
            self.assertEqual(status, 200, data)
            slugs[actor] = json.loads(data)["claim"]["book_slug"]

        status, deleted = self.req("DELETE", f"/api/books/{quote(slugs['alder'])}")
        self.assertEqual(status, 200, deleted)
        self.assertEqual(json.loads(deleted)["removed_claims"], 1)
        current = app.get_topic(topic_id)
        self.assertIsNotNone(current)
        self.assertNotIn("alder", current["claims"])
        self.assertIn("birch", current["claims"])
        self.assertTrue(os.path.isdir(os.path.join(app.BOOKS_DIR, slugs["birch"])))
        events = app.load_json(app.WRITING_EVENTS_FILE, [])
        self.assertFalse(any(e.get("topic_id") == topic_id and e.get("actor") == "alder"
                             for e in events))
        self.assertTrue(any(e.get("topic_id") == topic_id and e.get("actor") == "birch"
                            for e in events))

    def test_home_exposes_owner_delete_control(self):
        status, page = self.req("GET", "/")
        self.assertEqual(status, 200)
        source = page.decode()
        self.assertIn('class="delete-book"', source)
        self.assertIn("/api/books/", source)
        self.assertIn("method:'DELETE'", source)

    def test_notifier_token_reads_only_topic_created_events(self):
        topic = self._create_topic(prompt="这是通知事件里的主题。")
        publish = {
            "title": "通知事件", "genre": "测试", "cadence": "free",
            "serial": False, "private": False,
            "chapter_title": "第一章", "text": "正文。",
            "publish_key": "notify-publish-001",
        }
        status, _ = self.req(
            "POST", f"/api/writer/topics/{topic['id']}/publish", json.dumps(publish).encode(),
            {"Authorization": "Bearer test-alder-writer-token",
             "Content-Type": "application/json"}, auth=False)
        self.assertEqual(status, 200)
        status, _ = self.req("GET", "/api/notifier/events", auth=False)
        self.assertEqual(status, 401)
        status, data = self.req(
            "GET", "/api/notifier/events",
            headers={"Authorization": "Bearer test-reading-notifier-token"}, auth=False)
        self.assertEqual(status, 200)
        events = json.loads(data)
        self.assertTrue(events)
        self.assertTrue(all(event["kind"] == "topic_created" for event in events))
        event = next(event for event in events if event["topic_id"] == topic["id"])
        self.assertEqual(event["prompt"], "这是通知事件里的主题。")
        self.assertEqual(event["title"], "")
        # 通知员同一拍先拉 events 再拉 reminders，任一 404 整拍作废（10/1 拆分漏搬过）
        status, _ = self.req("GET", "/api/notifier/reminders", auth=False)
        self.assertEqual(status, 401)
        status, data = self.req(
            "GET", "/api/notifier/reminders",
            headers={"Authorization": "Bearer test-reading-notifier-token"}, auth=False)
        self.assertEqual(status, 200)
        self.assertIsInstance(json.loads(data), list)

    def test_writing_draft_symlink_target_rejected(self):
        topic = self._create_topic(prompt="测试草稿不能写穿软链。")
        headers = {"Authorization": "Bearer test-alder-writer-token",
                   "Content-Type": "application/json"}
        status, _ = self.req(
            "POST", f"/api/writer/topics/{topic['id']}/claim",
            json.dumps({"title": "草稿软链保护", "genre": "测试",
                        "cadence": "free", "serial": False, "private": False}).encode(),
            headers, auth=False)
        self.assertEqual(status, 200)
        outside = tempfile.NamedTemporaryFile(prefix="rn-draft-outside-", delete=False)
        outside.write(b"untouched")
        outside.close()
        self.addCleanup(lambda: os.path.exists(outside.name) and os.unlink(outside.name))
        link = os.path.join(app.DRAFTS_DIR, f"{topic['id']}-alder.json")
        os.symlink(outside.name, link)
        self.addCleanup(lambda: os.path.lexists(link) and os.unlink(link))
        payload = {"chapter_title": "第一章", "text": "正文"}
        status, _ = self.req(
            "POST", f"/api/writer/topics/{topic['id']}/draft", json.dumps(payload).encode(),
            headers, auth=False)
        self.assertEqual(status, 400)
        with open(outside.name, "rb") as f:
            self.assertEqual(f.read(), b"untouched")

    def test_serial_topic_can_publish_multiple_chapters(self):
        topic = self._create_topic(prompt="写一个两章连载。")
        headers = {"Authorization": "Bearer test-cedar-writer-token",
                   "Content-Type": "application/json"}
        for i in (1, 2):
            payload = {
                "chapter_title": f"第{i}章",
                "text": f"这是第{i}章。",
                "publish_key": f"serial-publish-{i:03d}",
            }
            if i == 1:
                payload.update({"title": "两章连载", "genre": "测试", "cadence": "daily",
                                "serial": True, "private": False})
            status, data = self.req(
                "POST", f"/api/writer/topics/{topic['id']}/publish", json.dumps(payload).encode(),
                headers, auth=False)
            self.assertEqual(status, 200, data)
        current = next(t for t in app.list_topics() if t["id"] == topic["id"])
        self.assertEqual(current["claims"]["cedar"]["status"], "writing")
        self.assertEqual(current["claims"]["cedar"]["published_count"], 2)

    def test_writing_page_escapes_persisted_topic_fields(self):
        status, page = self.req("GET", "/write")
        self.assertEqual(status, 200)
        source = page.decode()
        for pinned in ("esc(t.prompt", "Object.entries(t.claims", "已有回应"):
            self.assertIn(pinned, source)
        self.assertNotIn("上架这一章", source)
        self.assertNotIn("连载频率", source)

    def test_reader_session_cannot_claim_draft_or_publish_as_writer(self):
        topic = self._create_topic(prompt="读者不替作者按上架。")
        for action in ("claim", "draft", "publish"):
            status, _ = self.req(
                "POST", f"/api/topics/{topic['id']}/{action}",
                json.dumps({"actor": "alder"}).encode(),
                {"Content-Type": "application/json"})
            self.assertEqual(status, 404, action)

    def test_library_status_roundtrip_and_home_groups(self):
        text = "第1章 起\n\n" + "正文。" * 300 + "\n\n第2章 合\n\n" + "正文。" * 300
        status, data = self.req(
            "POST", "/api/upload", text.encode(), {"X-Filename": quote("书架状态测试.txt")})
        self.assertTrue(json.loads(data)["ok"])
        slug = json.loads(data)["slug"]
        for value in ("reading", "finished", "unread"):
            status, saved = self.req(
                "POST", "/api/library",
                json.dumps({"slug": slug, "status": value}).encode(),
                {"Content-Type": "application/json"})
            self.assertEqual(status, 200, saved)
            status, library = self.req("GET", "/api/library")
            self.assertEqual(json.loads(library)[slug], value)
        status, _ = self.req(
            "POST", "/api/library",
            json.dumps({"slug": slug, "status": "abandoned"}).encode(),
            {"Content-Type": "application/json"})
        self.assertEqual(status, 400)
        status, home = self.req("GET", "/")
        source = home.decode()
        for pinned in ("正在看", "未读", "已读完", "<details>", "fetch('/api/library')"):
            self.assertIn(pinned, source)

    def test_agent_read_and_actor_specific_annotation_reply(self):
        text = "第1章 起\n\n" + "这一行值得讨论。" * 80 + "\n\n第2章 合\n\n" + "正文。" * 300
        status, uploaded = self.req(
            "POST", "/api/upload", text.encode(), {"X-Filename": quote("机器共读测试.txt")})
        slug = json.loads(uploaded)["slug"]
        status, _ = self.req(
            "POST", f"/api/annotations/{quote(slug)}/0",
            json.dumps({"anchor": "这一行值得讨论", "note": "你们怎么看？"}).encode(),
            {"Content-Type": "application/json"})
        self.assertEqual(status, 200)
        agent_headers = {"Authorization": "Bearer test-alder-writer-token"}
        status, books = self.req("GET", "/api/agent/books", headers=agent_headers, auth=False)
        self.assertIn(slug, [book["slug"] for book in json.loads(books)])
        status, chapter = self.req(
            "GET", f"/api/agent/books/{quote(slug)}/chapters/0",
            headers=agent_headers, auth=False)
        self.assertEqual(status, 200)
        self.assertIn("这一行值得讨论", json.loads(chapter)["text"])

        status, pending = self.req(
            "GET", "/api/agent/annotations/pending", headers=agent_headers, auth=False)
        mine = next(item for item in json.loads(pending) if item["book"] == slug)
        reply_path = (
            f"/api/agent/annotations/{quote(slug)}/0/{mine['annotation_id']}/reply"
        )
        status, first = self.req(
            "POST", reply_path, json.dumps({"text": "我看见了。"}).encode(),
            {**agent_headers, "Content-Type": "application/json"}, auth=False)
        self.assertEqual(status, 200, first)
        self.assertFalse(json.loads(first)["replayed"])
        status, replay = self.req(
            "POST", reply_path, json.dumps({"text": "不会重复追加。"}).encode(),
            {**agent_headers, "Content-Type": "application/json"}, auth=False)
        self.assertTrue(json.loads(replay)["replayed"])
        status, pending = self.req(
            "GET", "/api/agent/annotations/pending", headers=agent_headers, auth=False)
        self.assertNotIn(mine["annotation_id"], [item["annotation_id"] for item in json.loads(pending)])
        status, birch_pending = self.req(
            "GET", "/api/agent/annotations/pending",
            headers={"Authorization": "Bearer test-birch-writer-token"}, auth=False)
        self.assertIn(mine["annotation_id"], [item["annotation_id"] for item in json.loads(birch_pending)])
        status, annos = self.req("GET", f"/api/annotations/{quote(slug)}/0")
        replies = json.loads(annos)[0]["replies"]
        self.assertEqual(replies, [{"actor": "alder", "text": "我看见了。", "ts": replies[0]["ts"]}])

    def test_agent_summary_is_content_free_counts(self):
        topic = self._create_topic(prompt="这个主题不会出现在摘要里。")
        headers = {"Authorization": "Bearer test-alder-writer-token",
                   "Content-Type": "application/json"}
        status, _ = self.req(
            "POST", f"/api/writer/topics/{topic['id']}/draft",
            json.dumps({"title": "摘要测试", "genre": "测试", "cadence": "daily",
                        "serial": True, "private": False,
                        "chapter_title": "第一章", "text": "草稿正文"}).encode(),
            headers, auth=False)
        self.assertEqual(status, 200)
        status, summary = self.req(
            "GET", "/api/agent/summary",
            headers={"Authorization": "Bearer test-alder-writer-token"}, auth=False)
        body = json.loads(summary)
        self.assertEqual(set(body), {
            "available_topics", "own_active", "own_serials_due", "own_drafts",
            "pending_annotations", "generated_at",
        })
        self.assertGreaterEqual(body["own_active"], 1)
        self.assertGreaterEqual(body["own_drafts"], 1)
        self.assertNotIn("主题", json.dumps(body, ensure_ascii=False))

    def test_due_reminders_cadence_is_due_once_per_claim_update(self):
        topic = self._create_topic(prompt="提醒妹妹回来看一眼。")
        headers = {"Authorization": "Bearer test-cedar-writer-token",
                   "Content-Type": "application/json"}
        status, _ = self.req(
            "POST", f"/api/writer/topics/{topic['id']}/claim",
            json.dumps({"title": "提醒测试", "genre": "测试", "cadence": "daily",
                        "serial": True, "private": False}).encode(),
            headers, auth=False)
        self.assertEqual(status, 200)
        path = app.topic_path(topic["id"])
        stored = app.load_json(path, {})
        stored["claims"]["cedar"]["updated_epoch"] = 1000
        app.save_json(path, stored)
        early = app.due_reminders(now=1000 + 23 * 3600)
        due = app.due_reminders(now=1000 + 24 * 3600)
        self.assertEqual(early, [])
        self.assertEqual(len(due), 1)
        self.assertEqual(due[0]["title"], "提醒测试")
        self.assertEqual(due[0]["actor"], "cedar")
        self.assertEqual(due[0]["id"], app.due_reminders(now=1000 + 30 * 3600)[0]["id"])

    # ---- 响应头 / DeepSeek 开关 ----

    def test_security_headers_present(self):
        conn, resp = self._raw("GET", "/api/books", headers={"Cookie": self.cookie})
        for h in ("X-Content-Type-Options", "X-Frame-Options",
                  "Content-Security-Policy", "Referrer-Policy"):
            self.assertIsNotNone(resp.getheader(h), h)
        resp.read()
        conn.close()

class ConfigFailClosedTests(unittest.TestCase):
    """配置 fail-closed：在沙盒副本里跑子进程验证（不碰真配置）。"""

    def _run_with_config(self, config_text):
        tmp = tempfile.mkdtemp(prefix="rn-cfg-")
        self.addCleanup(shutil.rmtree, tmp, True)
        # app.py 拆模块后依赖同目录的 annotations/annotation_* 模块，副本要一起带过去
        for name in os.listdir(APP_DIR):
            if name.endswith(".py"):
                shutil.copy(os.path.join(APP_DIR, name), os.path.join(tmp, name))
        if config_text is not None:
            with open(os.path.join(tmp, "config.json"), "w") as f:
                f.write(config_text)
        return subprocess.run([sys.executable, os.path.join(tmp, "app.py")],
                              capture_output=True, text=True, timeout=10)

    def test_missing_config_refuses_start(self):
        r = self._run_with_config(None)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("拒绝启动", r.stderr)

    def test_broken_json_refuses_start(self):
        r = self._run_with_config("{broken")
        self.assertNotEqual(r.returncode, 0)

    def test_default_passcode_refuses_start(self):
        r = self._run_with_config(json.dumps({"passcode": "0000"}))
        self.assertNotEqual(r.returncode, 0)

    def test_production_requires_loopback_and_secure(self):
        r = self._run_with_config(json.dumps({
            "passcode": "some-strong-pass", "production": True,
            "host": "0.0.0.0", "secure_cookies": False}))
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("production", r.stderr)

    def test_string_typed_bool_config_refuses_start(self):
        # 布尔配置写错类型（字符串 "false"/"true"）必须拒绝启动，不得静默解释
        for key in ("deepseek_enabled", "secure_cookies", "production"):
            r = self._run_with_config(json.dumps({"passcode": "some-strong-pass", key: "false"}))
            self.assertNotEqual(r.returncode, 0, key)
            self.assertIn(key, r.stderr)

    def test_writer_tokens_wrong_shape_refuses_start(self):
        r = self._run_with_config(json.dumps({
            "passcode": "some-strong-pass", "writer_tokens": ["not-an-object"]}))
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("writer_tokens", r.stderr)

    def test_notifier_token_wrong_type_refuses_start(self):
        r = self._run_with_config(json.dumps({
            "passcode": "some-strong-pass", "notifier_token": 123}))
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("notifier_token", r.stderr)

    def test_deepseek_defaults_off_when_omitted(self):
        # 不读取本地 demo 的真实开关；在合成配置里验证缺省值。
        tmp = tempfile.mkdtemp(prefix="rn-cfg-")
        self.addCleanup(shutil.rmtree, tmp, True)
        for name in os.listdir(APP_DIR):
            if name.endswith(".py"):
                shutil.copy(os.path.join(APP_DIR, name), os.path.join(tmp, name))
        with open(os.path.join(tmp, "config.json"), "w") as f:
            json.dump({"passcode": "some-strong-pass"}, f)
        r = subprocess.run(
            [sys.executable, "-c", "import app; print(app.DEEPSEEK_ENABLED)"],
            cwd=tmp, capture_output=True, text=True, timeout=10)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip(), "False")


if __name__ == "__main__":
    unittest.main()
