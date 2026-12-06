# 共读通知后端 回归测试（验收 1-8 + 复核补充 1-7）
# 跑法：在仓库根目录 python3 -m unittest discover tests -v
#       或直接 python3 tests/test_annotation_notify.py
# 覆盖：notify 校验/展开、kind 判定、prefs 默认对象、事件产出与游标、
#       待看过滤与回复目标门、公网匿名分闸不回退
import atexit
import json
import os
import shutil
import sys
import tempfile
import threading
import unittest
from urllib.parse import quote
from member_fixture import TEST_MEMBERS

# 自包含配置（2026-09-27 复核补正）：app.py 在 import 时读同目录 config.json，
# 现役是去口令态（public_access=true），直接 import 会没有口令可登录。
# 这里把 app 全部 .py 复制到临时沙盒、写入合成口令配置后从沙盒导入，
# 不依赖、不触碰 app/config.json 现役文件。
APP_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "app")
_SANDBOX = tempfile.mkdtemp(prefix="rn-sandbox-")
for _name in os.listdir(APP_DIR):
    if _name.endswith(".py"):
        shutil.copy(os.path.join(APP_DIR, _name), os.path.join(_SANDBOX, _name))
with open(os.path.join(_SANDBOX, "config.json"), "w", encoding="utf-8") as _f:
    json.dump({"passcode": "unit-test-passcode-9f3k", "host": "127.0.0.1", "members": TEST_MEMBERS}, _f)
sys.path.insert(0, _SANDBOX)
atexit.register(shutil.rmtree, _SANDBOX, True)

import annotation_events  # noqa: E402
import annotation_targets  # noqa: E402
import annotations  # noqa: E402

import app  # noqa: E402

NOTIFIER_HEADERS = {"Authorization": "Bearer test-reading-notifier-token"}
ALDER_HEADERS = {"Authorization": "Bearer test-alder-writer-token"}
BIRCH_HEADERS = {"Authorization": "Bearer test-birch-writer-token"}
CEDAR_HEADERS = {"Authorization": "Bearer test-cedar-writer-token"}


class NotifyFixture(unittest.TestCase):
    """起真实 HTTP 服务（临时数据目录，绝不碰 demo 真数据）。"""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="rn-notify-test-")
        app.BOOKS_DIR = os.path.join(cls.tmp, "books")
        app.PROGRESS_FILE = os.path.join(cls.tmp, "progress.json")
        app.LIBRARY_FILE = os.path.join(cls.tmp, "library.json")
        app.DS_LOG = os.path.join(cls.tmp, "ds_log.json")
        app.TOPICS_DIR = os.path.join(cls.tmp, "topics")
        app.DRAFTS_DIR = os.path.join(cls.tmp, "drafts")
        app.WRITING_EVENTS_FILE = os.path.join(cls.tmp, "writing_events.json")
        annotation_events.EVENTS_FILE = os.path.join(cls.tmp, "annotation_events.json")
        annotation_targets.PREFS_FILE = os.path.join(cls.tmp, "annotation_prefs.json")
        app.WRITER_TOKENS = {
            "alder": "test-alder-writer-token",
            "birch": "test-birch-writer-token",
            "cedar": "test-cedar-writer-token",
        }
        app.NOTIFIER_TOKEN = "test-reading-notifier-token"
        os.makedirs(app.BOOKS_DIR, exist_ok=True)
        os.makedirs(app.TOPICS_DIR, exist_ok=True)
        os.makedirs(app.DRAFTS_DIR, exist_ok=True)
        cls.server = app.ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        import http.client
        conn = http.client.HTTPConnection("127.0.0.1", cls.port, timeout=10)
        conn.request("POST", "/api/login", json.dumps({"passcode": app.PASSCODE}),
                     {"Content-Type": "application/json"})
        resp = conn.getresponse()
        assert resp.status == 200, f"login failed: {resp.status}"
        cls.cookie = resp.getheader("Set-Cookie").split(";")[0]
        resp.read()
        conn.close()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        shutil.rmtree(cls.tmp, ignore_errors=True)
        annotation_events.EVENTS_FILE = None
        annotation_targets.PREFS_FILE = None

    def setUp(self):
        # 每个用例一张干净的事件/prefs 表（批注按书分隔，各用例自带新书）
        for path in (annotation_events.events_file(), annotation_targets.prefs_file()):
            if os.path.exists(path):
                os.remove(path)

    def req(self, method, path, body=None, headers=None, auth=True):
        import http.client
        h = dict(headers or {})
        if auth:
            h["Cookie"] = self.cookie
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        conn.request(method, path, body=body, headers=h)
        resp = conn.getresponse()
        data = resp.read()
        conn.close()
        return resp.status, data

    # ---- 小工具 ----

    @classmethod
    def make_book(cls, slug, chapters=("第一章", "第二章"), source=None, author=None):
        """直接落一本书（不走上传接口，避免章节切分干扰）。"""
        d = os.path.join(app.BOOKS_DIR, slug)
        os.makedirs(os.path.join(d, "chapters"), exist_ok=True)
        os.makedirs(os.path.join(d, "annotations"), exist_ok=True)
        meta = {"title": f"《{slug}》", "chapters": list(chapters),
                "created": "2026-09-27 10:00"}
        if source:
            meta["source"] = source
        if author:
            meta["author"] = author
        app.save_json(os.path.join(d, "meta.json"), meta)
        for i in range(len(chapters)):
            with open(os.path.join(d, "chapters", f"{i:03d}.txt"), "w",
                      encoding="utf-8") as f:
                f.write("正文。" * 100)
        return slug

    def post_annotation(self, slug, payload, ch=0, auth=True):
        return self.req("POST", f"/api/annotations/{quote(slug)}/{ch}",
                        json.dumps(payload).encode(),
                        {"Content-Type": "application/json"}, auth=auth)

    def read_stored(self, slug, ch=0):
        return app.load_json(annotations.anno_path(slug, ch), [])

    def read_events(self):
        return app.load_json(annotation_events.events_file(), [])

    def pending_ids(self, actor_headers):
        status, data = self.req("GET", "/api/agent/annotations/pending",
                                headers=actor_headers, auth=False)
        self.assertEqual(status, 200)
        return json.loads(data)

    def reply(self, slug, ch, annotation_id, actor_headers, text="我看见了。"):
        return self.req(
            "POST", f"/api/agent/annotations/{quote(slug)}/{ch}/{annotation_id}/reply",
            json.dumps({"text": text}).encode(),
            {**actor_headers, "Content-Type": "application/json"}, auth=False)


class LegacyCompatTests(NotifyFixture):
    """验收 1：无 notify 键 = 旧规则，行为零改变。"""

    def test_legacy_post_writes_no_notify_field_and_no_event(self):
        self.make_book("旧规则书")
        status, _ = self.post_annotation("旧规则书", {"anchor": "正文", "note": "旧页面想法"})
        self.assertEqual(status, 200)
        (item,) = self.read_stored("旧规则书")
        self.assertNotIn("notify", item, "旧页面请求不得写 notify 字段")
        self.assertEqual(self.read_events(), [], "旧页面请求不得产出事件")
        self.assertFalse(os.path.exists(annotation_targets.prefs_file()),
                         "旧页面请求不得更新 prefs")
        # 三人待看都有，notify 返回 null，kind 按 note 推导
        for headers in (ALDER_HEADERS, BIRCH_HEADERS, CEDAR_HEADERS):
            mine = [p for p in self.pending_ids(headers) if p["book"] == "旧规则书"]
            self.assertEqual(len(mine), 1)
            self.assertIsNone(mine[0]["notify"])
            self.assertEqual(mine[0]["kind"], "thought")

    def test_historical_item_without_kind_gets_derived_kind_in_pending(self):
        # 手写一条纯历史格式条目（无 notify/kind），模拟旧数据
        self.make_book("历史书")
        app.save_json(annotations.anno_path("历史书", 0), [{
            "id": "abc12345", "anchor": "正文", "note": "", "who": "user",
            "ts": "2026-08-01 10:00", "replies": [],
        }])
        mine = [p for p in self.pending_ids(ALDER_HEADERS) if p["book"] == "历史书"]
        self.assertEqual(len(mine), 1)
        self.assertIsNone(mine[0]["notify"])
        self.assertEqual(mine[0]["kind"], "highlight", "空 note 的历史条目 kind 按推导")


class NotifyFlowTests(NotifyFixture):
    """验收 2/3/5 + 补充 1/2/5：notify 各形态。"""

    def test_notify_empty_list_means_collect_only(self):
        self.make_book("只收藏书")
        status, _ = self.post_annotation("只收藏书", {"anchor": "正文", "note": "", "notify": []})
        self.assertEqual(status, 200)
        (item,) = self.read_stored("只收藏书")
        self.assertEqual(item["notify"], [])
        self.assertEqual(item["kind"], "highlight")
        self.assertEqual(self.read_events(), [], "notify=[] 不产出事件")
        for headers in (ALDER_HEADERS, BIRCH_HEADERS, CEDAR_HEADERS):
            self.assertNotIn("只收藏书", [p["book"] for p in self.pending_ids(headers)])
        # prefs 记为空
        status, data = self.req("GET", f"/api/annotations/{quote('只收藏书')}/prefs")
        self.assertEqual(json.loads(data), {"default_notify": [], "source": "last"})

    def test_notify_single_actor_gates_pending_and_reply(self):
        self.make_book("点名白桦书")
        status, _ = self.post_annotation("点名白桦书",
                                         {"anchor": "正文", "note": "猫看", "notify": ["birch"]})
        self.assertEqual(status, 200)
        (item,) = self.read_stored("点名白桦书")
        annotation_id = item["id"]
        # 恰好一条 created 事件，形状逐字段核
        (event,) = self.read_events()
        self.assertEqual(set(event), {
            "event_id", "kind", "book", "book_title", "chapter", "chapter_title",
            "annotation_id", "annotation_kind", "notify", "at",
        })
        self.assertEqual(event["kind"], "annotation_created")
        self.assertEqual(event["book"], "点名白桦书")
        self.assertEqual(event["book_title"], "《点名白桦书》")
        self.assertEqual(event["chapter"], 0)
        self.assertEqual(event["chapter_title"], "第一章")
        self.assertEqual(event["annotation_id"], annotation_id)
        self.assertEqual(event["annotation_kind"], "thought")
        self.assertEqual(event["notify"], ["birch"])
        self.assertRegex(event["event_id"], r"^[a-f0-9]{12}$")
        # 只有 birch 待看有
        self.assertIn(annotation_id, [p["annotation_id"] for p in self.pending_ids(BIRCH_HEADERS)])
        self.assertNotIn(annotation_id,
                         [p["annotation_id"] for p in self.pending_ids(ALDER_HEADERS)])
        self.assertNotIn(annotation_id,
                         [p["annotation_id"] for p in self.pending_ids(CEDAR_HEADERS)])
        # 补充 2：未被点名的 actor 回复 403，批注文件与事件文件都不变
        before_anno = json.dumps(self.read_stored("点名白桦书"), ensure_ascii=False)
        before_events = json.dumps(self.read_events(), ensure_ascii=False)
        status, _ = self.reply("点名白桦书", 0, annotation_id, ALDER_HEADERS)
        self.assertEqual(status, 403)
        self.assertEqual(json.dumps(self.read_stored("点名白桦书"), ensure_ascii=False),
                         before_anno)
        self.assertEqual(json.dumps(self.read_events(), ensure_ascii=False), before_events)
        # 点名的 birch：第一次回复真写入 → 一条 replied 事件
        status, data = self.reply("点名白桦书", 0, annotation_id, BIRCH_HEADERS)
        self.assertEqual(status, 200)
        self.assertFalse(json.loads(data)["replayed"])
        events = self.read_events()
        self.assertEqual(len(events), 2)
        replied = events[1]
        self.assertEqual(set(replied), {
            "event_id", "kind", "book", "book_title", "chapter", "chapter_title",
            "annotation_id", "actor", "at",
        })
        self.assertEqual(replied["kind"], "annotation_replied")
        self.assertEqual(replied["actor"], "birch")
        self.assertEqual(replied["annotation_id"], annotation_id)
        # 重放：replayed=True，不新增事件
        status, data = self.reply("点名白桦书", 0, annotation_id, BIRCH_HEADERS, "不会重复。")
        self.assertTrue(json.loads(data)["replayed"])
        self.assertEqual(len(self.read_events()), 2)
        # 回复后从本人待看消失
        self.assertNotIn(annotation_id,
                         [p["annotation_id"] for p in self.pending_ids(BIRCH_HEADERS)])

    def test_notify_family_expands_and_never_persisted(self):
        self.make_book("全家书")
        status, _ = self.post_annotation(
            "全家书", {"anchor": "正文", "note": "都来看", "notify": ["family", "birch"]})
        self.assertEqual(status, 200)
        (item,) = self.read_stored("全家书")
        self.assertEqual(item["notify"], ["alder", "birch", "cedar"],
                         "family 展开去重后按固定顺序落盘")
        (event,) = self.read_events()
        self.assertEqual(event["notify"], ["alder", "birch", "cedar"])
        raw = json.dumps(self.read_stored("全家书") + self.read_events(), ensure_ascii=False)
        self.assertNotIn("family", raw, "family 绝不落盘也不进事件")
        for headers in (ALDER_HEADERS, BIRCH_HEADERS, CEDAR_HEADERS):
            self.assertIn("全家书", [p["book"] for p in self.pending_ids(headers)])

    def test_invalid_notify_rejected_400_and_nothing_changes(self):
        self.make_book("非法通知书")
        for bad in (["dune"], ["alder", 42], "birch", True, None, {"birch": True}, [None]):
            status, data = self.post_annotation(
                "非法通知书", {"anchor": "正文", "note": "x", "notify": bad})
            self.assertEqual(status, 400, f"非法 notify 必须 400：{bad!r}")
            self.assertEqual(json.loads(data)["error"], "bad notify")
        self.assertEqual(self.read_stored("非法通知书"), [], "非法请求不得落盘")
        self.assertEqual(self.read_events(), [])
        self.assertFalse(os.path.exists(annotation_targets.prefs_file()),
                         "非法请求不得更新 prefs")

    def test_kind_judged_server_side(self):
        self.make_book("判别书")
        self.post_annotation("判别书", {"anchor": "正文", "note": "   "})
        self.post_annotation("判别书", {"anchor": "正文", "note": "想法", "kind": "highlight"})
        items = self.read_stored("判别书")
        self.assertEqual(items[0]["kind"], "highlight", "空白 note 判 highlight")
        self.assertEqual(items[1]["kind"], "thought", "kind 不接收前端值，服务端重判")

    def test_events_never_carry_anchor_note_or_reply_text(self):
        self.make_book("保密书")
        status, _ = self.post_annotation(
            "保密书", {"anchor": "特征串ANCHOR秘密", "note": "特征串NOTE秘密",
                       "notify": ["alder"]})
        self.assertEqual(status, 200)
        (item,) = self.read_stored("保密书")
        status, _ = self.reply("保密书", 0, item["id"], ALDER_HEADERS, "特征串REPLY秘密")
        self.assertEqual(status, 200)
        with open(annotation_events.events_file(), encoding="utf-8") as f:
            raw = f.read()
        for marker in ("特征串ANCHOR秘密", "特征串NOTE秘密", "特征串REPLY秘密"):
            self.assertNotIn(marker, raw, f"事件文件不得含正文：{marker}")
        self.assertEqual(len(self.read_events()), 2)


class PrefsTests(NotifyFixture):
    """验收 6 + 补充 5/6：默认对象。"""

    def test_prefs_sources_and_last_record(self):
        self.make_book("外部书")
        self.make_book("桤木的书", source="writing_nook", author="桤木")
        self.make_book("无名氏书", source="writing_nook", author="查无此人")
        # 外部书首次 → none
        status, data = self.req("GET", f"/api/annotations/{quote('外部书')}/prefs")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(data), {"default_notify": [], "source": "none"})
        # 我们写的书首次 → 作者 actor
        status, data = self.req("GET", f"/api/annotations/{quote('桤木的书')}/prefs")
        self.assertEqual(json.loads(data), {"default_notify": ["alder"], "source": "author"})
        # 展示名反查不到 → 安全回退 none（补充 6）
        status, data = self.req("GET", f"/api/annotations/{quote('无名氏书')}/prefs")
        self.assertEqual(json.loads(data), {"default_notify": [], "source": "none"})
        # 提交 notify 后再取 → last
        status, _ = self.post_annotation("外部书", {"anchor": "正文", "note": "n",
                                                    "notify": ["cedar", "alder"]})
        self.assertEqual(status, 200)
        status, data = self.req("GET", f"/api/annotations/{quote('外部书')}/prefs")
        self.assertEqual(json.loads(data),
                         {"default_notify": ["alder", "cedar"], "source": "last"})
        # 换一本书不串
        status, data = self.req("GET", f"/api/annotations/{quote('桤木的书')}/prefs")
        self.assertEqual(json.loads(data), {"default_notify": ["alder"], "source": "author"})
        # 书不存在 → 404 book_not_found
        status, data = self.req("GET", f"/api/annotations/{quote('不存在的书')}/prefs")
        self.assertEqual(status, 404)
        self.assertEqual(json.loads(data)["error"], "book_not_found")

    def test_prefs_dirty_record_falls_back_safely(self):
        self.make_book("脏记录书", source="writing_nook", author="白桦")
        app.save_json(annotation_targets.prefs_file(),
                      {"脏记录书": {"default_notify": ["family", "dune"]}})
        status, data = self.req("GET", f"/api/annotations/{quote('脏记录书')}/prefs")
        self.assertEqual(json.loads(data), {"default_notify": ["birch"], "source": "author"},
                         "脏 prefs 记录不得递给前端，按规则回退")


class AuthorMappingTests(NotifyFixture):
    """复核补正 5：默认作者只允许经 WRITER_NAMES 反向映射得到，
    未知/重复/缺失一律回退 none，不从书名/slug/自由文本猜。"""

    def test_author_actor_reverse_mapping_only(self):
        check = annotation_targets._author_actor
        self.assertEqual(check({"author": "白桦"}), "birch")
        self.assertEqual(check({"author": "桤木"}), "alder")
        self.assertEqual(check({"author": "雪松"}), "cedar")
        # 未知展示名 / 缺失 / 非字符串 → None
        self.assertIsNone(check({"author": "查无此人"}))
        self.assertIsNone(check({}))
        self.assertIsNone(check({"author": 42}))
        self.assertIsNone(check({"author": None}))
        # 不按 slug 猜：展示名缺席时 slug 再像作者也不认
        self.assertIsNone(check({"author": "桤木的书-abc123-alder"}))

    def test_author_actor_duplicate_display_names_returns_none(self):
        old = app.WRITER_NAMES
        app.WRITER_NAMES = {"birch": "同名", "alder": "同名", "cedar": "雪松"}
        self.addCleanup(setattr, app, "WRITER_NAMES", old)
        self.assertIsNone(annotation_targets._author_actor({"author": "同名"}),
                          "展示名重复时映射不可靠，必须回退")

    def test_prefs_duplicate_display_names_fall_back_none(self):
        self.make_book("同名作者书", source="writing_nook", author="白桦")
        old = app.WRITER_NAMES
        app.WRITER_NAMES = {"birch": "白桦", "alder": "白桦", "cedar": "雪松"}
        self.addCleanup(setattr, app, "WRITER_NAMES", old)
        status, data = self.req("GET", f"/api/annotations/{quote('同名作者书')}/prefs")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(data), {"default_notify": [], "source": "none"})


class NotifierEndpointTests(NotifyFixture):
    """验收 7 + 补充 3/4：事件读取口。"""

    def test_auth_and_empty_file_shape(self):
        status, _ = self.req("GET", "/api/notifier/annotation-events", auth=False)
        self.assertEqual(status, 401)
        status, data = self.req("GET", "/api/notifier/annotation-events",
                                headers=NOTIFIER_HEADERS, auth=False)
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(data),
                         {"events": [], "next_after": None, "has_more": False})
        # 未知游标 409（补充 3）
        status, data = self.req("GET", "/api/notifier/annotation-events?after=deadbeef0000",
                                headers=NOTIFIER_HEADERS, auth=False)
        self.assertEqual(status, 409)
        self.assertEqual(json.loads(data)["error"], "cursor_not_found")

    def test_cursor_paging_and_dedup(self):
        self.make_book("翻页书")
        # 直接经模块造 120 条 created 事件；其中一条重复追加（补充 4：仍只一条）
        first = None
        for i in range(120):
            ev = annotation_events.append_created("翻页书", 0, f"anno{i:04d}", "thought",
                                                  ["alder"])
            first = first or ev
        again = annotation_events.append_created("翻页书", 0, "anno0000", "thought",
                                                 ["alder"])
        self.assertEqual(again["event_id"], first["event_id"])
        self.assertEqual(len(self.read_events()), 120, "重复追加不得多出一行")
        # 不传 after 从头读，单页 100，has_more
        status, data = self.req("GET", "/api/notifier/annotation-events",
                                headers=NOTIFIER_HEADERS, auth=False)
        page1 = json.loads(data)
        self.assertEqual(len(page1["events"]), 100)
        self.assertTrue(page1["has_more"])
        self.assertEqual(page1["next_after"], page1["events"][-1]["event_id"])
        # after 只回其后；两页无漏无重
        status, data = self.req(
            "GET", f"/api/notifier/annotation-events?after={page1['next_after']}",
            headers=NOTIFIER_HEADERS, auth=False)
        page2 = json.loads(data)
        self.assertEqual(len(page2["events"]), 20)
        self.assertFalse(page2["has_more"])
        ids = [e["event_id"] for e in page1["events"] + page2["events"]]
        self.assertEqual(len(ids), len(set(ids)), "分页不得重复")
        self.assertEqual([e["annotation_id"] for e in page1["events"] + page2["events"]],
                         [f"anno{i:04d}" for i in range(120)], "分页不得漏、不得乱序")
        # 空页：next_after 原样返回传入的 after
        status, data = self.req(
            "GET", f"/api/notifier/annotation-events?after={page2['next_after']}",
            headers=NOTIFIER_HEADERS, auth=False)
        page3 = json.loads(data)
        self.assertEqual(page3, {"events": [], "next_after": page2["next_after"],
                                 "has_more": False})


class PublicAccessGateTests(NotifyFixture):
    """公网匿名只读；机器通知仍只认原有 bearer token。"""

    def setUp(self):
        self._old_public = app.PUBLIC_ACCESS
        app.PUBLIC_ACCESS = True
        self.addCleanup(setattr, app, "PUBLIC_ACCESS", self._old_public)

    def test_anonymous_human_writes_locked(self):
        self.make_book("公网书")
        # 匿名批注新增、按 id 删除和选题均拒绝，不触碰已有内容。
        status, _ = self.post_annotation("公网书", {"anchor": "正文", "note": "匿名想法"},
                                         auth=False)
        self.assertEqual(status, 401)
        self.assertEqual(self.read_stored("公网书"), [])
        status, _ = self.req("DELETE", f"/api/annotations/{quote('公网书')}/0?id=deadbeef",
                             auth=False)
        self.assertEqual(status, 401)
        status, _ = self.req("POST", "/api/topics",
                             json.dumps({"prompt": "公网种子。"}).encode(),
                             {"Content-Type": "application/json"}, auth=False)
        self.assertEqual(status, 401)
        # 上传/删整本书/换背景同样拒绝。
        status, _ = self.req("POST", "/api/upload", "正文。".encode(),
                             {"X-Filename": "x.txt"}, auth=False)
        self.assertEqual(status, 401)
        status, _ = self.req("DELETE", f"/api/books/{quote('公网书')}", auth=False)
        self.assertEqual(status, 401)
        # prefs 接口公网匿名可读（不含正文）
        status, data = self.req("GET", f"/api/annotations/{quote('公网书')}/prefs", auth=False)
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(data), {"default_notify": [], "source": "none"})
        # notifier 读取口照旧只认 token
        status, _ = self.req("GET", "/api/notifier/annotation-events", auth=False)
        self.assertEqual(status, 401)


class ScriptModeSingleInstanceTests(unittest.TestCase):
    """桤木 9/27 终验 A 项回归：生产以 `python3 app.py` 脚本形态启动时，
    子模块里的 `import app` 不得加载出第二份模块实例（锁注册表只有一份）。

    在子进程里用 __main__ 名义加载沙盒 app.py（serve_forever 打桩为空转，
    不真起服务），再导入三个子模块，断言它们拿到的 app 与入口是同一份。
    """

    def test_script_mode_single_app_instance(self):
        import subprocess
        code = (
            "import http.server, importlib.util, json, sys\n"
            "http.server.ThreadingHTTPServer.serve_forever = lambda self: None\n"
            "sys.path.insert(0, sys.argv[1])\n"
            "spec = importlib.util.spec_from_file_location('__main__', sys.argv[2])\n"
            "m = importlib.util.module_from_spec(spec)\n"
            "sys.modules['__main__'] = m\n"
            "spec.loader.exec_module(m)\n"
            "import annotations, annotation_events, annotation_targets\n"
            "print(json.dumps({\n"
            " 'alias_is_entry': sys.modules.get('app') is m,\n"
            " 'annotations': annotations.app is m,\n"
            " 'annotation_events': annotation_events.app is m,\n"
            " 'annotation_targets': annotation_targets.app is m,\n"
            "}))\n"
        )
        proc = subprocess.run(
            [sys.executable, "-c", code, _SANDBOX, os.path.join(_SANDBOX, "app.py")],
            capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        result = json.loads(proc.stdout.strip().splitlines()[-1])
        self.assertEqual(
            result,
            {"alias_is_entry": True, "annotations": True,
             "annotation_events": True, "annotation_targets": True},
            f"脚本形态下出现第二份 app 实例: {result}",
        )


if __name__ == "__main__":
    unittest.main()
