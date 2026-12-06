# 专项：作者修改自己书的已上架章节
# 跑法：在仓库根目录 python3 -m unittest tests.test_chapter_revision -v
# 覆盖验收五条：
#   1. 作者改自己书成功（正文+章名），旧版留档 chapters/NNN.v1.txt 不删；
#   2. 非作者（别的 writer token）与导入书（source=imported）被拒 403；
#   3. 同 revision_key 重发返回首次结果（replayed），不改第二次；
#   4. 锚句被改掉的批注不删、标 anchor_gone=true，GET 批注口透出原句与状态；
#   5. 锚句没被动到的批注原位不动（无 anchor_gone 字段，p/o 不变）。
# 另附：chapter_revised 事件记账（且不发批注通知）、MCP revise 路由。
import json
import os
import shutil
import sys
import tempfile
import unittest
from member_fixture import TEST_MEMBERS

APP_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "app")

# 与 test_app.py 同款沙盒：复制 app 全部 .py 到临时目录、写合成口令配置后导入，
# 不碰 app/config.json 现役文件。
_SANDBOX = tempfile.mkdtemp(prefix="rn-revise-sandbox-")
for _name in os.listdir(APP_DIR):
    if _name.endswith(".py"):
        shutil.copy(os.path.join(APP_DIR, _name), os.path.join(_SANDBOX, _name))
with open(os.path.join(_SANDBOX, "config.json"), "w", encoding="utf-8") as _f:
    json.dump({"passcode": "unit-test-passcode-9f3k", "host": "127.0.0.1", "members": TEST_MEMBERS}, _f)
sys.path.insert(0, _SANDBOX)

import annotation_events  # noqa: E402
import chapter_revision  # noqa: E402

import app  # noqa: E402


class ChapterRevisionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="rn-revise-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        app.BOOKS_DIR = os.path.join(self.tmp, "books")
        app.WRITING_EVENTS_FILE = os.path.join(self.tmp, "writing_events.json")
        annotation_events.EVENTS_FILE = os.path.join(self.tmp, "annotation_events.json")
        os.makedirs(app.BOOKS_DIR, exist_ok=True)
        self.slug = self._make_book()
        self.events_before = len(app.load_json(app.WRITING_EVENTS_FILE, []))

    def _make_book(self, actor="alder", source="writing_nook"):
        slug = f"测试书-{actor}-{source}"
        bdir = os.path.join(app.BOOKS_DIR, slug)
        os.makedirs(os.path.join(bdir, "chapters"))
        os.makedirs(os.path.join(bdir, "annotations"))
        with open(os.path.join(bdir, "chapters", "000.txt"), "w", encoding="utf-8") as f:
            f.write("月亮升起来了。\n兔子还在写信。\n")
        meta = {
            "title": "测试书",
            "chapters": ["第一章 月亮"],
            "created": "2026-10-01 10:00",
            "status": "published",
            "author": app.WRITER_NAMES[actor],
            "source": source,
        }
        app.save_json(os.path.join(bdir, "meta.json"), meta)
        return slug

    def _revise(self, slug, idx, actor, data):
        return chapter_revision.revise_chapter(slug, idx, actor, data)

    # 验收 1：作者改自己书成功，旧版在
    def test_author_revises_own_chapter_and_old_version_kept(self):
        result = self._revise(self.slug, 0, "alder", {
            "text": "月亮升起来了。\n兔子把信寄出去了。\n",
            "chapter_title": "第一章 月亮（修订）",
            "revision_key": "revise-0001",
        })
        self.assertFalse(result["replayed"])
        self.assertEqual(result["version"], 1)
        self.assertEqual(result["backup"], "000.v1.txt")
        self.assertEqual(result["title"], "第一章 月亮（修订）")
        bdir = os.path.join(app.BOOKS_DIR, self.slug)
        with open(os.path.join(bdir, "chapters", "000.txt"), encoding="utf-8") as f:
            self.assertIn("兔子把信寄出去了。", f.read())
        with open(os.path.join(bdir, "chapters", "000.v1.txt"), encoding="utf-8") as f:
            old = f.read()
        self.assertIn("兔子还在写信。", old)
        meta = app.load_json(os.path.join(bdir, "meta.json"), {})
        self.assertEqual(meta["chapters"][0], "第一章 月亮（修订）")
        # 再改一次：v1 不动，新增 v2
        self._revise(self.slug, 0, "alder", {
            "text": "月亮升起来了。\n兔子睡着了。\n",
            "revision_key": "revise-0002",
        })
        with open(os.path.join(bdir, "chapters", "000.v1.txt"), encoding="utf-8") as f:
            self.assertEqual(f.read(), old)
        with open(os.path.join(bdir, "chapters", "000.v2.txt"), encoding="utf-8") as f:
            self.assertIn("兔子把信寄出去了。", f.read())

    # 验收 2：非作者与导入书被拒
    def test_non_author_and_imported_book_rejected(self):
        with self.assertRaises(PermissionError):
            self._revise(self.slug, 0, "birch", {
                "text": "猫改的字。", "revision_key": "revise-birch-1",
            })
        imported = self._make_book(actor="alder", source="imported")
        with self.assertRaises(PermissionError):
            self._revise(imported, 0, "alder", {
                "text": "改导入书。", "revision_key": "revise-imp-1",
            })
        # 什么都没写：目录里没有留档文件
        bdir = os.path.join(app.BOOKS_DIR, self.slug)
        self.assertFalse(os.path.exists(os.path.join(bdir, "chapters", "000.v1.txt")))

    def test_bad_inputs_rejected(self):
        with self.assertRaises(ValueError):
            self._revise(self.slug, 0, "alder", {"text": "x", "revision_key": "短"})
        with self.assertRaises(ValueError):
            self._revise(self.slug, 0, "alder", {"revision_key": "revise-0001"})
        with self.assertRaises(LookupError):
            self._revise(self.slug, 9, "alder", {
                "text": "越界章。", "revision_key": "revise-0001",
            })
        with self.assertRaises(LookupError):
            self._revise("不存在的书", 0, "alder", {
                "text": "x", "revision_key": "revise-0001",
            })

    # 验收 3：同 key 重发幂等
    def test_same_revision_key_replays_without_rewrite(self):
        first = self._revise(self.slug, 0, "alder", {
            "text": "第一版修订。\n", "revision_key": "revise-idem-1",
        })
        replayed = self._revise(self.slug, 0, "alder", {
            "text": "假装重发时内容变了。\n", "revision_key": "revise-idem-1",
        })
        self.assertTrue(replayed["replayed"])
        self.assertEqual(replayed["version"], first["version"])
        self.assertEqual(replayed["backup"], first["backup"])
        bdir = os.path.join(app.BOOKS_DIR, self.slug)
        with open(os.path.join(bdir, "chapters", "000.txt"), encoding="utf-8") as f:
            self.assertEqual(f.read(), "第一版修订。")
        # 不重写就不产生第二个留档，也不多记事件
        self.assertFalse(os.path.exists(os.path.join(bdir, "chapters", "000.v2.txt")))
        events = app.load_json(app.WRITING_EVENTS_FILE, [])
        revised = [e for e in events[self.events_before:] if e.get("kind") == "chapter_revised"]
        self.assertEqual(len(revised), 1)
        self.assertEqual(revised[0]["actor"], "alder")
        self.assertEqual(revised[0]["chapter"], 1)
        self.assertEqual(revised[0]["version"], 1)

    # 验收 4 + 5：锚句被改 → 批注标「原文已不在」且仍在；未划句 → 原位不动
    def test_orphaned_anchor_marked_and_untouched_annotations_kept(self):
        bdir = os.path.join(app.BOOKS_DIR, self.slug)
        ap = os.path.join(bdir, "annotations", "000.json")
        app.save_json(ap, [
            {"id": "aaaa1111", "anchor": "兔子还在写信。", "note": "这里好戳",
             "who": "user", "ts": "2026-10-01 11:00", "replies": [], "kind": "thought",
             "p": 1, "o": 0},
            {"id": "bbbb2222", "anchor": "月亮升起来了。", "note": "",
             "who": "user", "ts": "2026-10-01 11:01", "replies": [], "kind": "highlight",
             "p": 0, "o": 0},
        ])
        result = self._revise(self.slug, 0, "alder", {
            "text": "月亮升起来了。\n兔子把信烧了。\n",
            "revision_key": "revise-anno-1",
        })
        self.assertEqual(result["anchor_gone"], 1)
        items = app.load_json(ap, [])
        self.assertEqual(len(items), 2)  # 一条都不删
        gone, kept = items
        self.assertEqual(gone["id"], "aaaa1111")
        self.assertTrue(gone["anchor_gone"])
        self.assertEqual(gone["anchor"], "兔子还在写信。")  # 原句直接透出
        self.assertEqual(kept["id"], "bbbb2222")
        self.assertNotIn("anchor_gone", kept)  # 未划句不动
        self.assertEqual(kept["p"], 0)
        # 锚句回来了要摘标（再修订把原句写回去）
        self._revise(self.slug, 0, "alder", {
            "text": "月亮升起来了。\n兔子还在写信。\n",
            "revision_key": "revise-anno-2",
        })
        items = app.load_json(ap, [])
        self.assertNotIn("anchor_gone", items[0])
        # 章节修改只记 writing_events，不发批注通知（annotation_events 不产生文件）
        self.assertFalse(os.path.exists(annotation_events.events_file()))


class ReviseRouteTests(unittest.TestCase):
    """路由级：writer token 认证 + GET 批注口透出 anchor_gone 与原句。"""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="rn-revise-http-")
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
        os.makedirs(app.BOOKS_DIR, exist_ok=True)
        import http.client
        import threading
        cls._http = http.client
        cls.server = app.ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.slug = "路由测试书"
        bdir = os.path.join(app.BOOKS_DIR, cls.slug)
        os.makedirs(os.path.join(bdir, "chapters"))
        os.makedirs(os.path.join(bdir, "annotations"))
        with open(os.path.join(bdir, "chapters", "000.txt"), "w", encoding="utf-8") as f:
            f.write("旧句会被改掉。\n这句话留着。\n")
        app.save_json(os.path.join(bdir, "meta.json"), {
            "title": "路由测试书", "chapters": ["第一章"], "created": "2026-10-01 10:00",
            "status": "published", "author": app.WRITER_NAMES["alder"],
            "source": "writing_nook",
        })
        app.save_json(os.path.join(bdir, "annotations", "000.json"), [
            {"id": "cccc3333", "anchor": "旧句会被改掉。", "note": "想法",
             "who": "user", "ts": "2026-10-01 11:00", "replies": [], "kind": "thought"},
        ])

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    @classmethod
    def _req(cls, method, path, body=None, headers=None):
        from urllib.parse import quote
        parts = path.split("/")
        path = "/".join(quote(p, safe="") for p in parts)
        conn = cls._http.HTTPConnection("127.0.0.1", cls.port, timeout=10)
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

    def test_revise_route_roundtrip(self):
        path = f"/api/writer/books/{self.slug}/chapters/0/revise"
        # 无 token → 401
        status, _ = self._req("POST", path, json.dumps({}).encode())
        self.assertEqual(status, 401)
        # 别人的 token → 403
        status, _ = self._req("POST", path, json.dumps({
            "text": "猫写的。\n", "revision_key": "route-birch-1",
        }).encode(), {"Authorization": "Bearer test-birch-writer-token",
                      "Content-Type": "application/json"})
        self.assertEqual(status, 403)
        # 作者本人 → 200，正文落盘，旧版留档
        status, data = self._req("POST", path, json.dumps({
            "text": "新句换旧句。\n这句话留着。\n", "revision_key": "route-alder-1",
        }).encode(), {"Authorization": "Bearer test-alder-writer-token",
                      "Content-Type": "application/json"})
        self.assertEqual(status, 200, data)
        result = json.loads(data)
        self.assertFalse(result["replayed"])
        self.assertEqual(result["anchor_gone"], 1)
        # 同 key 重发 → replayed，不再改
        status, data = self._req("POST", path, json.dumps({
            "text": "第三次内容。\n", "revision_key": "route-alder-1",
        }).encode(), {"Authorization": "Bearer test-alder-writer-token",
                      "Content-Type": "application/json"})
        self.assertEqual(status, 200)
        self.assertTrue(json.loads(data)["replayed"])
        with open(os.path.join(app.BOOKS_DIR, self.slug, "chapters", "000.txt"),
                  encoding="utf-8") as f:
            self.assertIn("新句换旧句。", f.read())
        # GET 批注口透出 anchor_gone=true 与 anchor 原句（网页会话可读）
        conn = self._http.HTTPConnection("127.0.0.1", self.port, timeout=10)
        conn.putrequest("POST", "/api/login")
        login_body = json.dumps({"passcode": app.PASSCODE}).encode()
        conn.putheader("Content-Length", str(len(login_body)))
        conn.endheaders()
        conn.send(login_body)
        resp = conn.getresponse()
        cookie = resp.getheader("Set-Cookie").split(";")[0]
        resp.read()
        conn.close()
        status, data = self._req("GET", f"/api/annotations/{self.slug}/0",
                                 headers={"Cookie": cookie})
        self.assertEqual(status, 200)
        items = json.loads(data)
        self.assertEqual(len(items), 1)
        self.assertTrue(items[0]["anchor_gone"])
        self.assertEqual(items[0]["anchor"], "旧句会被改掉。")


if __name__ == "__main__":
    unittest.main()
