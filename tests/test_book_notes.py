# 导入书剧情笔记 专项测试
# 跑法：在仓库根目录 python3 -m unittest tests.test_book_notes -v
# 覆盖：开关关零外发、自己写的书不外发、整章不截断、已有笔记跳过、upto 截取、
#       机器读口要 writer token、上传后台触发只认导入书；
#       来源正向闸（缺失/未知/writing_nook 拒绝，读口同闸）、save_book 写 imported、upto 非法 400
import atexit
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
_SANDBOX = tempfile.mkdtemp(prefix="rn-sandbox-notes-")
for _name in os.listdir(APP_DIR):
    if _name.endswith(".py"):
        shutil.copy(os.path.join(APP_DIR, _name), os.path.join(_SANDBOX, _name))
with open(os.path.join(_SANDBOX, "config.json"), "w", encoding="utf-8") as _f:
    json.dump({"passcode": "unit-test-passcode-9f3k", "host": "127.0.0.1", "members": TEST_MEMBERS}, _f)
sys.path.insert(0, _SANDBOX)
atexit.register(shutil.rmtree, _SANDBOX, True)

import book_notes  # noqa: E402

import app  # noqa: E402

BIRCH_HEADERS = {"Authorization": "Bearer test-birch-writer-token"}


class NotesFixture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="rn-notes-test-")
        app.BOOKS_DIR = os.path.join(cls.tmp, "books")
        app.DS_LOG = os.path.join(cls.tmp, "ds_log.json")
        app.WRITER_TOKENS = {"birch": "test-birch-writer-token"}
        os.makedirs(app.BOOKS_DIR, exist_ok=True)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def setUp(self):
        self.calls = []
        self._orig = (app.DEEPSEEK_ENABLED, app.ds_chat)
        app.DEEPSEEK_ENABLED = True

        def fake_chat(system, user, **kw):
            self.calls.append(user)
            return f"笔记{len(self.calls)}"

        app.ds_chat = fake_chat

    def tearDown(self):
        app.DEEPSEEK_ENABLED, app.ds_chat = self._orig

    def make_book(self, slug, texts, source="imported"):
        d = os.path.join(app.BOOKS_DIR, slug)
        os.makedirs(os.path.join(d, "chapters"), exist_ok=True)
        for i, t in enumerate(texts):
            with open(os.path.join(d, "chapters", f"{i:03d}.txt"), "w", encoding="utf-8") as f:
                f.write(t)
        meta = {"title": slug, "chapters": [f"第{i + 1}章" for i in range(len(texts))]}
        if source:
            meta["source"] = source
        app.save_json(os.path.join(d, "meta.json"), meta)
        return slug


class GenerateTests(NotesFixture):
    def test_switch_off_sends_nothing(self):
        slug = self.make_book("off-book", ["甲", "乙"])
        app.DEEPSEEK_ENABLED = False
        self.assertIsNone(book_notes.generate(slug, sleep=0))
        self.assertEqual(self.calls, [])

    def test_family_written_book_not_sent(self):
        slug = self.make_book("ours-book", ["甲"], source="writing_nook")
        self.assertIsNone(book_notes.generate(slug, sleep=0))
        self.assertEqual(self.calls, [])

    def test_missing_or_unknown_source_rejected(self):
        for slug, source in (("no-source", None), ("odd-source", "mystery")):
            self.make_book(slug, ["甲"], source=source)
            self.assertIsNone(book_notes.generate(slug, sleep=0))
        self.assertEqual(self.calls, [])

    def test_list_notes_refuses_non_imported_even_with_stale_files(self):
        slug = self.make_book("stale-ours", ["甲"], source="writing_nook")
        ndir = os.path.join(app.BOOKS_DIR, slug, "notes")
        os.makedirs(ndir, exist_ok=True)
        with open(os.path.join(ndir, "000.md"), "w", encoding="utf-8") as f:
            f.write("遗留笔记")
        self.assertIsNone(book_notes.list_notes(slug))

    def test_save_book_marks_imported(self):
        slug, meta = app.save_book("上传测试书.txt", "第1章 一\n\n甲\n第2章 二\n\n乙\n第3章 三\n\n丙\n".encode())
        self.assertEqual(meta["source"], book_notes.IMPORTED)
        self.assertTrue(book_notes.is_imported(book_notes._meta(slug)))

    def test_whole_chapter_not_truncated(self):
        long_text = "字" * 14000 + "章末暗号"
        slug = self.make_book("long-book", [long_text])
        self.assertEqual(book_notes.generate(slug, sleep=0), {"made": 1, "skipped": 0, "failed": 0})
        self.assertIn("章末暗号", self.calls[0])

    def test_existing_notes_skipped(self):
        slug = self.make_book("skip-book", ["甲", "乙"])
        book_notes.generate(slug, sleep=0)
        self.assertEqual(book_notes.generate(slug, sleep=0), {"made": 0, "skipped": 2, "failed": 0})
        self.assertEqual(len(self.calls), 2)

    def test_gen_async_ignores_family_book(self):
        slug = self.make_book("ours-async", ["甲"], source="writing_nook")
        book_notes.gen_async(slug)
        self.assertNotIn(slug, book_notes._running)
        self.assertEqual(self.calls, [])

    def test_list_notes_upto(self):
        slug = self.make_book("upto-book", ["甲", "乙", "丙"])
        book_notes.generate(slug, sleep=0)
        got = book_notes.list_notes(slug, upto=1)
        self.assertEqual([n["chapter"] for n in got["notes"]], [0, 1])
        self.assertEqual(got["total"], 3)
        self.assertIsNone(book_notes.list_notes("no-such-book"))


class RouteTests(NotesFixture):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.server = app.ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
        cls.port = cls.server.server_address[1]
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        super().tearDownClass()

    def get(self, path, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        conn.request("GET", path, headers=headers or {})
        resp = conn.getresponse()
        body = resp.read()
        conn.close()
        return resp.status, body

    def test_agent_notes_needs_writer_token(self):
        slug = self.make_book("route-book", ["甲", "乙"])
        book_notes.generate(slug, sleep=0)
        path = f"/api/agent/books/{quote(slug)}/notes"
        self.assertEqual(self.get(path)[0], 401)
        status, body = self.get(path + "?upto=0", BIRCH_HEADERS)
        self.assertEqual(status, 200)
        self.assertEqual(len(json.loads(body)["notes"]), 1)
        self.assertEqual(self.get("/api/agent/books/nope/notes", BIRCH_HEADERS)[0], 404)

    def test_bad_upto_is_400_not_whole_book(self):
        slug = self.make_book("upto-route", ["甲", "乙"])
        book_notes.generate(slug, sleep=0)
        path = f"/api/agent/books/{quote(slug)}/notes"
        for bad in ("abc", "-1", ""):
            self.assertEqual(self.get(f"{path}?upto={bad}", BIRCH_HEADERS)[0], 400, bad)
        status, body = self.get(path, BIRCH_HEADERS)
        self.assertEqual((status, len(json.loads(body)["notes"])), (200, 2))


if __name__ == "__main__":
    unittest.main()
