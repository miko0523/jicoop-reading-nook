# 专项：章节插图/语音走接口上架 + 阅读进度拆 furthest/resume
# 跑法：在仓库根目录 python3 -m unittest tests.test_chapter_media -v
# 覆盖验收四条：
#   1. 作者成功上架：素材落 DATA_DIR/media/<slug>/chapters/<N>/，<N>.json 生成且格式照旧；
#      同章再传按类替换（三态：只传横幅不动语音），被换下的旧素材进 backup-<时间戳>/ 不直接删。
#   2. 别人的书 / 导入书(source=imported) / 伪装 png（exe 改名）均被拒；音频伪装同理。
#   3. 同 media_key 重发返回首次结果（replayed），不重写不再备份。
#   4. 进度：furthest 只往前走、resume 跟最后停的位置（往回翻也更新）、
#      老记录（只有 ch/page）GET 时补出 furthest/resume 且 resume 缺省=furthest。
#   5. 进度 seen（打开过的章号）：跳章只记打开过的、重复打开不重复、老记录读成 0..furthest.ch、
#      脏 seen 被清洗、POST 后 GET 带 seen（插章平移在 test_chapter_insert.py）。
import base64
import json
import os
import shutil
import sys
import tempfile
import unittest
import unittest.mock
from member_fixture import TEST_MEMBERS

APP_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "app")

# 与 test_app.py 同款沙盒：复制 app 全部 .py 到临时目录、写合成口令配置后导入，
# 不碰 app/config.json 现役文件。
_SANDBOX = tempfile.mkdtemp(prefix="rn-media-sandbox-")
for _name in os.listdir(APP_DIR):
    if _name.endswith(".py"):
        shutil.copy(os.path.join(APP_DIR, _name), os.path.join(_SANDBOX, _name))
with open(os.path.join(_SANDBOX, "config.json"), "w", encoding="utf-8") as _f:
    json.dump({"passcode": "unit-test-passcode-9f3k", "host": "127.0.0.1", "members": TEST_MEMBERS}, _f)
sys.path.insert(0, _SANDBOX)

import chapter_media  # noqa: E402
import chapter_revision  # noqa: E402
import progress_state  # noqa: E402
import web_static  # noqa: E402

import app  # noqa: E402

# 最小合法样本：PNG 头 / JPEG 头 / WEBP / MP3(ID3) / M4A(ftypM4A)，各拼一点内容
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
JPG = b"\xff\xd8\xff\xe0" + b"\x00" * 32
WEBP = b"RIFF" + b"\x10\x00\x00\x00" + b"WEBP" + b"VP8 " + b"\x00" * 16
MP3 = b"ID3\x04\x00\x00\x00\x00\x00\x00" + b"\x00" * 32
M4A = b"\x00\x00\x00\x18" + b"ftyp" + b"M4A " + b"\x00" * 32
EXE = b"MZ\x90\x00" + b"\x00" * 64  # 改名 png 的 exe，必须被嗅探拒掉


def b64(raw):
    return base64.b64encode(raw).decode("ascii")


class ChapterMediaTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="rn-media-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        app.BOOKS_DIR = os.path.join(self.tmp, "books")
        app.WRITING_EVENTS_FILE = os.path.join(self.tmp, "writing_events.json")
        web_static.MEDIA_DIR = os.path.join(self.tmp, "media")
        os.makedirs(app.BOOKS_DIR, exist_ok=True)
        self.slug = self._make_book()

    def _make_book(self, actor="alder", source="writing_nook"):
        slug = f"媒体测试书-{actor}-{source}"
        bdir = os.path.join(app.BOOKS_DIR, slug)
        os.makedirs(os.path.join(bdir, "chapters"))
        with open(os.path.join(bdir, "chapters", "000.txt"), "w", encoding="utf-8") as f:
            f.write("第一章正文。\n")
        app.save_json(os.path.join(bdir, "meta.json"), {
            "title": "媒体测试书", "chapters": ["第一章"], "created": "2026-10-01 10:00",
            "status": "published", "author": app.WRITER_NAMES[actor], "source": source,
        })
        return slug

    def _chapter_dir(self, slug, idx=0):
        return os.path.join(web_static.MEDIA_DIR, slug, "chapters", str(idx))

    def _manifest(self, slug, idx=0):
        return app.load_json(os.path.join(web_static.MEDIA_DIR, slug, "chapters", f"{idx}.json"), None)

    # 验收 1：成功上架 + json 生成 + 再传整份替换留备份
    def test_upload_banner_and_audio_then_replace_keeps_backup(self):
        result = chapter_media.set_chapter_media(self.slug, 0, "alder", {
            "banner": b64(PNG), "audio": [{"data": b64(MP3), "dur": 36.9}],
            "media_key": "media-0001",
        })
        self.assertFalse(result["replayed"])
        self.assertEqual(result["banner"], "banner.png")
        self.assertEqual(result["audio"], [{"src": "00.mp3", "dur": 36.9}])
        manifest = self._manifest(self.slug)
        self.assertEqual(manifest, {"banner": "banner.png",
                                    "audio": [{"src": "00.mp3", "dur": 36.9}]})
        cdir = self._chapter_dir(self.slug)
        with open(os.path.join(cdir, "banner.png"), "rb") as f:
            self.assertEqual(f.read(), PNG)
        with open(os.path.join(cdir, "00.mp3"), "rb") as f:
            self.assertEqual(f.read(), MP3)
        # 同章再传按类替换：只传横幅 → 旧 banner 与旧 json 进 backup 目录不直接删，
        # 没传的语音原地保留、不进备份
        replaced = chapter_media.set_chapter_media(self.slug, 0, "alder", {
            "banner": b64(WEBP), "media_key": "media-0002",
        })
        self.assertEqual(replaced["banner"], "banner.webp")
        self.assertEqual(replaced["audio"], [{"src": "00.mp3", "dur": 36.9}])
        backup = replaced["backup"]
        self.assertTrue(backup and backup.startswith("backup-"))
        bdir = os.path.join(cdir, backup)
        self.assertTrue(os.path.isfile(os.path.join(bdir, "banner.png")))
        self.assertFalse(os.path.exists(os.path.join(bdir, "00.mp3")))
        self.assertTrue(os.path.isfile(os.path.join(bdir, "0.json")))
        self.assertFalse(os.path.exists(os.path.join(cdir, "banner.png")))
        self.assertTrue(os.path.isfile(os.path.join(cdir, "00.mp3")))
        # 事件记账：两次真变更各一条 chapter_media_updated，不发批注通知
        events = app.load_json(app.WRITING_EVENTS_FILE, [])
        media_events = [e for e in events if e.get("kind") == "chapter_media_updated"]
        self.assertEqual(len(media_events), 2)
        self.assertEqual(media_events[0]["actor"], "alder")
        self.assertEqual(media_events[0]["chapter"], 1)

    # 验收 2：权限与内容嗅探
    def test_other_author_imported_book_and_fake_png_rejected(self):
        with self.assertRaises(PermissionError):
            chapter_media.set_chapter_media(self.slug, 0, "birch", {
                "banner": b64(PNG), "media_key": "media-birch-1",
            })
        imported = self._make_book(actor="alder", source="imported")
        with self.assertRaises(PermissionError):
            chapter_media.set_chapter_media(imported, 0, "alder", {
                "banner": b64(PNG), "media_key": "media-imp-1",
            })
        # 伪装 png 的 exe：内容嗅探拒掉，不信扩展名
        with self.assertRaises(ValueError):
            chapter_media.set_chapter_media(self.slug, 0, "alder", {
                "banner": b64(EXE), "media_key": "media-exe-1",
            })
        with self.assertRaises(ValueError):
            chapter_media.set_chapter_media(self.slug, 0, "alder", {
                "audio": [{"data": b64(EXE), "dur": 10}], "media_key": "media-exe-2",
            })
        with self.assertRaises(ValueError):  # 坏 base64
            chapter_media.set_chapter_media(self.slug, 0, "alder", {
                "banner": "!!!not-base64!!!", "media_key": "media-bad-1",
            })
        # 什么都没传 / 删除与上传同时给 → 拒
        with self.assertRaises(ValueError):
            chapter_media.set_chapter_media(self.slug, 0, "alder", {"media_key": "media-noop-1"})
        with self.assertRaises(ValueError):
            chapter_media.set_chapter_media(self.slug, 0, "alder", {
                "banner": b64(PNG), "remove_banner": True, "media_key": "media-conf-1",
            })
        self.assertIsNone(self._manifest(self.slug))  # 全部没落盘

    # 验收 3：同 key 幂等
    def test_same_media_key_replays_without_rewrite(self):
        payload = {"banner": b64(JPG), "media_key": "media-idem-1"}
        first = chapter_media.set_chapter_media(self.slug, 0, "alder", dict(payload))
        replayed = chapter_media.set_chapter_media(self.slug, 0, "alder", dict(payload))
        self.assertTrue(replayed["replayed"])
        self.assertEqual(replayed["banner"], first["banner"])
        self.assertEqual(self._manifest(self.slug)["banner"], "banner.jpg")
        cdir = self._chapter_dir(self.slug)
        self.assertFalse(any(f.startswith("backup-") for f in os.listdir(cdir)))
        events = [e for e in app.load_json(app.WRITING_EVENTS_FILE, [])
                  if e.get("kind") == "chapter_media_updated"]
        self.assertEqual(len(events), 1)
        # 同 key 换内容/换章：不冒充成功，抛 KeyConflict（路由层 409）
        with self.assertRaises(chapter_revision.KeyConflict):
            chapter_media.set_chapter_media(self.slug, 0, "alder", {
                "banner": b64(WEBP), "media_key": "media-idem-1",
            })
        with self.assertRaises(chapter_revision.KeyConflict):
            chapter_media.set_chapter_media(self.slug, 0, "alder", {
                "clear_audio": True, "media_key": "media-idem-1",
            })

    def test_remove_switches_also_backup(self):
        chapter_media.set_chapter_media(self.slug, 0, "alder", {
            "banner": b64(PNG), "audio": [{"data": b64(M4A), "dur": 12}],
            "media_key": "media-rm-0",
        })
        # 单独删横幅：语音保留
        removed = chapter_media.set_chapter_media(self.slug, 0, "alder", {
            "remove_banner": True, "media_key": "media-rm-1",
        })
        self.assertIsNone(removed["banner"])
        self.assertEqual(removed["audio"], [{"src": "00.m4a", "dur": 12.0}])
        # 单独删横幅只动横幅：语音文件留在原目录不进备份，清单里 audio 原样保留
        cdir = self._chapter_dir(self.slug)
        self.assertTrue(os.path.isfile(os.path.join(cdir, "00.m4a")))
        # 只传语音：横幅不动——上一步已删，仍为 None
        chapter_media.set_chapter_media(self.slug, 0, "alder", {
            "audio": [{"data": b64(M4A), "dur": 12}], "media_key": "media-rm-2",
        })
        cleared = chapter_media.set_chapter_media(self.slug, 0, "alder", {
            "clear_audio": True, "media_key": "media-rm-3",
        })
        self.assertEqual(cleared["audio"], [])
        self.assertEqual(self._manifest(self.slug), {"banner": None, "audio": []})
        cdir = self._chapter_dir(self.slug)
        self.assertTrue(any(f.startswith("backup-") for f in os.listdir(cdir)))


class ProgressSplitTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="rn-progress-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        app.PROGRESS_FILE = os.path.join(self.tmp, "progress.json")

    def _record(self, slug, ch, page, mode=2):
        return progress_state.record_progress(
            {"slug": slug, "ch": ch, "page": page, "mode": mode})

    # 验收 4：furthest 只往前、resume 跟最后位置、老数据兼容
    def test_furthest_only_advances_resume_follows_last(self):
        self._record("书A", 2, 5)
        self._record("书A", 1, 0)  # 往回翻
        record = app.load_json(app.PROGRESS_FILE, {})["书A"]
        self.assertEqual(record["furthest"], {"ch": 2, "page": 5})
        self.assertEqual(record["resume"], {"ch": 1, "page": 0})
        # 顶层 ch/page 维持 = resume，旧前端按原字段读不受冲击
        self.assertEqual(record["ch"], 1)
        self.assertEqual(record["page"], 0)
        self._record("书A", 2, 3)  # 同章但没超过最远处
        record = app.load_json(app.PROGRESS_FILE, {})["书A"]
        self.assertEqual(record["furthest"], {"ch": 2, "page": 5})
        self._record("书A", 2, 8)  # 同章更远
        record = app.load_json(app.PROGRESS_FILE, {})["书A"]
        self.assertEqual(record["furthest"], {"ch": 2, "page": 8})

    def test_get_normalizes_legacy_records_without_rewrite(self):
        app.save_json(app.PROGRESS_FILE, {
            "老书": {"ch": 3, "page": 2, "mode": 1, "ts": 1700000000},
            "脏书": "not-a-dict",
        })
        loaded = progress_state.load_progress()
        legacy = loaded["老书"]
        self.assertEqual(legacy["furthest"], {"ch": 3, "page": 2})
        self.assertEqual(legacy["resume"], {"ch": 3, "page": 2})
        self.assertEqual(legacy["ch"], 3)
        self.assertEqual(legacy["ts"], 1700000000)
        self.assertNotIn("脏书", loaded)
        # GET 是只读归一化，不回写文件
        on_disk = app.load_json(app.PROGRESS_FILE, {})
        self.assertNotIn("furthest", on_disk["老书"])
        # 老记录上继续写：furthest 从旧位置接着只往前
        self._record("老书", 1, 0)
        record = app.load_json(app.PROGRESS_FILE, {})["老书"]
        self.assertEqual(record["furthest"], {"ch": 3, "page": 2})
        self.assertEqual(record["resume"], {"ch": 1, "page": 0})

    # 验收 5：seen = 打开过的章号，跳章不会把中间没开过的章也记成读过
    def test_seen_records_only_opened_chapters(self):
        for ch in (0, 1, 5):  # 第 2 章直接跳到第 6 章
            self._record("书A", ch, 0)
        self.assertEqual(app.load_json(app.PROGRESS_FILE, {})["书A"]["seen"], [0, 1, 5])
        for ch in (5, 1, 5):  # 重复打开不重复
            self._record("书A", ch, 2)
        self.assertEqual(app.load_json(app.PROGRESS_FILE, {})["书A"]["seen"], [0, 1, 5])
        self._record("书A", 2, 0)  # 往回翻补开一章：并进去，furthest 不动
        record = app.load_json(app.PROGRESS_FILE, {})["书A"]
        self.assertEqual(record["seen"], [0, 1, 2, 5])
        self.assertEqual(record["furthest"], {"ch": 5, "page": 2})
        self.assertEqual(progress_state.load_progress()["书A"]["seen"], [0, 1, 2, 5])
        self._record("书B", 3, 0)  # 别的书互不影响
        self.assertEqual(progress_state.load_progress()["书B"]["seen"], [3])

    def test_legacy_record_without_seen_reads_as_zero_to_furthest(self):
        app.save_json(app.PROGRESS_FILE, {
            "老书": {"ch": 3, "page": 2, "mode": 1, "ts": 1700000000},
            "双值老书": {"ch": 1, "page": 0, "mode": 2, "ts": 1, "furthest": {"ch": 4, "page": 0},
                         "resume": {"ch": 1, "page": 0}},
        })
        loaded = progress_state.load_progress()
        self.assertEqual(loaded["老书"]["seen"], [0, 1, 2, 3])
        self.assertEqual(loaded["双值老书"]["seen"], [0, 1, 2, 3, 4])  # 取 furthest 不取 resume
        self.assertNotIn("seen", app.load_json(app.PROGRESS_FILE, {})["老书"])  # GET 不回写
        self._record("老书", 7, 0)  # 老记录上继续写：旧口径的 0..3 并上新开的第 7 章
        self.assertEqual(app.load_json(app.PROGRESS_FILE, {})["老书"]["seen"], [0, 1, 2, 3, 7])
        # 老记录的 furthest.ch 脏到离谱也不会展开成巨型列表
        app.save_json(app.PROGRESS_FILE, {"怪书": {"ch": 10 ** 9, "page": 0, "mode": 1}})
        self.assertEqual(len(progress_state.load_progress()["怪书"]["seen"]), progress_state.SEEN_LIMIT)

    def test_dirty_seen_is_cleaned(self):
        dirty = [5, 5, True, False, -3, "2", 7.0, None, {"a": 1}, [1], 0]
        app.save_json(app.PROGRESS_FILE, {
            "脏书": {"ch": 5, "page": 0, "mode": 1, "ts": 1, "seen": dirty},
            "非数组": {"ch": 2, "page": 0, "mode": 1, "ts": 1, "seen": "0,1,2"},
            "超长": {"ch": 0, "page": 0, "mode": 1, "ts": 1, "seen": list(range(6000))},
        })
        loaded = progress_state.load_progress()
        self.assertEqual(loaded["脏书"]["seen"], [0, 5])  # bool/负数/字符串/浮点/嵌套全丢，去重升序
        self.assertEqual(loaded["非数组"]["seen"], [0, 1, 2])  # seen 不是数组 = 没有，按旧口径兜底
        self.assertEqual(loaded["超长"]["seen"], list(range(progress_state.SEEN_LIMIT)))
        self._record("脏书", 3, 0)  # 写入时同样先清洗再并进
        self.assertEqual(app.load_json(app.PROGRESS_FILE, {})["脏书"]["seen"], [0, 3, 5])

    def test_bad_progress_rejected(self):
        with self.assertRaises(ValueError):
            self._record("书A", -1, 0)
        with self.assertRaises(ValueError):
            progress_state.record_progress({"slug": "书A", "ch": True, "page": 0, "mode": 2})
        with self.assertRaises(ValueError):
            progress_state.record_progress({"ch": 0, "page": 0, "mode": 2})
        with self.assertRaises(ValueError):
            progress_state.record_progress({"slug": "书A", "ch": 0, "page": 0})
        self.assertEqual(progress_state.load_progress(), {})


class MediaRouteTests(unittest.TestCase):
    """路由级：writer token 认证 + 413/403/404 映射。"""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="rn-media-http-")
        app.BOOKS_DIR = os.path.join(cls.tmp, "books")
        app.WRITING_EVENTS_FILE = os.path.join(cls.tmp, "writing_events.json")
        app.PROGRESS_FILE = os.path.join(cls.tmp, "progress.json")
        web_static.MEDIA_DIR = os.path.join(cls.tmp, "media")
        web_static.WEB_DIR = os.path.join(cls.tmp, "web")
        app.WRITER_TOKENS = {"alder": "test-alder-writer-token",
                             "birch": "test-birch-writer-token"}
        os.makedirs(app.BOOKS_DIR, exist_ok=True)
        import http.client
        import threading
        cls._http = http.client
        cls.server = app.ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.slug = "媒体路由书"
        bdir = os.path.join(app.BOOKS_DIR, cls.slug)
        os.makedirs(os.path.join(bdir, "chapters"))
        with open(os.path.join(bdir, "chapters", "000.txt"), "w", encoding="utf-8") as f:
            f.write("正文。\n")
        app.save_json(os.path.join(bdir, "meta.json"), {
            "title": "媒体路由书", "chapters": ["第一章"], "created": "2026-10-01 10:00",
            "status": "published", "author": app.WRITER_NAMES["alder"],
            "source": "writing_nook",
        })

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    @classmethod
    def _req(cls, method, path, body=None, headers=None):
        from urllib.parse import quote
        path = "/".join(quote(p, safe="") for p in path.split("/"))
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

    @classmethod
    def _login_cookie(cls):
        conn = cls._http.HTTPConnection("127.0.0.1", cls.port, timeout=10)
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

    def test_media_read_route_hits_data_dir_and_falls_back(self):
        cookie = self._login_cookie()
        # 上架一章媒体后，/v2/covers/... 同一 URL 读到数据目录里的新件（前端无感）
        chapter_media.set_chapter_media(self.slug, 0, "alder", {
            "banner": b64(PNG), "audio": [{"data": b64(MP3), "dur": 36.9}],
            "media_key": "route-read-1",
        })
        base = f"/v2/covers/{self.slug}/chapters"
        status, data = self._req("GET", f"{base}/0.json", headers={"Cookie": cookie})
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(data)["banner"], "banner.png")
        status, data = self._req("GET", f"{base}/0/banner.png", headers={"Cookie": cookie})
        self.assertEqual(status, 200)
        self.assertEqual(data, PNG)
        status, data = self._req("GET", f"{base}/0/00.mp3", headers={"Cookie": cookie})
        self.assertEqual(data, MP3)
        # 旧件兜底：只手动放在旧 web/covers 下的素材继续能读
        legacy = os.path.join(web_static.WEB_DIR, "covers", "兜底旧书", "chapters")
        os.makedirs(os.path.join(legacy, "0"))
        with open(os.path.join(legacy, "0.json"), "w", encoding="utf-8") as f:
            json.dump({"banner": None, "audio": [{"src": "00.mp3", "dur": 9}]}, f)
        with open(os.path.join(legacy, "0", "00.mp3"), "wb") as f:
            f.write(MP3)
        status, data = self._req("GET", "/v2/covers/兜底旧书/chapters/0.json",
                                 headers={"Cookie": cookie})
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(data)["audio"][0]["dur"], 9)
        # 穿越：covers/../ 逃逸两个根都被拒
        status, _ = self._req("GET", "/v2/covers/..%2f..%2fmedia-revisions.json",
                              headers={"Cookie": cookie})
        self.assertEqual(status, 404)
        status, _ = self._req("GET", "/v2/covers/%2e%2e/%2e%2e/config.json",
                              headers={"Cookie": cookie})
        self.assertEqual(status, 404)

    def test_media_route_roundtrip(self):
        path = f"/api/writer/books/{self.slug}/chapters/0/media"
        payload = json.dumps({
            "banner": b64(PNG), "audio": [{"data": b64(MP3), "dur": 36.9}],
            "media_key": "route-media-1",
        }).encode()
        status, _ = self._req("POST", path, payload)  # 无 token
        self.assertEqual(status, 401)
        status, _ = self._req("POST", path, payload,  # 别人的 token
                              {"Authorization": "Bearer test-birch-writer-token",
                               "Content-Type": "application/json"})
        self.assertEqual(status, 403)
        status, data = self._req("POST", path, payload,
                                 {"Authorization": "Bearer test-alder-writer-token",
                                  "Content-Type": "application/json"})
        self.assertEqual(status, 200, data)
        result = json.loads(data)
        self.assertFalse(result["replayed"])
        self.assertEqual(result["banner"], "banner.png")
        self.assertEqual(result["audio"], [{"src": "00.mp3", "dur": 36.9}])
        status, data = self._req("POST", path, payload,
                                 {"Authorization": "Bearer test-alder-writer-token",
                                  "Content-Type": "application/json"})
        self.assertTrue(json.loads(data)["replayed"])
        # 伪装 png 走路由 → 400
        status, _ = self._req("POST", path, json.dumps({
            "banner": b64(EXE), "media_key": "route-media-2",
        }).encode(), {"Authorization": "Bearer test-alder-writer-token",
                      "Content-Type": "application/json"})
        self.assertEqual(status, 400)

    def test_progress_route_returns_furthest_and_resume(self):
        # 公网未开时 /api/progress 要网页会话；沙盒默认口令配置，先登录
        conn = self._http.HTTPConnection("127.0.0.1", self.port, timeout=10)
        body = json.dumps({"passcode": app.PASSCODE}).encode()
        conn.putrequest("POST", "/api/login")
        conn.putheader("Content-Length", str(len(body)))
        conn.endheaders()
        conn.send(body)
        resp = conn.getresponse()
        cookie = resp.getheader("Set-Cookie").split(";")[0]
        resp.read()
        conn.close()
        headers = {"Content-Type": "application/json", "Cookie": cookie}
        self._req("POST", "/api/progress",
                  json.dumps({"slug": "进度路由书", "ch": 2, "page": 5, "mode": 2}).encode(),
                  headers)
        self._req("POST", "/api/progress",
                  json.dumps({"slug": "进度路由书", "ch": 1, "page": 0, "mode": 2}).encode(),
                  headers)
        status, data = self._req("GET", "/api/progress", headers={"Cookie": cookie})
        self.assertEqual(status, 200)
        record = json.loads(data)["进度路由书"]
        self.assertEqual(record["furthest"], {"ch": 2, "page": 5})
        self.assertEqual(record["resume"], {"ch": 1, "page": 0})
        self.assertEqual(record["ch"], 1)  # 顶层 ch/page = resume，旧前端照旧

    def test_progress_route_returns_seen_for_jumped_chapters(self):
        cookie = self._login_cookie()
        headers = {"Content-Type": "application/json", "Cookie": cookie}
        for ch in (0, 1, 5, 1):  # 第 2 章直接跳第 6 章再翻回第 2 章
            status, _ = self._req("POST", "/api/progress",
                                  json.dumps({"slug": "跳章路由书", "ch": ch, "page": 0, "mode": 2}).encode(),
                                  headers)
            self.assertEqual(status, 200)
        status, data = self._req("GET", "/api/progress", headers={"Cookie": cookie})
        self.assertEqual(status, 200)
        record = json.loads(data)["跳章路由书"]
        self.assertEqual(record["seen"], [0, 1, 5])
        self.assertEqual((record["furthest"]["ch"], record["resume"]["ch"]), (5, 1))


class ChapterMediaReworkTests(unittest.TestCase):
    """返修：替换非原子回滚 + 单独删除不连带清空另一类。"""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="rn-media-fix-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        app.BOOKS_DIR = os.path.join(self.tmp, "books")
        app.WRITING_EVENTS_FILE = os.path.join(self.tmp, "writing_events.json")
        web_static.MEDIA_DIR = os.path.join(self.tmp, "media")
        os.makedirs(app.BOOKS_DIR, exist_ok=True)
        self.slug = f"返修测试书-{len(os.listdir(app.BOOKS_DIR))}"
        bdir = os.path.join(app.BOOKS_DIR, self.slug)
        os.makedirs(os.path.join(bdir, "chapters"))
        with open(os.path.join(bdir, "chapters", "000.txt"), "w", encoding="utf-8") as f:
            f.write("第一章正文。\n")
        app.save_json(os.path.join(bdir, "meta.json"), {
            "title": "返修测试书", "chapters": ["第一章"], "created": "2026-10-01 10:00",
            "status": "published", "author": app.WRITER_NAMES["alder"],
            "source": "writing_nook",
        })

    def _chapter_dir(self, idx=0):
        return os.path.join(web_static.MEDIA_DIR, self.slug, "chapters", str(idx))

    def _manifest(self, idx=0):
        return app.load_json(
            os.path.join(web_static.MEDIA_DIR, self.slug, "chapters", f"{idx}.json"), None)

    def test_failed_save_json_rolls_back_keeps_old_media(self):
        chapter_media.set_chapter_media(self.slug, 0, "alder", {
            "banner": b64(PNG), "audio": [{"data": b64(MP3), "dur": 36.9}],
            "media_key": "fix-old-1",
        })
        cdir = self._chapter_dir()
        old_manifest = self._manifest()
        # 注入失败：整份替换时清单 save_json 写崩
        real_save = app.save_json

        def boom(path, data):
            if path.endswith(os.path.join("chapters", "0.json")):
                raise OSError("disk full (injected)")
            return real_save(path, data)

        with unittest.mock.patch.object(app, "save_json", side_effect=boom):
            with self.assertRaises(OSError):
                chapter_media.set_chapter_media(self.slug, 0, "alder", {
                    "banner": b64(WEBP), "media_key": "fix-new-1",
                })
        # 失败后章节保持旧样子：旧清单原样、旧素材文件都在且可读
        self.assertEqual(self._manifest(), old_manifest)
        with open(os.path.join(cdir, "banner.png"), "rb") as f:
            self.assertEqual(f.read(), PNG)
        with open(os.path.join(cdir, "00.mp3"), "rb") as f:
            self.assertEqual(f.read(), MP3)
        # 没写出半截新件；历史没落账（media_key 不占位，可重试）
        self.assertFalse(os.path.exists(os.path.join(cdir, "banner.webp")))
        chapter_media.set_chapter_media(self.slug, 0, "alder", {
            "banner": b64(WEBP), "media_key": "fix-new-1",
        })
        # 三态：重试只换横幅，语音原样保留
        self.assertEqual(self._manifest(), {"banner": "banner.webp", "audio": [{"src": "00.mp3", "dur": 36.9}]})

    def test_remove_banner_keeps_audio(self):
        chapter_media.set_chapter_media(self.slug, 0, "alder", {
            "banner": b64(PNG), "audio": [{"data": b64(MP3), "dur": 36.9}],
            "media_key": "fix-rm-0",
        })
        removed = chapter_media.set_chapter_media(self.slug, 0, "alder", {
            "remove_banner": True, "media_key": "fix-rm-1",
        })
        self.assertIsNone(removed["banner"])
        self.assertEqual(removed["audio"], [{"src": "00.mp3", "dur": 36.9}])
        self.assertEqual(self._manifest(),
                         {"banner": None, "audio": [{"src": "00.mp3", "dur": 36.9}]})
        cdir = self._chapter_dir()
        with open(os.path.join(cdir, "00.mp3"), "rb") as f:
            self.assertEqual(f.read(), MP3)
        self.assertFalse(os.path.exists(os.path.join(cdir, "banner.png")))

    def test_clear_audio_keeps_banner(self):
        chapter_media.set_chapter_media(self.slug, 0, "alder", {
            "banner": b64(JPG), "audio": [{"data": b64(M4A), "dur": 12}],
            "media_key": "fix-cl-0",
        })
        cleared = chapter_media.set_chapter_media(self.slug, 0, "alder", {
            "clear_audio": True, "media_key": "fix-cl-1",
        })
        self.assertEqual(cleared["banner"], "banner.jpg")
        self.assertEqual(cleared["audio"], [])
        self.assertEqual(self._manifest(), {"banner": "banner.jpg", "audio": []})
        cdir = self._chapter_dir()
        with open(os.path.join(cdir, "banner.jpg"), "rb") as f:
            self.assertEqual(f.read(), JPG)
        self.assertFalse(os.path.exists(os.path.join(cdir, "00.m4a")))


if __name__ == "__main__":
    unittest.main()
