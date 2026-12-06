# 专项（HTTP 层）：插章的读写门、章号换算、换位窗口、超时、路由、恢复失败 503
# 跑法：在仓库根目录 python3 -m pytest -q tests/test_chapter_insert_gate.py
# 覆盖（复核返修的反例）：
#   旧请求已在处理中（持共享门）→ 插章等它跑完再平移：进度 / 批注新增 / 回复 / revise / media 都落到平移后的正确章；
#   旧请求排在插章后面（进门早于插章提交）→ 放行时章号按插章换算：同上五类 + 章节读取；ch<k 不动、ch>=k +1；
#   两次 rename 之间的 /api/books 与 /api/chapter：阻塞到事务结束，提交看到完整新书目、回滚看到原书目，绝不漏书半本；
#   独占门等超时 503、放弃后排队请求照常放行；/v2/ 静态素材（含 Range）事务期间不被阻塞；暂存/留档目录不可见；
#   路由 401/403/400/404/409；恢复失败的书单独挂 503；启动先恢复再接流量、Handler 挂了门。
# 夹具复用 test_chapter_insert.InsertBase（同一个沙盒与临时数据目录）。
import base64
import contextlib
import http.client
import json
import os
import threading
import time
import unittest
from unittest.mock import patch
from urllib.parse import quote

import test_chapter_insert as base

app, gate, journal, chapter_insert = base.app, base.insert_gate, base.journal, base.chapter_insert
SLUG, OTHER, IMPORTED, KEY = base.SLUG, base.OTHER, base.IMPORTED, base.KEY
TITLES, NEW_TITLE, NEW_TEXT, TOKENS = base.TITLES, base.NEW_TITLE, base.NEW_TEXT, base.TOKENS
Q = quote(SLUG)
ALDER = TOKENS["alder"]
# 一批「照插章前编号」发的写请求（插入位 k=2）：原第 3 章=idx2、原第 4 章=idx3
OLD_NUMBERED_WRITES = [
    ("POST", "/api/progress", {"slug": SLUG, "ch": 2, "page": 5, "mode": 1}, None, True),
    ("POST", f"/api/annotations/{Q}/2", {"anchor": "狼", "note": "写给原第三章"}, None, True),
    ("POST", f"/api/annotations/{Q}/1", {"anchor": "毯子", "note": "写给第二章"}, None, True),
    ("POST", f"/api/agent/annotations/{Q}/3/a3a3a3a3/reply", {"text": "回原第四章"}, ALDER, False),
    ("POST", f"/api/writer/books/{Q}/chapters/3/revise", {"text": "原第四章改过。", "revision_key": "revise-old-0001"},
     ALDER, False),
    ("POST", f"/api/writer/books/{Q}/chapters/2/media",
     {"banner": base64.b64encode(base.PNG).decode(), "media_key": "media-old-0001"}, ALDER, False),
]


def wait_until(predicate, timeout=5):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return False


class GateTestBase(base.InsertBase):
    @classmethod
    def setUpClass(cls):
        cls.server = app.NookServer(("127.0.0.1", 0), app.Handler)
        cls.port = cls.server.server_address[1]
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        super().setUp()
        status, _body, headers = self.request("POST", "/api/login", {"passcode": app.PASSCODE})
        self.assertEqual(status, 200)
        self.cookie = headers["Set-Cookie"].split(";")[0]
        # 数一数有多少请求走到了共享门前（此时进门代际已记下）：用来确认它们真的「进门早于插章提交」
        self.at_gate, real, guard = [0], gate.GATE.acquire_shared, threading.Lock()

        def counting(timeout):
            with guard:
                self.at_gate[0] += 1
            return real(timeout)

        patcher = patch.object(gate.GATE, "acquire_shared", counting)
        patcher.start()
        self.addCleanup(patcher.stop)

    def request(self, method, path, body=None, token=None, cookie=False, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        sent = {"Content-Type": "application/json", **(headers or {})}
        if token:
            sent["Authorization"] = f"Bearer {token}"
        if cookie:
            sent["Cookie"] = self.cookie
        raw = json.dumps(body, ensure_ascii=False).encode() if body is not None else None
        conn.request(method, path, body=raw, headers=sent)
        resp = conn.getresponse()
        data = resp.read()
        conn.close()
        try:
            data = json.loads(data)
        except ValueError:
            pass
        return resp.status, data, dict(resp.getheaders())

    def background(self, method, path, body=None, token=None, cookie=False):
        box = {}

        def run():
            try:
                box["resp"] = self.request(method, path, body, token=token, cookie=cookie)
            except Exception as exc:
                box["error"] = exc

        thread = threading.Thread(target=run)
        thread.start()
        return thread, box

    def fire(self, requests):
        """后台发一批走门的请求，等它们全都走到共享门前（进门代际已记）再返回。"""
        before = self.at_gate[0]
        jobs = [self.background(*req) for req in requests]
        self.assertTrue(wait_until(lambda: self.at_gate[0] >= before + len(requests)))
        return jobs

    def collect(self, jobs):
        out = []
        for thread, box in jobs:
            thread.join(10)
            self.assertNotIn("error", box)
            out.append(box["resp"])
        return out

    def insert_url(self, slug=SLUG):
        return f"/api/writer/books/{quote(slug, safe='')}/chapters/insert"

    @contextlib.contextmanager
    def paused_insert(self, k=2):
        """后台跑插章，停在校验阶段（已换位、持独占门）；退出 with 时放行并等它结束。"""
        paused, go, box = threading.Event(), threading.Event(), {}
        real = chapter_insert._verify

        def verify(p, tdir):
            paused.set()
            go.wait(10)
            return real(p, tdir)

        def run():
            try:
                box["result"] = self.insert(k)
            except Exception as exc:
                box["error"] = exc

        with patch.object(chapter_insert, "_verify", verify):
            worker = threading.Thread(target=run)
            worker.start()
            self.assertTrue(paused.wait(10))
            try:
                yield box
            finally:
                go.set()
                worker.join(10)
        self.assertNotIn("error", box)

    def assert_old_writes_landed_on_shifted_chapters(self):
        """OLD_NUMBERED_WRITES 在 k=2 插章前后的正确落点：跟着原章走，绝不落到新插的第 2 章。"""
        progress = app.load_json(app.PROGRESS_FILE, {})[SLUG]
        self.assertEqual((progress["ch"], progress["resume"], progress["furthest"]),
                         (3, {"ch": 3, "page": 5}, {"ch": 4, "page": 1}))
        notes = {name: [item.get("note") for item in app.load_json(self.book("annotations", name), [])]
                 for name in os.listdir(self.book("annotations"))}
        self.assertEqual(notes, {"000.json": ["第一章划线"], "001.json": ["写给第二章"],
                                 "003.json": ["", "写给原第三章"], "004.json": ["第四章"]})
        a3 = app.load_json(self.book("annotations", "004.json"), [])[0]
        self.assertEqual([(r["actor"], r["text"]) for r in a3["replies"]], [("alder", "回原第四章")])
        self.assertEqual(base._read(self.book("chapters", "004.txt")).decode(), "原第四章改过。")
        self.assertEqual(base._read(self.book("chapters", "004.v3.txt")), self.original[f"books/{SLUG}/chapters/003.txt"])
        self.assertEqual(base._read(self.book("chapters", "003.txt")), self.original[f"books/{SLUG}/chapters/002.txt"])
        self.assertEqual(base._read(self.book("chapters", "002.txt")).decode(), NEW_TEXT)
        revisions = app.load_json(self.book("revisions.json"), [])
        self.assertEqual((revisions[-1]["chapter"], revisions[-1]["backup"]), (4, "004.v3.txt"))
        self.assertEqual(sorted(n for n in os.listdir(self.media("chapters")) if n.endswith(".json")),
                         ["0.json", "3.json", "4.json"])
        # 三态：只传横幅不动语音，原第三章的语音随章留在 3.json
        self.assertEqual(app.load_json(self.media("chapters", "3.json"), {}),
                         {"banner": "banner.png", "audio": [{"src": "00.mp3", "dur": 5.0}]})
        self.assertEqual(app.load_json(self.book("media_revisions.json"), [])[-1]["chapter"], 3)
        events = [(e["kind"], e["chapter"]) for e in app.load_json(app.WRITING_EVENTS_FILE, [])
                  if e.get("book") == SLUG and e["kind"] in ("chapter_revised", "chapter_media_updated")]
        # 原有事件平移（revised 2/4→2/5，media 1/3/4→1/4/5）+ 本批 revise 落原第四章=第5章、media 落原第三章=第4章
        self.assertEqual(sorted(events), [("chapter_media_updated", 1), ("chapter_media_updated", 4),
                                          ("chapter_media_updated", 4), ("chapter_media_updated", 5),
                                          ("chapter_revised", 2), ("chapter_revised", 5), ("chapter_revised", 5)])


class StaleChapterNumberTests(GateTestBase):
    def test_queued_requests_are_translated_to_the_new_numbering(self):
        with self.paused_insert(2):
            jobs = self.fire(OLD_NUMBERED_WRITES + [("GET", f"/api/chapter/{Q}/3", None, None, True)])
            time.sleep(0.2)
            self.assertTrue(all(thread.is_alive() for thread, _box in jobs))  # 都排在插章后面
        responses = self.collect(jobs)
        self.assertEqual([status for status, _b, _h in responses], [200] * 7)
        revise, media, chapter = responses[4][1], responses[5][1], responses[6][1]
        self.assertEqual((revise["chapter"], media["chapter"]), (4, 3))
        self.assertEqual((chapter["index"], chapter["title"], chapter["total"]), (4, TITLES[3], 5))
        self.assert_old_writes_landed_on_shifted_chapters()

    def test_queued_progress_below_insert_point_is_not_moved(self):
        with self.paused_insert(2):
            jobs = self.fire([("POST", "/api/progress", {"slug": SLUG, "ch": 1, "page": 9, "mode": 1}, None, True),
                              ("POST", "/api/progress", {"slug": OTHER, "ch": 1, "page": 2, "mode": 1}, None, True)])
        self.assertEqual([r[0] for r in self.collect(jobs)], [200, 200])
        progress = app.load_json(app.PROGRESS_FILE, {})
        self.assertEqual((progress[SLUG]["resume"], progress[SLUG]["furthest"]), ({"ch": 1, "page": 9}, {"ch": 4, "page": 1}))
        self.assertEqual(progress[OTHER]["resume"], {"ch": 1, "page": 2})  # 别的书不换算

    def test_in_flight_requests_finish_first_then_get_shifted(self):
        entered, go, guard = [0], threading.Event(), threading.Lock()

        def blocking(real):
            def wrapper(*args, **kwargs):
                with guard:
                    entered[0] += 1
                go.wait(10)
                return real(*args, **kwargs)
            return wrapper

        targets = [(base.progress_state, "record_progress"), (base.annotations, "add_annotation"),
                   (base.annotations, "reply_annotation"), (base.chapter_revision, "revise_chapter"),
                   (app.chapter_media, "set_chapter_media")]
        with contextlib.ExitStack() as stack:
            for module, name in targets:
                stack.enter_context(patch.object(module, name, blocking(getattr(module, name))))
            jobs = [self.background(*req) for req in OLD_NUMBERED_WRITES]
            self.assertTrue(wait_until(lambda: entered[0] == len(jobs)))  # 六个旧请求都已在处理中
            box = {}
            worker = threading.Thread(target=lambda: box.update(result=self.insert(2)))
            worker.start()
            time.sleep(0.3)
            self.assertTrue(worker.is_alive())  # 插章在等它们跑完
            self.assertEqual(len(app.load_json(self.book("meta.json"), {})["chapters"]), 4)
            go.set()
            responses = self.collect(jobs)
            worker.join(10)
        self.assertEqual([r[0] for r in responses], [200] * 6)
        self.assertEqual(box["result"]["chapters"], 5)
        self.assert_old_writes_landed_on_shifted_chapters()


class RenameWindowTests(GateTestBase):
    def _pause_between_renames(self, fail_second):
        between, go, calls, real = threading.Event(), threading.Event(), [0], journal._move

        def move(src, dst):
            calls[0] += 1
            if calls[0] == 2 and fail_second:
                raise RuntimeError("second rename fails")
            real(src, dst)
            if calls[0] == 1:
                between.set()
                go.wait(10)

        return between, go, patch.object(journal, "_move", move)

    def _run_window(self, fail_second):
        between, go, patcher = self._pause_between_renames(fail_second)
        box = {}

        def run():
            try:
                box["result"] = self.insert(2)
            except Exception as exc:
                box["error"] = exc

        with patcher:
            worker = threading.Thread(target=run)
            worker.start()
            self.assertTrue(between.wait(10))
            self.assertFalse(os.path.exists(self.book("meta.json")))  # 真在窗口里：正式书目录此刻不在
            jobs = self.fire([("GET", "/api/books", None, None, True), ("GET", f"/api/chapter/{Q}/3", None, None, True),
                              ("GET", "/api/agent/books", None, TOKENS["birch"], False)])
            time.sleep(0.2)
            self.assertTrue(all(thread.is_alive() for thread, _box in jobs))
            status, _b, _h = self.request("GET", f"/v2/covers/{quote(OTHER)}/chapters/1.json", cookie=True)
            self.assertEqual(status, 200)  # 静态素材不拿门，窗口里照样出
            go.set()
            worker.join(10)
        return box, self.collect(jobs)

    def _shelf(self, body):
        return {book["slug"]: book["chapters"] for book in body}

    def test_commit_window_never_shows_a_missing_or_half_book(self):
        box, (books, chapter, agent_books) = self._run_window(fail_second=False)
        self.assertEqual(box["result"]["chapters"], 5)
        full = TITLES[:2] + [NEW_TITLE] + TITLES[2:]
        for status, body, _h in (books, agent_books):
            self.assertEqual(status, 200)
            self.assertEqual(self._shelf(body), {SLUG: full, OTHER: ["邻一", "邻二"], IMPORTED: ["一"]})
        self.assertEqual((chapter[0], chapter[1]["index"], chapter[1]["title"]), (200, 4, TITLES[3]))

    def test_rollback_window_shows_the_original_book(self):
        box, (books, chapter, agent_books) = self._run_window(fail_second=True)
        self.assertIsInstance(box["error"], chapter_insert.InsertFailed)
        for status, body, _h in (books, agent_books):
            self.assertEqual(status, 200)
            self.assertEqual(self._shelf(body), {SLUG: TITLES, OTHER: ["邻一", "邻二"], IMPORTED: ["一"]})
        self.assertEqual((chapter[0], chapter[1]["index"], chapter[1]["title"]), (200, 3, TITLES[3]))
        self.assert_rolled_back()


class GateBehaviourTests(GateTestBase):
    def test_exclusive_wait_times_out_with_503_and_releases_the_queue(self):
        with patch.object(gate, "EXCLUSIVE_TIMEOUT", 1.0):
            self.assertTrue(gate.GATE.acquire_shared(1))  # 一个迟迟不结束的请求
            try:
                insert_job = self.background("POST", self.insert_url(), self.payload(1), token=ALDER)
                self.assertTrue(wait_until(lambda: gate.GATE._writers_waiting == 1))
                books_job = self.fire([("GET", "/api/books", None, None, True)])[0]
                time.sleep(0.3)
                self.assertTrue(books_job[0].is_alive())  # 写者优先：新请求排在等门的插章后面
                (status, body, _h), = self.collect([insert_job])
                self.assertEqual(status, 503)
                self.assertEqual(self.collect([books_job])[0][0], 200)  # 插章放弃后排队的请求照常放行
            finally:
                gate.GATE.release_shared()
        self.assertEqual(self.snapshot(), self.original)
        self.assertEqual(self.request("POST", self.insert_url(), self.payload(1), token=ALDER)[0], 200)

    def test_gate_swapped_mid_request_is_released_on_the_gate_it_was_taken_from(self):
        """偶发超时的根因回归：请求处理中途模块全局 GATE 被换成新门（测试每例换门时，上一例最后一个请求
        的线程可能还没收尾），放门必须放回拿门的那一把。修前这里新门读者计数变 -1、旧门永远 +1，
        之后的插章等独占门要等满 EXCLUSIVE_TIMEOUT，客户端 10 秒超时。"""
        old, new = gate.GATE, gate.RWGate()
        real_list_books = app.list_books

        def swap_then_list():
            gate.GATE = new  # 模拟「请求已拿门、尚未放门」时门被换掉
            return real_list_books()

        with patch.object(app, "list_books", swap_then_list), patch.object(gate, "GATE", old):
            status, _b, _h = self.request("GET", "/api/books", cookie=True)
            self.assertEqual(status, 200)
            self.assertTrue(wait_until(lambda: old._readers == 0, timeout=2), f"旧门没放：readers={old._readers}")
            self.assertEqual((new._readers, new._writer, new._writers_waiting), (0, False, 0))
            self.assertTrue(new.acquire_exclusive(0.5), "新门必须立刻可独占（不能被别人的「放」记成 -1）")
            new.release_exclusive()

    def test_static_files_are_not_gated_and_tx_dirs_stay_invisible(self):
        with self.paused_insert(2):
            started = time.time()
            status, _b, _h = self.request("GET", f"/v2/covers/{Q}/chapters/0.json", cookie=True)
            ranged = self.request("GET", f"/v2/covers/{Q}/chapters/0/00.mp3", cookie=True, headers={"Range": "bytes=0-3"})
            self.assertEqual((status, ranged[0], ranged[1]), (200, 206, b"ID3 "))
            self.assertLess(time.time() - started, 2)
            self._check_tx_invisible()
        self._check_tx_invisible()
        status, books, _h = self.request("GET", "/api/books", cookie=True)
        self.assertEqual((status, sorted(b["slug"] for b in books)), (200, sorted([SLUG, OTHER, IMPORTED])))

    def _check_tx_invisible(self):
        self.assertEqual(sorted(book["slug"] for book in app.list_books()), sorted([SLUG, OTHER, IMPORTED]))
        tx = f"insert_tx/{SLUG}/{KEY}"
        self.assertTrue(os.path.isdir(os.path.join(self.tmp, tx, "before_media")))  # 留档确实在那儿
        for rel in (f"{tx}/before_media/chapters/0.json", f"../{tx}/before_media/chapters/0.json",
                    f"../{tx}/journal.json", f"../{tx}/before_media/chapters/0/00.mp3"):
            self.assertIsNone(base.web_static.resolve(f"/v2/covers/{rel}"), rel)
            for url in (quote(f"/v2/covers/{rel}"), quote(f"/v2/covers/{rel}").replace("..", "%2e%2e")):
                self.assertEqual(self.request("GET", url, cookie=True)[0], 404, url)

    def test_route_status_codes(self):
        cases = [
            (None, SLUG, self.payload(1), 401),
            (TOKENS["birch"], SLUG, self.payload(1), 403),  # 非作者
            (ALDER, IMPORTED, self.payload(0), 403),      # 导入书
            (ALDER, SLUG, self.payload(4), 400),          # 等于 n：请走 publish
            (ALDER, SLUG, self.payload(1, key="短"), 400),
            (ALDER, "没有这本书", self.payload(0), 404),
        ]
        for token, slug, body, expected in cases:
            with self.subTest(expected=expected, slug=slug):
                self.assertEqual(self.request("POST", self.insert_url(slug), body, token=token)[0], expected)
        self.assertEqual(self.snapshot(), self.original)
        status, body, _ = self.request("POST", self.insert_url(), self.payload(2), token=ALDER)
        self.assertEqual((status, body), (200, {"ok": True, "replayed": False, "book": SLUG, "chapter": 2,
                                                "title": NEW_TITLE, "chapters": 5}))
        status, body, _ = self.request("POST", self.insert_url(), self.payload(2), token=ALDER)
        self.assertEqual((status, body["replayed"], body["chapter"]), (200, True, 2))
        status, _body, _ = self.request("POST", self.insert_url(), self.payload(2, text="别的正文"), token=ALDER)
        self.assertEqual(status, 409)
        self.assert_eight(2, None)

    def test_failed_recovery_keeps_only_that_book_503_until_fixed(self):
        with self.fault("move2", base.Crash), self.assertRaises(base.Crash):
            self.insert(1)
        os.makedirs(self.tx(KEY, "book"))  # 人为造一个认不出的现场：正式与暂存同时在
        self.assertEqual(self.restart(), {f"{SLUG}/{KEY}": "failed: RuntimeError"})
        self.assertTrue(journal.is_stuck(SLUG))
        status, _b, headers = self.request("GET", f"/api/chapter/{Q}/0", cookie=True)
        self.assertEqual((status, headers.get("Retry-After")), (503, "2"))
        self.assertEqual(self.request("POST", self.insert_url(), self.payload(1, key="insert-again"), token=ALDER)[0], 503)
        self.assertEqual(self.request("GET", f"/api/chapter/{quote(OTHER)}/0", cookie=True)[0], 200)
        with self.assertRaises(chapter_insert.InsertBusy):
            self.insert(1, key="insert-again")
        os.rmdir(self.tx(KEY, "book"))
        self.assertEqual(self.restart(), {f"{SLUG}/{KEY}": "rolled_back"})
        self.assert_rolled_back()
        self.assertEqual(self.request("GET", f"/api/chapter/{Q}/0", cookie=True)[0], 200)

    def test_stuck_book_rejects_progress_whose_slug_is_in_the_body(self):
        """二轮复核：书挂在 stuck 时 POST /api/progress（slug 在请求体）也必须 503，进度一个字节不动。"""
        self.assertEqual(self.request("POST", "/api/progress", {"slug": SLUG, "ch": 2, "page": 0, "mode": 1}, cookie=True)[0], 200)
        with open(app.PROGRESS_FILE, "rb") as f:
            before = f.read()
        journal.mark_stuck(SLUG)
        self.addCleanup(journal.clear_stuck, SLUG)
        status, _b, headers = self.request("POST", "/api/progress", {"slug": SLUG, "ch": 1, "page": 0, "mode": 1}, cookie=True)
        self.assertEqual((status, headers.get("Retry-After")), (503, "2"))
        with open(app.PROGRESS_FILE, "rb") as f:
            self.assertEqual(f.read(), before)
        self.assertEqual(self.request("POST", "/api/progress", {"slug": OTHER, "ch": 0, "page": 0, "mode": 1}, cookie=True)[0], 200)
        journal.clear_stuck(SLUG)
        self.assertEqual(self.request("POST", "/api/progress", {"slug": SLUG, "ch": 1, "page": 0, "mode": 1}, cookie=True)[0], 200)

    def test_startup_recovers_before_serving_and_handler_is_gated(self):
        with open(app.__file__, encoding="utf-8") as f:
            main = f.read().split('if __name__ == "__main__":', 1)[1]
        self.assertLess(main.index("insert_gate.recover_all()"), main.index("NookServer(("))
        self.assertIs(app.Handler.__mro__[1], gate.GateMixin)


if __name__ == "__main__":
    unittest.main()
