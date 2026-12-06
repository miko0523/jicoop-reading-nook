# 复核返修 · 故障回归测试（2026-10-01）
# 跑法：在仓库根目录 python3 -m unittest tests.test_revision_fix -v
# 覆盖四条缺陷（故障注入/mock 按点失败）：
#   1. 旧版会丢：mock save_json 让 meta 保存失败 → 同 key 重试后
#      最初旧版（000.v1.txt）内容必须还是最初正文，不被新正文覆盖；状态收敛。
#   2. 事件漏记：mock append_event 首次失败 → 重试返回 replayed 且事件补上、只记一条。
#   3. 跨章假成功：同 key 用于另一章 → KeyConflict（revise 与 media 都验；
#      media 另验同章换内容/换操作的冲突）；路由层映射 409。
#   4. 软链越界：chapters 目录/章节文件/covers 落点是软链时一律拒写。
import base64
import json
import os
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch
from member_fixture import TEST_MEMBERS

APP_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "app")

# 与 test_app.py 同款沙盒：复制 app 全部 .py 到临时目录、写合成口令配置后导入，
# 不碰 app/config.json 现役文件。
_SANDBOX = tempfile.mkdtemp(prefix="rn-fix-sandbox-")
for _name in os.listdir(APP_DIR):
    if _name.endswith(".py"):
        shutil.copy(os.path.join(APP_DIR, _name), os.path.join(_SANDBOX, _name))
with open(os.path.join(_SANDBOX, "config.json"), "w", encoding="utf-8") as _f:
    json.dump({"passcode": "unit-test-passcode-9f3k", "host": "127.0.0.1", "members": TEST_MEMBERS}, _f)
sys.path.insert(0, _SANDBOX)

import chapter_media  # noqa: E402
import chapter_revision  # noqa: E402
import web_static  # noqa: E402

import app  # noqa: E402


class RevisionFixTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="rn-fix-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        app.BOOKS_DIR = os.path.join(self.tmp, "books")
        app.WRITING_EVENTS_FILE = os.path.join(self.tmp, "writing_events.json")
        web_static.MEDIA_DIR = os.path.join(self.tmp, "media")
        os.makedirs(app.BOOKS_DIR, exist_ok=True)
        self.slug = self._make_book()

    def _make_book(self, chapters=("第一章", "第二章"), source="writing_nook", actor="alder"):
        slug = f"返修书-{len(chapters)}章-{source}"
        bdir = os.path.join(app.BOOKS_DIR, slug)
        os.makedirs(os.path.join(bdir, "chapters"))
        for i in range(len(chapters)):
            with open(os.path.join(bdir, "chapters", f"{i:03d}.txt"), "w", encoding="utf-8") as f:
                f.write(f"{chapters[i]}最初的正文。\n")
        app.save_json(os.path.join(bdir, "meta.json"), {
            "title": "返修书", "chapters": list(chapters), "created": "2026-10-01 10:00",
            "status": "published", "author": app.WRITER_NAMES[actor], "source": source,
        })
        return slug

    def _revise(self, slug, idx, text, key, actor="alder"):
        return chapter_revision.revise_chapter(slug, idx, actor, {
            "text": text, "revision_key": key,
        })

    # 缺陷 1：meta 保存失败 → 重试不得覆盖最初旧版，且状态收敛
    def test_meta_save_failure_retry_preserves_original_backup(self):
        real_save = app.save_json
        meta_path = os.path.join(app.book_dir(self.slug), "meta.json")

        failures = [1]

        def flaky_save(path, data):
            if path == meta_path and failures[0] > 0:
                failures[0] -= 1
                raise OSError("注入：meta 保存失败")
            return real_save(path, data)

        with patch.object(app, "save_json", side_effect=flaky_save):
            with self.assertRaises(OSError):
                self._revise(self.slug, 0, "第一章修订后的正文。", "fix-key-0001")
        bdir = app.book_dir(self.slug)
        backup = os.path.join(bdir, "chapters", "000.v1.txt")
        self.assertTrue(os.path.exists(backup))
        # 此刻：备份=最初正文，章节文件已是新正文，history 没落盘（故障点在其前）
        with open(backup, encoding="utf-8") as f:
            self.assertEqual(f.read(), "第一章最初的正文。\n")
        # 同 key 重试：收敛成功，且最初旧版不被覆盖
        result = self._revise(self.slug, 0, "第一章修订后的正文。", "fix-key-0001")
        self.assertFalse(result["replayed"])
        self.assertEqual(result["version"], 1)
        with open(backup, encoding="utf-8") as f:
            self.assertEqual(f.read(), "第一章最初的正文。\n")  # 保真：还是最初旧版
        with open(os.path.join(bdir, "chapters", "000.txt"), encoding="utf-8") as f:
            self.assertEqual(f.read(), "第一章修订后的正文。")
        history = app.load_json(os.path.join(bdir, "revisions.json"), [])
        self.assertEqual(len(history), 1)
        self.assertEqual(history[0]["version"], 1)
        # 不产生多余的 v2
        self.assertFalse(os.path.exists(os.path.join(bdir, "chapters", "000.v2.txt")))

    # 缺陷 2：事件写入失败 → 重试（replay 路径）补上，且只记一条
    def test_event_write_failure_retried_and_recorded_once(self):
        self._revise(self.slug, 0, "第一章修订后的正文。", "fix-key-0002")
        real_append = chapter_revision.append_event
        calls = []

        def flaky_append(event):
            calls.append(event["id"])
            if len(calls) == 1:
                raise OSError("注入：事件写入失败")
            return real_append(event)

        # 第二次修订：history 落盘后事件写失败
        with patch.object(chapter_revision, "append_event", side_effect=flaky_append):
            with self.assertRaises(OSError):
                self._revise(self.slug, 0, "第一章再修订的正文。", "fix-key-0003")
        events = app.load_json(app.WRITING_EVENTS_FILE, [])
        self.assertFalse(any(e.get("kind") == "chapter_revised"
                             and e.get("version") == 2 for e in events))
        # 同 key 重发：返回 replayed，同时把漏掉的事件补上
        result = self._revise(self.slug, 0, "第一章再修订的正文。", "fix-key-0003")
        self.assertTrue(result["replayed"])
        self.assertEqual(result["version"], 2)
        events = app.load_json(app.WRITING_EVENTS_FILE, [])
        revised = [e for e in events if e.get("kind") == "chapter_revised"
                   and e.get("version") == 2]
        self.assertEqual(len(revised), 1)
        # 事件 id 稳定派生：同一修订同一个 id
        self.assertEqual(revised[0]["id"],
                         chapter_revision.derive_event_id(
                             "chapter_revised", self.slug, 0, "fix-key-0003"))
        # 再重发一次也不多记
        self._revise(self.slug, 0, "第一章再修订的正文。", "fix-key-0003")
        events = app.load_json(app.WRITING_EVENTS_FILE, [])
        self.assertEqual(len([e for e in events if e.get("kind") == "chapter_revised"
                              and e.get("version") == 2]), 1)

    # 缺陷 3：跨章/跨操作复用同 key → KeyConflict，不冒充成功
    def test_same_key_across_chapters_or_operations_conflicts(self):
        self._revise(self.slug, 0, "第一章修订。", "fix-key-0004")
        with self.assertRaises(chapter_revision.KeyConflict):
            self._revise(self.slug, 1, "第二章也想用这个 key。", "fix-key-0004")
        # 被拒的第二章确实没改
        with open(os.path.join(app.book_dir(self.slug), "chapters", "001.txt"),
                  encoding="utf-8") as f:
            self.assertEqual(f.read(), "第二章最初的正文。\n")
        # media 同款：跨章
        chapter_media.set_chapter_media(self.slug, 0, "alder", {
            "banner": _b64(PNG), "media_key": "fix-media-1",
        })
        with self.assertRaises(chapter_revision.KeyConflict):
            chapter_media.set_chapter_media(self.slug, 1, "alder", {
                "banner": _b64(PNG), "media_key": "fix-media-1",
            })
        # media 同款：同章换操作（上传 → 删除）
        with self.assertRaises(chapter_revision.KeyConflict):
            chapter_media.set_chapter_media(self.slug, 0, "alder", {
                "remove_banner": True, "media_key": "fix-media-1",
            })

    # 缺陷 4：软链越界一律拒
    def test_symlink_targets_rejected(self):
        bdir = app.book_dir(self.slug)
        outside = os.path.join(self.tmp, "别人的地盘")
        os.makedirs(outside)
        # chapters 目录整体是软链
        real_chapters = os.path.join(bdir, "chapters")
        moved = os.path.join(self.tmp, "chapters-real")
        os.replace(real_chapters, moved)
        os.symlink(moved, real_chapters)
        with self.assertRaises(ValueError):
            self._revise(self.slug, 0, "改写。", "fix-key-0005")
        os.remove(real_chapters)
        os.replace(moved, real_chapters)
        # 章节文件本身是软链
        os.replace(os.path.join(real_chapters, "000.txt"),
                   os.path.join(outside, " hostage.txt"))
        os.symlink(os.path.join(outside, " hostage.txt"),
                   os.path.join(real_chapters, "000.txt"))
        with self.assertRaises(ValueError):
            self._revise(self.slug, 0, "改写。", "fix-key-0006")
        with open(os.path.join(outside, " hostage.txt"), encoding="utf-8") as f:
            self.assertEqual(f.read(), "第一章最初的正文。\n")  # 人质文件没被动
        # media：media/<slug> 是软链（_media_dir realpath 逃逸拒为 LookupError，
        # 软链本体拒为 ValueError，两者都算拒写）
        cdir_parent = web_static.MEDIA_DIR
        os.makedirs(cdir_parent)
        os.symlink(outside, os.path.join(cdir_parent, self.slug))
        with self.assertRaises((ValueError, LookupError)):
            chapter_media.set_chapter_media(self.slug, 0, "alder", {
                "banner": _b64(PNG), "media_key": "fix-media-2",
            })


class RevisionFixRouteTests(unittest.TestCase):
    """路由级：KeyConflict 映射 409。"""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="rn-fix-http-")
        app.BOOKS_DIR = os.path.join(cls.tmp, "books")
        app.WRITING_EVENTS_FILE = os.path.join(cls.tmp, "writing_events.json")
        app.WRITER_TOKENS = {"alder": "test-alder-writer-token"}
        os.makedirs(app.BOOKS_DIR, exist_ok=True)
        import http.client
        import threading
        cls._http = http.client
        cls.server = app.ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.slug = "返修路由书"
        bdir = os.path.join(app.BOOKS_DIR, cls.slug)
        os.makedirs(os.path.join(bdir, "chapters"))
        for i in range(2):
            with open(os.path.join(bdir, "chapters", f"{i:03d}.txt"), "w",
                      encoding="utf-8") as f:
                f.write(f"第{i + 1}章正文。\n")
        app.save_json(os.path.join(bdir, "meta.json"), {
            "title": "返修路由书", "chapters": ["第一章", "第二章"],
            "created": "2026-10-01 10:00", "status": "published",
            "author": app.WRITER_NAMES["alder"], "source": "writing_nook",
        })

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    @classmethod
    def _post_revise(cls, idx, key, text):
        from urllib.parse import quote
        conn = cls._http.HTTPConnection("127.0.0.1", cls.port, timeout=10)
        path = f"/api/writer/books/{quote(cls.slug, safe='')}/chapters/{idx}/revise"
        body = json.dumps({"text": text, "revision_key": key}).encode()
        conn.putrequest("POST", path)
        conn.putheader("Authorization", "Bearer test-alder-writer-token")
        conn.putheader("Content-Type", "application/json")
        conn.putheader("Content-Length", str(len(body)))
        conn.endheaders()
        conn.send(body)
        resp = conn.getresponse()
        resp.read()
        conn.close()
        return resp.status

    def test_cross_chapter_key_conflict_maps_409(self):
        self.assertEqual(self._post_revise(0, "route-fix-1", "第一章修订。"), 200)
        self.assertEqual(self._post_revise(1, "route-fix-1", "第二章蹭 key。"), 409)


PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32


def _b64(raw):
    return base64.b64encode(raw).decode("ascii")


if __name__ == "__main__":
    unittest.main()
