# 主人已读状态 专项测试
# 跑法：在仓库根目录 python3 -m unittest tests.test_reader_state -v
# 覆盖：回复→未读、seen→消失、重复 seen 幂等、未知条目 LookupError（路由 400）、
#       两只回复同一条算两条、书签最多 3 人按最近排序、返回体不含正文、
#       seen 文件只追加、批注删除后不再算未读、批注文件被删后重算不窜缓存
import atexit
import json
import os
import shutil
import sys
import tempfile
import unittest
from urllib.parse import quote
from member_fixture import TEST_MEMBERS

# 沙盒：与 test_annotation_notify.py 同一套隔离纪律，不碰 app/config.json 现役文件
APP_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "app")
_SANDBOX = tempfile.mkdtemp(prefix="rn-sandbox-rs-")
for _name in os.listdir(APP_DIR):
    if _name.endswith(".py"):
        shutil.copy(os.path.join(APP_DIR, _name), os.path.join(_SANDBOX, _name))
with open(os.path.join(_SANDBOX, "config.json"), "w", encoding="utf-8") as _f:
    json.dump({"passcode": "unit-test-passcode-9f3k", "host": "127.0.0.1", "members": TEST_MEMBERS}, _f)
sys.path.insert(0, _SANDBOX)
atexit.register(shutil.rmtree, _SANDBOX, True)

import annotation_events  # noqa: E402
import annotations  # noqa: E402
import reader_state  # noqa: E402

import app  # noqa: E402


class ReaderStateFixture(unittest.TestCase):
    """临时数据目录 + 直接落书落批注，绝不碰 demo 真数据。"""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="rn-reader-state-test-")
        app.BOOKS_DIR = os.path.join(cls.tmp, "books")
        app.PROGRESS_FILE = os.path.join(cls.tmp, "progress.json")
        app.LIBRARY_FILE = os.path.join(cls.tmp, "library.json")
        annotation_events.EVENTS_FILE = os.path.join(cls.tmp, "annotation_events.json")
        reader_state.SEEN_FILE = os.path.join(cls.tmp, "reader_seen.json")
        os.makedirs(app.BOOKS_DIR, exist_ok=True)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)
        annotation_events.EVENTS_FILE = None
        reader_state.SEEN_FILE = None

    def setUp(self):
        for path in (annotation_events.events_file(), reader_state.seen_file()):
            if os.path.exists(path):
                os.remove(path)

    def make_book(self, slug, chapters=("第一章", "第二章")):
        d = os.path.join(app.BOOKS_DIR, slug)
        os.makedirs(os.path.join(d, "annotations"), exist_ok=True)
        app.save_json(os.path.join(d, "meta.json"),
                      {"title": f"《{slug}》", "chapters": list(chapters)})
        return slug

    def her_annotation(self, slug, ch=0, note="主人的想法"):
        """经网页写入口存储层落一条主人的批注（who="user"）。"""
        return annotations.add_annotation(slug, ch,
                                          {"anchor": "正文", "note": note})

    def read_seen(self):
        return app.load_json(reader_state.seen_file(), [])

    def book_group(self, slug, result=None):
        result = result if result is not None else reader_state.unread()
        for group in result["books"]:
            if group["book"] == slug:
                return group
        return None


class UnreadFlowTests(ReaderStateFixture):
    """任务书专项 1/2/5：回复→未读、seen→消失、两只回复同一条算两条。"""

    def test_reply_creates_unread_seen_clears(self):
        self.make_book("已读书")
        item = self.her_annotation("已读书")
        self.assertIsNone(self.book_group("已读书"), "回复前无未读")
        annotations.reply_annotation("birch", "已读书", 0, item["id"], "猫回了。")
        group = self.book_group("已读书")
        self.assertEqual(group["count"], 1)
        self.assertEqual(group["bookmark_actors"], ["birch"])
        self.assertEqual(group["items"], [{
            "annotation_id": item["id"], "chapter": 0,
            "chapter_title": "第一章", "actor": "birch", "at": group["items"][0]["at"],
        }])
        # seen 后消失，全书清空后该组消失
        result = reader_state.mark_seen(
            "已读书", [{"annotation_id": item["id"], "actor": "birch"}])
        self.assertEqual(result, {"ok": True, "marked": 1})
        self.assertIsNone(self.book_group("已读书"))

    def test_two_actors_same_annotation_count_as_two(self):
        self.make_book("双人书")
        item = self.her_annotation("双人书")
        annotations.reply_annotation("birch", "双人书", 0, item["id"], "猫回。")
        annotations.reply_annotation("alder", "双人书", 0, item["id"], "顾回。")
        group = self.book_group("双人书")
        self.assertEqual(group["count"], 2, "同一条批注被两只回复就是两条未读")
        self.assertEqual([i["actor"] for i in group["items"]], ["birch", "alder"])
        # 只标一只，另一只还在
        reader_state.mark_seen("双人书", [{"annotation_id": item["id"], "actor": "birch"}])
        group = self.book_group("双人书")
        self.assertEqual(group["count"], 1)
        self.assertEqual(group["items"][0]["actor"], "alder")

    def test_book_filter_and_unknown_book(self):
        self.make_book("甲书")
        self.make_book("乙书")
        a = self.her_annotation("甲书")
        b = self.her_annotation("乙书")
        annotations.reply_annotation("birch", "甲书", 0, a["id"], "回甲。")
        annotations.reply_annotation("alder", "乙书", 0, b["id"], "回乙。")
        result = reader_state.unread(book="甲书")
        self.assertEqual([g["book"] for g in result["books"]], ["甲书"])
        with self.assertRaises(LookupError):
            reader_state.unread(book="不存在的书")


class SeenSemanticsTests(ReaderStateFixture):
    """任务书专项 2/3/4：幂等、未知条目、只追加。"""

    def test_repeated_seen_is_idempotent(self):
        self.make_book("幂等书")
        item = self.her_annotation("幂等书")
        annotations.reply_annotation("birch", "幂等书", 0, item["id"], "回。")
        payload = [{"annotation_id": item["id"], "actor": "birch"}]
        self.assertEqual(reader_state.mark_seen("幂等书", payload)["marked"], 1)
        self.assertEqual(reader_state.mark_seen("幂等书", payload)["marked"], 0,
                         "重复标同一条返回成功但不重复落盘")
        records = self.read_seen()
        self.assertEqual(len(records), 1)
        self.assertEqual(set(records[0]), {"book", "annotation_id", "actor", "seen_at"})

    def test_unknown_item_raises_lookup_error(self):
        self.make_book("未知书")
        with self.assertRaises(LookupError, msg="标不存在的未读不得静默吞掉"):
            reader_state.mark_seen("未知书",
                                   [{"annotation_id": "deadbeef", "actor": "birch"}])
        self.assertFalse(os.path.exists(reader_state.seen_file()),
                         "全部未知时不落盘")
        with self.assertRaises(LookupError):
            reader_state.mark_seen("不存在的书", [])

    def test_seen_file_append_only(self):
        self.make_book("追加书")
        a = self.her_annotation("追加书", note="想法一")
        b = self.her_annotation("追加书", note="想法二")
        annotations.reply_annotation("birch", "追加书", 0, a["id"], "回一。")
        annotations.reply_annotation("alder", "追加书", 0, b["id"], "回二。")
        reader_state.mark_seen("追加书", [{"annotation_id": a["id"], "actor": "birch"}])
        first = self.read_seen()
        reader_state.mark_seen("追加书", [{"annotation_id": b["id"], "actor": "alder"}])
        records = self.read_seen()
        self.assertEqual(len(records), 2)
        self.assertEqual(records[0], first[0], "已读记录只追加，旧行原样不动")

    def test_mixed_payload_unknown_item_aborts_append(self):
        self.make_book("混合书")
        item = self.her_annotation("混合书")
        annotations.reply_annotation("birch", "混合书", 0, item["id"], "回。")
        with self.assertRaises(LookupError):
            reader_state.mark_seen("混合书", [
                {"annotation_id": item["id"], "actor": "birch"},
                {"annotation_id": "deadbeef", "actor": "birch"},
            ])
        # 未知条目报错时整个请求不得半截落盘
        self.assertFalse(os.path.exists(reader_state.seen_file()))


class BookmarkActorsTests(ReaderStateFixture):
    """任务书专项 6：书签最多 3 人且按最近排序。"""

    def test_bookmark_actors_recent_first_capped_at_three(self):
        self.make_book("书签书")
        item = self.her_annotation("书签书")
        # 直接造事件：第 4 个 actor 现实中不存在，用临时扩充 WRITER_NAMES 验证截断
        old = app.WRITER_NAMES
        app.WRITER_NAMES = {**old, "bot4": "测试四号"}
        self.addCleanup(setattr, app, "WRITER_NAMES", old)
        for actor in ("birch", "alder", "cedar", "bot4"):
            annotation_events.append_replied("书签书", 0, item["id"], actor)
        group = self.book_group("书签书")
        self.assertEqual(group["count"], 4)
        self.assertEqual(group["bookmark_actors"], ["bot4", "cedar", "alder"],
                         "最近回复的在最前，最多 3 人")
        # 同一人再回同一条注的另一章：书签人位置提到最前不重复
        item2 = self.her_annotation("书签书", ch=1, note="另一章想法")
        annotation_events.append_replied("书签书", 1, item2["id"], "birch")
        group = self.book_group("书签书")
        self.assertEqual(group["bookmark_actors"][0], "birch")
        self.assertEqual(len(group["bookmark_actors"]), 3)


class PayloadDisciplineTests(ReaderStateFixture):
    """任务书专项 7 + 判定边界：不含正文、批注删除后不算未读、缓存不窜。"""

    def test_unread_payload_never_carries_body_text(self):
        self.make_book("保密书")
        item = self.her_annotation("保密书", note="特征串NOTE秘密")
        annotations.reply_annotation("birch", "保密书", 0, item["id"], "特征串REPLY秘密")
        raw = json.dumps(reader_state.unread(), ensure_ascii=False)
        self.assertNotIn("特征串NOTE秘密", raw)
        self.assertNotIn("特征串REPLY秘密", raw)
        self.assertNotIn("正文", raw.replace("正文", "") and raw, "anchor 也不得外泄")
        group = self.book_group("保密书")
        self.assertEqual(set(group), {"book", "count", "bookmark_actors", "items"})
        self.assertEqual(set(group["items"][0]),
                         {"annotation_id", "chapter", "chapter_title", "actor", "at"})

    def test_deleted_annotation_drops_unread(self):
        self.make_book("删除书")
        item = self.her_annotation("删除书")
        annotations.reply_annotation("birch", "删除书", 0, item["id"], "回。")
        self.assertEqual(self.book_group("删除书")["count"], 1)
        # 主人把整条批注删了：回复随之失效，未读消失（事件文件不动）
        app.save_json(annotations.anno_path("删除书", 0), [])
        self.assertIsNone(self.book_group("删除书"))

    def test_seen_rejected_when_annotation_deleted_after_reply(self):
        """复核阻断返修：回复事件仍在、批注已删除时，seen 必须 400 不落盘。"""
        self.make_book("删后标书")
        item = self.her_annotation("删后标书")
        annotations.reply_annotation("birch", "删后标书", 0, item["id"], "回。")
        app.save_json(annotations.anno_path("删后标书", 0), [])
        with self.assertRaises(LookupError, msg="此刻已非未读，seen 不得成功"):
            reader_state.mark_seen(
                "删后标书", [{"annotation_id": item["id"], "actor": "birch"}])
        self.assertFalse(os.path.exists(reader_state.seen_file()), "拒绝时不得落盘")
        # 对照：同一本书里仍是未读的键照常能标
        item2 = self.her_annotation("删后标书", ch=1, note="另一章想法")
        annotations.reply_annotation("birch", "删后标书", 1, item2["id"], "回。")
        result = reader_state.mark_seen(
            "删后标书", [{"annotation_id": item2["id"], "actor": "birch"}])
        self.assertEqual(result, {"ok": True, "marked": 1})

    def test_fresh_annotation_after_first_unread_call_is_seen(self):
        """防回归：判定缓存按次计算，先算过一次再来的新批注不得被漏。"""
        self.make_book("时序书")
        self.assertEqual(reader_state.unread()["books"], [])
        item = self.her_annotation("时序书")
        annotations.reply_annotation("cedar", "时序书", 0, item["id"], "回。")
        self.assertEqual(self.book_group("时序书")["count"], 1)

    def test_created_only_events_do_not_count(self):
        """主人点名我们的批注（created 事件）本身不是给主人的新内容。"""
        self.make_book("点名书")
        annotations.add_annotation("点名书", 0,
                                   {"anchor": "正文", "note": "猫看", "notify": ["birch"]})
        self.assertEqual(reader_state.unread()["books"], [])


class RouteTests(unittest.TestCase):
    """接入行验收：GET /api/reader/unread 与 POST /api/reader/seen 走真 HTTP。"""

    @classmethod
    def setUpClass(cls):
        import threading
        cls.tmp = tempfile.mkdtemp(prefix="rn-reader-route-test-")
        app.BOOKS_DIR = os.path.join(cls.tmp, "books")
        app.PROGRESS_FILE = os.path.join(cls.tmp, "progress.json")
        app.LIBRARY_FILE = os.path.join(cls.tmp, "library.json")
        annotation_events.EVENTS_FILE = os.path.join(cls.tmp, "annotation_events.json")
        reader_state.SEEN_FILE = os.path.join(cls.tmp, "reader_seen.json")
        app.WRITER_TOKENS = {"birch": "test-birch-writer-token"}
        os.makedirs(app.BOOKS_DIR, exist_ok=True)
        cls.server = app.ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
        cls.port = cls.server.server_address[1]
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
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
        reader_state.SEEN_FILE = None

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

    def make_reply(self, slug, note="主人的想法"):
        d = os.path.join(app.BOOKS_DIR, slug)
        os.makedirs(os.path.join(d, "annotations"), exist_ok=True)
        app.save_json(os.path.join(d, "meta.json"),
                      {"title": f"《{slug}》", "chapters": ["第一章"]})
        item = annotations.add_annotation(slug, 0, {"anchor": "正文", "note": note})
        status, _ = self.req(
            "POST", f"/api/agent/annotations/{quote(slug)}/0/{item['id']}/reply",
            json.dumps({"text": "猫回了。"}).encode(),
            {"Authorization": "Bearer test-birch-writer-token",
             "Content-Type": "application/json"}, auth=False)
        self.assertEqual(status, 200)
        return item

    def test_unread_get_seen_post_roundtrip(self):
        self.make_reply("路由书")
        status, data = self.req("GET", "/api/reader/unread")
        self.assertEqual(status, 200)
        groups = json.loads(data)["books"]
        (group,) = [g for g in groups if g["book"] == "路由书"]
        self.assertEqual(group["count"], 1)
        self.assertNotIn("note", json.dumps(group), "路由返回体不得含正文")
        item = group["items"][0]
        # 单本过滤
        status, data = self.req("GET", f"/api/reader/unread?book={quote('路由书')}")
        self.assertEqual([g["book"] for g in json.loads(data)["books"]], ["路由书"])
        # seen → 消失；重复 seen 幂等成功
        payload = json.dumps({"book": "路由书", "items": [
            {"annotation_id": item["annotation_id"], "actor": "birch"}]}).encode()
        status, data = self.req("POST", "/api/reader/seen", payload,
                                {"Content-Type": "application/json"})
        self.assertEqual(json.loads(data), {"ok": True, "marked": 1})
        status, data = self.req("GET", "/api/reader/unread?book=" + quote("路由书"))
        self.assertEqual(json.loads(data)["books"], [])
        status, data = self.req("POST", "/api/reader/seen", payload,
                                {"Content-Type": "application/json"})
        self.assertEqual(json.loads(data), {"ok": True, "marked": 0})

    def test_seen_unknown_item_400_and_unknown_book_404(self):
        status, data = self.req(
            "POST", "/api/reader/seen",
            json.dumps({"book": "路由书", "items": [
                {"annotation_id": "deadbeef", "actor": "birch"}]}).encode(),
            {"Content-Type": "application/json"})
        self.assertEqual(status, 400, "标不存在的未读必须 400 不静默吞")
        status, _ = self.req("GET", "/api/reader/unread?book=" + quote("不存在的书"))
        self.assertEqual(status, 404)
        status, _ = self.req(
            "POST", "/api/reader/seen",
            json.dumps({"book": "不存在的书", "items": []}).encode(),
            {"Content-Type": "application/json"})
        self.assertEqual(status, 400)

    def test_public_access_anonymous_gate_same_as_annotations(self):
        """公网只读下：unread 匿名可读，seen 写入必须有主人断言。"""
        self.make_reply("公网路由书")
        old = app.PUBLIC_ACCESS
        app.PUBLIC_ACCESS = True
        self.addCleanup(setattr, app, "PUBLIC_ACCESS", old)
        status, data = self.req("GET", "/api/reader/unread", auth=False)
        self.assertEqual(status, 200)
        payload = json.dumps({"book": "公网路由书", "items": [
            {"annotation_id": "deadbeef", "actor": "birch"}]}).encode()
        status, data = self.req("POST", "/api/reader/seen", payload,
                                {"Content-Type": "application/json"}, auth=False)
        self.assertEqual(status, 401)


if __name__ == "__main__":
    unittest.main()
