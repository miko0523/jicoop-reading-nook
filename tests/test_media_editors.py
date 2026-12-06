# 专项：导入书音频维护权 media_editors
# 跑法：在仓库根目录 python3 -m pytest -q tests/test_media_editors.py
# 覆盖：
#   1. 列入 media_editors 的 actor 可给导入书传素材并读回；未列入 / 没有该字段 → 403；
#   2. 列入者对导入书 revise 仍 403（只放行素材，不放行正文）；
#   3. 同一 actor 对别人的 writing_nook 书仍 403；writing_nook 书写了该字段也不放行非作者；
#   4. 字段畸形一律拒绝（不宽松放行，哪怕名单里有合法项）；
#   5. writing_nook 作者原有行为不变；
#   6. 导入书无 topic/author：media_revisions.json、chapter_media_updated 事件、旧件备份、key 重放幂等照常。
import base64
import http.client
import json
import os
import shutil
import sys
import tempfile
import threading
import unittest
from urllib.parse import quote
from member_fixture import TEST_MEMBERS

APP_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "app")

# 与 test_chapter_media.py 同款沙盒：复制 app 全部 .py 到临时目录、写合成口令配置后导入。
_SANDBOX = tempfile.mkdtemp(prefix="rn-media-editors-sandbox-")
for _name in os.listdir(APP_DIR):
    if _name.endswith(".py"):
        shutil.copy(os.path.join(APP_DIR, _name), os.path.join(_SANDBOX, _name))
with open(os.path.join(_SANDBOX, "config.json"), "w", encoding="utf-8") as _f:
    json.dump({"passcode": "unit-test-passcode-9f3k", "host": "127.0.0.1", "members": TEST_MEMBERS}, _f)
sys.path.insert(0, _SANDBOX)

import chapter_media  # noqa: E402
import chapter_revision  # noqa: E402
import media_access  # noqa: E402
import web_static  # noqa: E402

import app  # noqa: E402

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
WEBP = b"RIFF" + b"\x10\x00\x00\x00" + b"WEBP" + b"VP8 " + b"\x00" * 16
M4A = b"\x00\x00\x00\x18" + b"ftyp" + b"M4A " + b"\x00" * 32


def b64(raw):
    return base64.b64encode(raw).decode("ascii")


def make_book(slug, source, author=None, editors="__unset__"):
    """导入书的 meta 与 app.import_book 落盘形状一致：没有 author / status。"""
    bdir = os.path.join(app.BOOKS_DIR, slug)
    os.makedirs(os.path.join(bdir, "chapters"))
    with open(os.path.join(bdir, "chapters", "000.txt"), "w", encoding="utf-8") as f:
        f.write("第一章正文。\n")
    meta = {"title": slug, "chapters": ["第一章"], "created": "2026-10-02 10:00"}
    if source:
        meta["source"] = source
    if author:
        meta["author"] = app.WRITER_NAMES[author]
        meta["status"] = "published"
    if editors != "__unset__":
        meta["media_editors"] = editors
    app.save_json(os.path.join(bdir, "meta.json"), meta)
    return slug


class MediaEditorsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="rn-media-editors-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        app.BOOKS_DIR = os.path.join(self.tmp, "books")
        app.TOPICS_DIR = os.path.join(self.tmp, "no-topics")  # 故意不建：导入书的素材路径不碰 topic
        app.WRITING_EVENTS_FILE = os.path.join(self.tmp, "writing_events.json")
        web_static.MEDIA_DIR = os.path.join(self.tmp, "media")
        os.makedirs(app.BOOKS_DIR, exist_ok=True)
        self.imported = make_book("克拉拉与太阳", "imported", editors=["birch"])

    def _upload(self, slug, actor, key, **fields):
        data = {"media_key": key}
        data.update(fields)
        return chapter_media.set_chapter_media(slug, 0, actor, data)

    def _manifest(self, slug):
        return app.load_json(os.path.join(web_static.MEDIA_DIR, slug, "chapters", "0.json"), None)

    # 1：列入者可传可读回，未列入 / 无字段 403
    def test_listed_actor_uploads_to_imported_book_and_reads_back(self):
        result = self._upload(self.imported, "birch", "editor-0001",
                              banner=b64(PNG), audio=[{"data": b64(M4A), "dur": 12.5}])
        self.assertFalse(result["replayed"])
        self.assertEqual(self._manifest(self.imported),
                         {"banner": "banner.png", "audio": [{"src": "00.m4a", "dur": 12.5}]})
        cdir = os.path.join(web_static.MEDIA_DIR, self.imported, "chapters", "0")
        with open(os.path.join(cdir, "banner.png"), "rb") as f:
            self.assertEqual(f.read(), PNG)
        with open(os.path.join(cdir, "00.m4a"), "rb") as f:
            self.assertEqual(f.read(), M4A)

    def test_unlisted_actor_and_missing_field_rejected(self):
        with self.assertRaises(PermissionError):
            self._upload(self.imported, "alder", "editor-0002", banner=b64(PNG))
        with self.assertRaises(PermissionError):
            self._upload(self.imported, "cedar", "editor-0003", banner=b64(PNG))
        no_field = make_book("没配名单的导入书", "imported")
        with self.assertRaises(PermissionError):
            self._upload(no_field, "birch", "editor-0004", banner=b64(PNG))
        self.assertIsNone(self._manifest(self.imported))
        self.assertIsNone(self._manifest(no_field))

    # 2：列入者不能改正文
    def test_editor_cannot_revise_imported_book(self):
        with self.assertRaises(PermissionError):
            chapter_revision.revise_chapter(self.imported, 0, "birch", {
                "text": "偷改的正文。\n", "revision_key": "revise-by-editor",
            })
        with open(os.path.join(app.BOOKS_DIR, self.imported, "chapters", "000.txt"),
                  encoding="utf-8") as f:
            self.assertEqual(f.read(), "第一章正文。\n")
        self.assertFalse(os.path.exists(os.path.join(app.BOOKS_DIR, self.imported, "revisions.json")))

    # 3：对别人的 writing_nook 书仍 403；writing_nook 书写了字段也不放行
    def test_editor_still_rejected_on_others_writing_nook_book(self):
        others = make_book("桤木的书", "writing_nook", author="alder")
        with self.assertRaises(PermissionError):
            self._upload(others, "birch", "editor-0005", banner=b64(PNG))
        self.assertIsNone(self._manifest(others))

    def test_media_editors_ignored_on_writing_nook_book(self):
        slug = make_book("桤木写了名单的书", "writing_nook", author="alder", editors=["birch", "cedar"])
        for actor in ("birch", "cedar"):
            with self.assertRaises(PermissionError):
                self._upload(slug, actor, f"editor-wn-{actor}", banner=b64(PNG))
        self.assertIsNone(self._manifest(slug))
        # 作者本人照常
        self.assertEqual(self._upload(slug, "alder", "editor-wn-author", banner=b64(PNG))["banner"],
                         "banner.png")

    # 4：字段畸形一律拒绝（含名单里混着合法项）
    def test_malformed_field_rejected(self):
        bad_values = ["birch", {"birch": True}, ["birch", 1], ["birch", ""], ["birch", None], [["birch"]],
                      ["birch", {"x": 1}], ["birch", True], None, [], True, 5, ""]
        for i, value in enumerate(bad_values):
            with self.subTest(value=value):
                slug = make_book(f"畸形名单书{i}", "imported", editors=value)
                with self.assertRaises(PermissionError):
                    self._upload(slug, "birch", f"editor-bad-{i:04d}", banner=b64(PNG))
                self.assertIsNone(self._manifest(slug))
        # 名单里的合法项也不能借畸形名单放行：["alder", 5] 里的 alder 一样被拒
        slug = make_book("混合畸形名单书", "imported", editors=["alder", 5])
        with self.assertRaises(PermissionError):
            self._upload(slug, "alder", "editor-bad-mixed", banner=b64(PNG))

    def test_is_media_editor_unit(self):
        self.assertTrue(media_access.is_media_editor({"source": "imported", "media_editors": ["birch"]}, "birch"))
        self.assertFalse(media_access.is_media_editor({"source": "imported", "media_editors": ["birch"]}, "alder"))
        self.assertFalse(media_access.is_media_editor({"source": "writing_nook", "media_editors": ["birch"]}, "birch"))
        self.assertFalse(media_access.is_media_editor({"media_editors": ["birch"]}, "birch"))
        self.assertFalse(media_access.is_media_editor({"source": "imported"}, "birch"))
        self.assertFalse(media_access.is_media_editor(None, "birch"))

    # 5：writing_nook 作者原有行为不变
    def test_author_behavior_unchanged(self):
        slug = make_book("桤木自己的书", "writing_nook", author="alder")
        self.assertEqual(self._upload(slug, "alder", "author-0001", banner=b64(PNG))["banner"], "banner.png")
        with self.assertRaises(PermissionError):
            self._upload(slug, "birch", "author-0002", banner=b64(PNG))
        with self.assertRaises(PermissionError):
            self._upload(slug, "cedar", "author-0003", banner=b64(PNG))
        # 作者名单外的旧书（没有 source）仍拒
        legacy = make_book("无来源旧书", None, author="alder")
        with self.assertRaises(PermissionError):
            self._upload(legacy, "alder", "author-0004", banner=b64(PNG))

    # 6：导入书没有 topic/author，幂等/事件/备份照常
    def test_replay_events_history_and_backup_on_imported_book(self):
        payload = {"banner": b64(PNG), "audio": [{"data": b64(M4A), "dur": 8}]}
        first = self._upload(self.imported, "birch", "idem-0001", **payload)
        replayed = self._upload(self.imported, "birch", "idem-0001", **payload)
        self.assertTrue(replayed["replayed"])
        self.assertEqual(replayed["audio"], first["audio"])
        bdir = os.path.join(app.BOOKS_DIR, self.imported)
        history = app.load_json(os.path.join(bdir, "media_revisions.json"), None)
        self.assertEqual(len(history), 1)
        self.assertEqual(history[0]["key"], "idem-0001")
        self.assertEqual(history[0]["actor"], "birch")
        events = [e for e in app.load_json(app.WRITING_EVENTS_FILE, [])
                  if e.get("kind") == "chapter_media_updated"]
        self.assertEqual(len(events), 1)
        self.assertEqual((events[0]["book"], events[0]["actor"], events[0]["chapter"]), (self.imported, "birch", 1))
        # 同 key 换内容 → 冲突，不冒充成功
        with self.assertRaises(chapter_revision.KeyConflict):
            self._upload(self.imported, "birch", "idem-0001", banner=b64(WEBP))
        # 只换横幅：旧横幅进 backup-*，语音原地不动，历史第二条带 backup 名
        replaced = self._upload(self.imported, "birch", "idem-0002", banner=b64(WEBP))
        self.assertTrue(replaced["backup"].startswith("backup-"))
        cdir = os.path.join(web_static.MEDIA_DIR, self.imported, "chapters", "0")
        self.assertTrue(os.path.isfile(os.path.join(cdir, replaced["backup"], "banner.png")))
        self.assertTrue(os.path.isfile(os.path.join(cdir, "00.m4a")))
        self.assertEqual(len(app.load_json(os.path.join(bdir, "media_revisions.json"), [])), 2)
        # 素材路径从头到尾没碰 topic 目录
        self.assertFalse(os.path.exists(app.TOPICS_DIR))
        # 单独删除也走同一道权限
        cleared = self._upload(self.imported, "birch", "idem-0003", clear_audio=True)
        self.assertEqual(cleared["audio"], [])
        with self.assertRaises(PermissionError):
            self._upload(self.imported, "alder", "idem-0004", clear_audio=True)


class MediaEditorsRouteTests(unittest.TestCase):
    """路由级：真 bearer token，列入者 media 200 / revise 403，未列入 403，别人的书 403。"""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="rn-media-editors-http-")
        app.BOOKS_DIR = os.path.join(cls.tmp, "books")
        app.WRITING_EVENTS_FILE = os.path.join(cls.tmp, "writing_events.json")
        app.PROGRESS_FILE = os.path.join(cls.tmp, "progress.json")
        web_static.MEDIA_DIR = os.path.join(cls.tmp, "media")
        web_static.WEB_DIR = os.path.join(cls.tmp, "web")
        app.WRITER_TOKENS = {"alder": "test-alder-writer-token", "birch": "test-birch-writer-token"}
        os.makedirs(app.BOOKS_DIR, exist_ok=True)
        cls.imported = make_book("克拉拉与太阳", "imported", editors=["birch"])
        cls.others = make_book("桤木的路由书", "writing_nook", author="alder")
        cls.server = app.ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def _req(self, method, path, body=None, headers=None):
        path = "/".join(quote(p, safe="") for p in path.split("/"))
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        conn.putrequest(method, path)
        for k, v in (headers or {}).items():
            conn.putheader(k, v)
        if body is not None:
            conn.putheader("Content-Length", str(len(body)))
        conn.endheaders()
        if body is not None:
            conn.send(body)
        resp = conn.getresponse()
        data = resp.read()
        conn.close()
        return resp.status, data

    def _login_cookie(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        body = json.dumps({"passcode": app.PASSCODE}).encode()
        conn.putrequest("POST", "/api/login")
        conn.putheader("Content-Length", str(len(body)))
        conn.endheaders()
        conn.send(body)
        resp = conn.getresponse()
        cookie = resp.getheader("Set-Cookie").split(";")[0]
        resp.read()
        conn.close()
        return cookie

    @staticmethod
    def _auth(actor):
        return {"Authorization": f"Bearer test-{actor}-writer-token", "Content-Type": "application/json"}

    def test_media_editor_roundtrip_and_boundaries(self):
        media_path = f"/api/writer/books/{self.imported}/chapters/0/media"
        payload = json.dumps({"banner": b64(PNG), "audio": [{"data": b64(M4A), "dur": 9.5}],
                              "media_key": "route-editor-1"}).encode()
        # 列入者 200，读回走 /v2/covers 同一 URL
        status, data = self._req("POST", media_path, payload, self._auth("birch"))
        self.assertEqual(status, 200, data)
        self.assertEqual(json.loads(data)["audio"], [{"src": "00.m4a", "dur": 9.5}])
        cookie = self._login_cookie()
        base = f"/v2/covers/{self.imported}/chapters"
        status, data = self._req("GET", f"{base}/0.json", headers={"Cookie": cookie})
        self.assertEqual((status, json.loads(data)["banner"]), (200, "banner.png"))
        status, data = self._req("GET", f"{base}/0/00.m4a", headers={"Cookie": cookie})
        self.assertEqual((status, data), (200, M4A))
        # 重放幂等
        status, data = self._req("POST", media_path, payload, self._auth("birch"))
        self.assertEqual((status, json.loads(data)["replayed"]), (200, True))
        # 未列入的 alder → 403；无 token → 401
        status, _ = self._req("POST", media_path, json.dumps({
            "banner": b64(PNG), "media_key": "route-editor-2"}).encode(), self._auth("alder"))
        self.assertEqual(status, 403)
        status, _ = self._req("POST", media_path, payload)
        self.assertEqual(status, 401)
        # 列入者 revise 导入书 → 403，正文原样
        status, _ = self._req("POST", f"/api/writer/books/{self.imported}/chapters/0/revise",
                              json.dumps({"text": "偷改。", "revision_key": "route-revise-1"}).encode(),
                              self._auth("birch"))
        self.assertEqual(status, 403)
        with open(os.path.join(app.BOOKS_DIR, self.imported, "chapters", "000.txt"), encoding="utf-8") as f:
            self.assertEqual(f.read(), "第一章正文。\n")
        # 同一个 birch 对桤木的 writing_nook 书 media → 403
        status, _ = self._req("POST", f"/api/writer/books/{self.others}/chapters/0/media", json.dumps({
            "banner": b64(PNG), "media_key": "route-editor-3"}).encode(), self._auth("birch"))
        self.assertEqual(status, 403)


if __name__ == "__main__":
    unittest.main()
