# 专项：单书原子插章（补丁）
# 跑法：在仓库根目录 python3 -m pytest -q tests/test_chapter_insert.py
# 覆盖：
#   八类数据逐项平移（k=0 / 中间 / n-1）；原章正文、留档、批注、素材逐个哈希平移后不变；别的书一字节不动；
#   每个 journal 阶段注入失败（进程内回滚）与崩溃后重启恢复 → 回到原目录树 + 原 JSON 字节；
#   连续三次逆序插入后重放第一次的 insert_key → 返回现位置、不重复插；同 key 不同内容 409；
#   同 key 并发、不同书并发、insert_key 单书作用域；排队的插章按先提交的插章换算 position；
#   插入同时 progress 更新、批注新增/回复都不丢（函数层，靠文件锁）。
# HTTP 层（读写门、章号换算、换位窗口、超时、路由、恢复失败 503）在 test_chapter_insert_gate.py，
# 复用本文件的 InsertBase 夹具。只用临时数据目录，不碰任何现役数据。
import hashlib
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from member_fixture import TEST_MEMBERS

APP_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "app")

# 与 test_app.py 同款沙盒：复制 app 全部 .py 到临时目录、写合成口令配置后导入，
# 不碰 app/config.json 现役文件。
_SANDBOX = tempfile.mkdtemp(prefix="rn-insert-sandbox-")
for _name in os.listdir(APP_DIR):
    if _name.endswith(".py"):
        shutil.copy(os.path.join(APP_DIR, _name), os.path.join(_SANDBOX, _name))
with open(os.path.join(_SANDBOX, "config.json"), "w", encoding="utf-8") as _f:
    json.dump({"passcode": "unit-test-passcode-9f3k", "host": "127.0.0.1", "members": TEST_MEMBERS}, _f)
sys.path.insert(0, _SANDBOX)

import annotation_events  # noqa: E402
import annotation_targets  # noqa: E402
import annotations  # noqa: E402
import chapter_insert  # noqa: E402
import chapter_insert_journal as journal  # noqa: E402
import chapter_insert_shift  # noqa: E402
import chapter_revision  # noqa: E402
import insert_gate  # noqa: E402
import progress_state  # noqa: E402
import reader_state  # noqa: E402
import web_static  # noqa: E402

import app  # noqa: E402

ACTOR = "alder"
SLUG = "雾里的小站-abc123-alder"
OTHER = "邻居书-abc123-birch"
IMPORTED = "克拉拉与太阳"
TOPIC = "abc123abc123"
KEY = "insert-0923"
NEW_TITLE = "补回的旧篇"
NEW_TEXT = "九月二十三日那晚的灯。"
TITLES = ["第一章 灯", "第二章 毯子", "第三章 狼", "第四章 雪"]
OLD_UPDATED = "2026-10-01 10:00"
TOKENS = {"alder": "test-alder-writer-token", "birch": "test-birch-writer-token",
          "cedar": "test-cedar-writer-token"}
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 16
WEBP = b"RIFF\x10\x00\x00\x00WEBPVP8 " + b"\x00" * 16
FAULTS = ["stage_media", "move1", "move2", "move3", "move4", "json_progress", "verify", "before_done"]


class Crash(BaseException):
    """模拟进程在这一步死掉：不走进程内回滚，现场留给重启恢复。"""


def _put(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data if isinstance(data, bytes) else data.encode("utf-8"))


def _json(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    app.save_json(path, data)


def _read(path):
    with open(path, "rb") as f:
        return f.read()


def _tree(root):
    """root 下所有文件 {相对路径: 字节}。"""
    out = {}
    for dirpath, _dirs, files in os.walk(root):
        for name in files:
            path = os.path.join(dirpath, name)
            out[os.path.relpath(path, root)] = _read(path)
    return out


def _sub(snap, prefix):
    return {key: value for key, value in snap.items() if key == prefix or key.startswith(prefix + "/")}


def _ae(book, chapter, aid, kind="annotation_created"):
    return {"event_id": hashlib.sha256(f"{kind}|{book}|{chapter}|{aid}".encode()).hexdigest()[:12],
            "kind": kind, "book": book, "book_title": "书", "chapter": chapter,
            "chapter_title": "章", "annotation_id": aid, "actor": "birch", "at": OLD_UPDATED}


class InsertBase(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp(prefix="rn-insert-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        d = self.tmp
        for obj, attr, value in (
            (app, "DATA_DIR", d),
            (app, "BOOKS_DIR", os.path.join(d, "books")),
            (app, "PROGRESS_FILE", os.path.join(d, "progress.json")),
            (app, "LIBRARY_FILE", os.path.join(d, "library.json")),
            (app, "TOPICS_DIR", os.path.join(d, "topics")),
            (app, "DRAFTS_DIR", os.path.join(d, "drafts")),
            (app, "WRITING_EVENTS_FILE", os.path.join(d, "writing_events.json")),
            (app, "WRITER_TOKENS", dict(TOKENS)),
            (app, "PUBLIC_ACCESS", False),
            (annotation_events, "EVENTS_FILE", os.path.join(d, "annotation_events.json")),
            (annotation_targets, "PREFS_FILE", os.path.join(d, "annotation_prefs.json")),
            (reader_state, "SEEN_FILE", os.path.join(d, "reader_seen.json")),
            (web_static, "MEDIA_DIR", os.path.join(d, "media")),
            (journal, "TX_ROOT", None),
            (insert_gate, "GATE", insert_gate.RWGate()),  # 每例一把新门、一份空代际账
            (insert_gate, "_log", []),
        ):
            patcher = patch.object(obj, attr, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.addCleanup(journal._stuck.clear)
        self._build()
        self.original = self.snapshot()

    # ---------- 夹具：一本 4 章的写书信箱书 + 邻居书 + 导入书，八类数据都有料 ----------
    def _build(self):
        d = self.tmp
        book = self.book()
        for i, title in enumerate(TITLES):
            _put(f"{book}/chapters/{i:03d}.txt", f"《雾里的小站》{title}的正文，只挪位置不改内容。\n")
        _put(f"{book}/chapters/001.v1.txt", "第二章旧版。\n")
        _put(f"{book}/chapters/003.v1.txt", "第四章旧版一。\n")
        _put(f"{book}/chapters/003.v2.txt", "第四章旧版二。\n")
        _json(f"{book}/meta.json", {
            "title": "雾里的小站", "chapters": list(TITLES), "created": "2026-07-19 10:00",
            "author": app.WRITER_NAMES[ACTOR], "private": False, "source": "writing_nook",
            "topic_id": TOPIC, "status": "published", "updated": OLD_UPDATED, "latest_chapter": 4,
        })
        _json(f"{book}/revisions.json", [
            {"key": "rev-ch1-0001", "chapter": 1, "version": 1, "backup": "001.v1.txt", "actor": ACTOR},
            {"key": "rev-ch3-0001", "chapter": 3, "version": 1, "backup": "003.v1.txt", "actor": ACTOR},
            {"key": "rev-ch3-0002", "chapter": 3, "version": 2, "backup": "003.v2.txt", "actor": ACTOR},
        ])
        _json(f"{book}/media_revisions.json", [
            {"key": "media-ch0-001", "chapter": 0, "backup": "backup-20261001-ab12", "actor": ACTOR},
            {"key": "media-ch2-001", "chapter": 2, "backup": None, "actor": ACTOR},
            {"key": "media-ch3-001", "chapter": 3, "backup": None, "actor": ACTOR},
        ])
        _json(f"{book}/annotations/000.json", [
            {"id": "a0a0a0a0", "anchor": "灯", "note": "第一章划线", "who": "user", "ts": OLD_UPDATED,
             "replies": []}])
        _json(f"{book}/annotations/002.json", [
            {"id": "a2a2a2a2", "anchor": "狼", "note": "", "who": "user", "ts": OLD_UPDATED,
             "replies": [{"actor": "birch", "text": "我在。", "ts": OLD_UPDATED}]}])
        _json(f"{book}/annotations/003.json", [
            {"id": "a3a3a3a3", "anchor": "雪", "note": "第四章", "who": "user", "ts": OLD_UPDATED,
             "replies": [], "notify": ["alder"]}])
        media = self.media()
        _json(f"{media}/chapters/0.json", {"banner": "banner.png", "audio": [{"src": "00.mp3", "dur": 3.0}]})
        _put(f"{media}/chapters/0/banner.png", PNG)
        _put(f"{media}/chapters/0/00.mp3", b"ID3 chapter-0 audio")
        _put(f"{media}/chapters/0/backup-20261001-ab12/banner.png", PNG + b"old")
        _json(f"{media}/chapters/2.json", {"banner": None, "audio": [{"src": "00.mp3", "dur": 5.0}]})
        _put(f"{media}/chapters/2/00.mp3", b"ID3 chapter-2 audio")
        _json(f"{media}/chapters/3.json", {"banner": "banner.webp", "audio": []})
        _put(f"{media}/chapters/3/banner.webp", WEBP)
        # 邻居书：同一选题下 birch 写的，插章全程一个字节都不能动
        other = self.book(slug=OTHER)
        for i in range(2):
            _put(f"{other}/chapters/{i:03d}.txt", f"邻居第{i + 1}章。\n")
        _json(f"{other}/meta.json", {
            "title": "邻居书", "chapters": ["邻一", "邻二"], "created": OLD_UPDATED,
            "author": app.WRITER_NAMES["birch"], "source": "writing_nook", "topic_id": TOPIC,
            "status": "published", "updated": OLD_UPDATED, "latest_chapter": 2})
        _json(f"{other}/annotations/000.json", [{"id": "b0b0b0b0", "anchor": "邻", "note": "",
                                                         "who": "user", "ts": OLD_UPDATED, "replies": []}])
        _json(f"{self.media(slug=OTHER)}/chapters/1.json", {"banner": None, "audio": [{"src": "00.mp3", "dur": 1.0}]})
        _put(f"{self.media(slug=OTHER)}/chapters/1/00.mp3", b"ID3 neighbour")
        # 导入书：插章一律 403
        _put(f"{self.book(slug=IMPORTED)}/chapters/000.txt", "导入书正文。\n")
        _json(f"{self.book(slug=IMPORTED)}/meta.json", {
            "title": IMPORTED, "chapters": ["一"], "created": OLD_UPDATED, "source": "imported"})
        _json(f"{d}/topics/{TOPIC}.json", {
            "id": TOPIC, "prompt": "旧篇", "status": "active", "created_at": OLD_UPDATED, "updated_at": OLD_UPDATED,
            "claims": {
                "alder": {"actor": "alder", "title": "雾里的小站", "book_slug": SLUG, "published_count": 4,
                          "last_publish_key": "alder-pk-0004", "status": "writing", "serial": True,
                          "cadence": "daily", "private": False},
                "birch": {"actor": "birch", "title": "邻居书", "book_slug": OTHER, "published_count": 2,
                        "last_publish_key": "birch-pk-0002", "status": "writing", "serial": True,
                        "cadence": "free", "private": False},
            }})
        _json(app.PROGRESS_FILE, {
            SLUG: {"ch": 2, "page": 3, "mode": 1, "ts": 1, "furthest": {"ch": 3, "page": 1},
                   "resume": {"ch": 2, "page": 3}, "seen": [0, 2, 3]},
            OTHER: {"ch": 1, "page": 0, "mode": 1, "ts": 1, "furthest": {"ch": 1, "page": 0},
                    "resume": {"ch": 1, "page": 0}},
        })
        _json(annotation_events.EVENTS_FILE, [
            _ae(SLUG, 0, "a0a0a0a0"), _ae(SLUG, 2, "a2a2a2a2", "annotation_replied"),
            _ae(OTHER, 0, "b0b0b0b0"), _ae(SLUG, 3, "a3a3a3a3"), _ae(OTHER, 3, "b3b3b3b3"),
        ])
        events = [{"id": "t0", "kind": "topic_created", "topic_id": TOPIC, "title": "", "at": OLD_UPDATED}]
        events += [{"id": f"pg{c}", "kind": "chapter_published", "topic_id": TOPIC, "actor": "alder",
                    "title": "雾里的小站", "chapter": c, "at": OLD_UPDATED} for c in range(1, 5)]
        events += [{"id": f"pc{c}", "kind": "chapter_published", "topic_id": TOPIC, "actor": "birch",
                    "title": "邻居书", "chapter": c, "at": OLD_UPDATED} for c in range(1, 3)]
        events += [{"id": f"{kind[8:11]}{c}", "kind": kind, "book": SLUG, "actor": ACTOR, "chapter": c,
                    "at": OLD_UPDATED}
                   for kind, chapters in (("chapter_revised", (2, 4)), ("chapter_media_updated", (1, 3, 4)))
                   for c in chapters]
        events.append({"id": "rvo2", "kind": "chapter_revised", "book": OTHER, "actor": "birch", "chapter": 2,
                       "at": OLD_UPDATED})
        _json(app.WRITING_EVENTS_FILE, events)
        os.makedirs(app.DRAFTS_DIR, exist_ok=True)

    # ---------- 工具 ----------
    def book(self, *parts, slug=SLUG):
        return os.path.join(self.tmp, "books", slug, *parts)

    def media(self, *parts, slug=SLUG):
        return os.path.join(self.tmp, "media", slug, *parts)

    def tx(self, key=KEY, *parts, slug=SLUG):
        return os.path.join(self.tmp, "insert_tx", slug, key, *parts)

    def snapshot(self):
        """数据目录（不含 insert_tx）下全部目录与文件字节。"""
        out = {}
        for dirpath, dirs, files in os.walk(self.tmp):
            rel = os.path.relpath(dirpath, self.tmp)
            if rel == ".":
                dirs[:] = [name for name in dirs if name != "insert_tx"]
            out[rel + "/"] = None
            for name in files:
                out[os.path.normpath(os.path.join(rel, name))] = _read(os.path.join(dirpath, name))
        return out

    def payload(self, k, key=KEY, title=NEW_TITLE, text=NEW_TEXT):
        return {"position": k, "chapter_title": title, "text": text, "insert_key": key}

    def insert(self, k, slug=SLUG, actor=ACTOR, **kw):
        return chapter_insert.insert_chapter(slug, actor, self.payload(k, **kw))

    def restart(self):
        """模拟进程重启：内存里的 stuck 名单清空，然后跑启动恢复（持独占门）。"""
        journal._stuck.clear()
        return insert_gate.recover_all()

    def assert_rolled_back(self, key=KEY):
        self.assertEqual(self.snapshot(), self.original)
        self.assertFalse(os.path.exists(self.tx(key)))
        self.assertFalse(journal.is_stuck(SLUG))

    def assert_untouched_neighbours(self):
        now = self.snapshot()
        for prefix in (f"books/{OTHER}", f"media/{OTHER}", f"books/{IMPORTED}", "drafts"):
            self.assertEqual(_sub(now, prefix), _sub(self.original, prefix), prefix)

    def assert_eight(self, k, result):
        """八类数据逐项断言 + 原章哈希平移不变 + 留档 = 插入前原样。"""
        orig = self.original
        s0 = lambda i: i + 1 if i >= k else i  # noqa: E731 0 基章号
        s1 = lambda c: c + 1 if c >= k + 1 else c  # noqa: E731 1 基章号
        bk, mk = f"books/{SLUG}", f"media/{SLUG}"
        if result is not None:
            self.assertEqual(result, {"ok": True, "replayed": False, "book": SLUG, "chapter": k,
                                      "title": NEW_TITLE, "chapters": 5})
        # 1. 正文 / 改章留档 / meta
        for i in range(4):
            self.assertEqual(_read(self.book("chapters", f"{s0(i):03d}.txt")), orig[f"{bk}/chapters/{i:03d}.txt"])
        for name, i in (("001.v1.txt", 1), ("003.v1.txt", 3), ("003.v2.txt", 3)):
            self.assertEqual(_read(self.book("chapters", f"{s0(i):03d}{name[3:]}")), orig[f"{bk}/chapters/{name}"])
        self.assertEqual(_read(self.book("chapters", f"{k:03d}.txt")).decode(), NEW_TEXT)
        self.assertEqual(len(os.listdir(self.book("chapters"))), 8)
        meta = app.load_json(self.book("meta.json"), {})
        self.assertEqual(meta["chapters"], TITLES[:k] + [NEW_TITLE] + TITLES[k:])
        self.assertEqual(meta["latest_chapter"], k + 1)
        self.assertNotEqual(meta["updated"], OLD_UPDATED)
        self.assertRegex(meta["updated"], r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}$")
        # 2. 批注（章号只在文件名里）
        self.assertEqual(sorted(os.listdir(self.book("annotations"))), sorted(f"{s0(i):03d}.json" for i in (0, 2, 3)))
        for i in (0, 2, 3):
            self.assertEqual(_read(self.book("annotations", f"{s0(i):03d}.json")), orig[f"{bk}/annotations/{i:03d}.json"])
        # 3. 素材：清单与章目录整体平移，字节不变且与留档同 inode（硬链接）
        moved = 0
        for key, raw in orig.items():
            if raw is None or not key.startswith(mk + "/"):
                continue
            parts = key[len(mk) + 1:].split("/")
            stem, dot, ext = parts[1].partition(".")
            parts[1] = f"{s0(int(stem))}{dot}{ext}"
            new_path = self.media(*parts)
            self.assertEqual(_read(new_path), raw, key)
            archived = self.tx(KEY, "before_media", *key[len(mk) + 1:].split("/"))
            self.assertEqual(os.stat(archived).st_ino, os.stat(new_path).st_ino, key)
            moved += 1
        self.assertEqual(moved, 8)
        self.assertEqual(sum(len(f) for _d, _s, f in os.walk(self.media())), 8)
        self.assertFalse(os.path.exists(self.media("chapters", f"{k}.json")))
        # 4. revisions.json 改 chapter + backup；media_revisions.json 只改 chapter
        revisions = app.load_json(self.book("revisions.json"), [])
        self.assertEqual([(r["chapter"], r["backup"]) for r in revisions],
                         [(s0(1), f"{s0(1):03d}.v1.txt"), (s0(3), f"{s0(3):03d}.v1.txt"), (s0(3), f"{s0(3):03d}.v2.txt")])
        media_revisions = app.load_json(self.book("media_revisions.json"), [])
        self.assertEqual([(r["chapter"], r["backup"]) for r in media_revisions],
                         [(s0(0), "backup-20261001-ab12"), (s0(2), None), (s0(3), None)])
        # 5. topic：published_count 按最终章数校准，last_publish_key 与别人的 claim 不动
        topic = app.load_json(os.path.join(self.tmp, "topics", f"{TOPIC}.json"), {})
        old_topic = json.loads(orig[f"topics/{TOPIC}.json"])
        self.assertEqual(topic["claims"]["alder"]["published_count"], 5)
        self.assertEqual(topic["claims"]["alder"]["last_publish_key"], "alder-pk-0004")
        self.assertEqual(topic["claims"]["birch"], old_topic["claims"]["birch"])
        # 6. progress：ch / resume.ch / furthest.ch / seen，页码不动；新章不进 seen；别的书不动
        progress = app.load_json(app.PROGRESS_FILE, {})
        self.assertEqual((progress[SLUG]["ch"], progress[SLUG]["resume"], progress[SLUG]["furthest"]),
                         (s0(2), {"ch": s0(2), "page": 3}, {"ch": s0(3), "page": 1}))
        self.assertEqual(progress[SLUG]["seen"], [s0(0), s0(2), s0(3)])
        self.assertNotIn(k, progress[SLUG]["seen"])
        self.assertEqual(progress[OTHER], json.loads(orig["progress.json"])[OTHER])
        # 7. annotation_events：该书 chapter 平移（0 基），event_id 与顺序不改，别的书不动
        old_events = json.loads(orig["annotation_events.json"])
        new_events = app.load_json(annotation_events.EVENTS_FILE, [])
        self.assertEqual([e["event_id"] for e in new_events], [e["event_id"] for e in old_events])
        for new, old in zip(new_events, old_events):
            self.assertEqual(new, {**old, "chapter": s0(old["chapter"]) if old["book"] == SLUG else old["chapter"]})
        # 8. writing_events：本书 published/revised/media_updated 平移（1 基），id 不改；邻居不动；末尾一条 chapter_inserted
        old_writing = json.loads(orig["writing_events.json"])
        new_writing = app.load_json(app.WRITING_EVENTS_FILE, [])
        self.assertEqual([e["id"] for e in new_writing[:-1]], [e["id"] for e in old_writing])
        for new, old in zip(new_writing, old_writing):
            mine = old.get("book") == SLUG or (old["kind"] == "chapter_published" and old["actor"] == ACTOR)
            expected = {**old, "chapter": s1(old["chapter"])} if mine and "chapter" in old else old
            self.assertEqual(new, expected)
        last = new_writing[-1]
        self.assertEqual((last["kind"], last["book"], last["chapter"], last["chapter_title"], last["actor"]),
                         ("chapter_inserted", SLUG, k + 1, NEW_TITLE, ACTOR))
        # 幂等账、留档、邻居
        records = app.load_json(self.book("inserts.json"), [])
        self.assertEqual([(r["key"], r["position"], r["title"], r["sha256"]) for r in records],
                         [(KEY, k, NEW_TITLE, hashlib.sha256(NEW_TEXT.encode()).hexdigest())])
        self.assertEqual(app.load_json(self.tx(KEY, "journal.json"), {})["phase"], "done")
        self.assertEqual(_tree(self.tx(KEY, "before_book")),
                         {key[len(bk) + 1:]: raw for key, raw in orig.items() if raw is not None and key.startswith(bk + "/")})
        self.assertFalse(journal.is_stuck(SLUG))
        self.assert_untouched_neighbours()

    def fault(self, name, exc):
        """在指定阶段注入故障：exc=RuntimeError 走进程内回滚，exc=Crash 模拟进程死掉。"""
        real_move, real_save = journal._move, app.save_json
        real_set_phase, real_replicate = journal.set_phase, chapter_insert_shift._replicate
        if name == "stage_media":  # 书已暂存好、素材暂存到一半
            def replicate(src, dst, link):
                if link:
                    raise exc(name)
                return real_replicate(src, dst, link)
            return patch.object(chapter_insert_shift, "_replicate", replicate)
        if name.startswith("move"):  # swap 阶段第 N 次目录换位之后
            limit, count = int(name[4:]), [0]

            def move(src, dst):
                real_move(src, dst)
                count[0] += 1
                if count[0] == limit:
                    raise exc(name)
            return patch.object(journal, "_move", move)
        if name == "json_progress":  # json 阶段：topic、progress 已写，另两份还没写
            def save(path, data):
                real_save(path, data)
                if path == app.PROGRESS_FILE:
                    raise exc(name)
            return patch.object(app, "save_json", save)
        if name == "verify":
            return patch.object(chapter_insert, "_verify", side_effect=exc(name))

        def set_phase(tdir, record, phase):  # 校验已过、封口前
            if phase == "done":
                raise exc(name)
            return real_set_phase(tdir, record, phase)
        return patch.object(journal, "set_phase", set_phase)


class ChapterInsertTests(InsertBase):
    def test_insert_at_first_position(self):
        self.assert_eight(0, self.insert(0))

    def test_insert_in_the_middle(self):
        self.assert_eight(2, self.insert(2))

    def test_insert_before_last_chapter(self):
        self.assert_eight(3, self.insert(3))

    def test_position_out_of_range_bad_input_and_permissions_change_nothing(self):
        with self.assertRaises(ValueError):  # 等于 n 请走 publish
            self.insert(4)
        for bad in ({"position": -1}, {"position": True}, {"insert_key": "短"}, {"text": "  "},
                    {"chapter_title": ""}):
            with self.assertRaises(ValueError):
                chapter_insert.insert_chapter(SLUG, ACTOR, {**self.payload(1), **bad})
        with self.assertRaises(PermissionError):  # 非作者
            self.insert(1, actor="birch")
        with self.assertRaises(PermissionError):  # 导入书
            self.insert(0, slug=IMPORTED)
        with self.assertRaises(LookupError):
            self.insert(0, slug="没有这本书")
        self.assertEqual(self.snapshot(), self.original)
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "insert_tx")))

    def test_three_reverse_inserts_then_replay_first_key(self):
        first = self.insert(3, key="insert-0923", title="9/23", text="九月二十三。")
        self.insert(2, key="insert-0920", title="9/20", text="九月二十。")
        self.insert(1, key="insert-0905", title="9/5", text="九月五。")
        replay = self.insert(3, key="insert-0923", title="9/23", text="九月二十三。")
        self.assertEqual(first["chapter"], 3)
        self.assertEqual(replay, {"ok": True, "replayed": True, "book": SLUG, "chapter": 5,
                                  "title": "9/23", "chapters": 7})
        meta = app.load_json(self.book("meta.json"), {})
        self.assertEqual(meta["chapters"], [TITLES[0], "9/5", TITLES[1], "9/20", TITLES[2], "9/23", TITLES[3]])
        for idx, text in ((1, "九月五。"), (3, "九月二十。"), (5, "九月二十三。")):
            self.assertEqual(_read(self.book("chapters", f"{idx:03d}.txt")).decode(), text)
        records = {r["key"]: r["position"] for r in app.load_json(self.book("inserts.json"), [])}
        self.assertEqual(records, {"insert-0923": 5, "insert-0920": 3, "insert-0905": 1})
        inserted = [(e["chapter_title"], e["chapter"]) for e in app.load_json(app.WRITING_EVENTS_FILE, [])
                    if e["kind"] == "chapter_inserted"]
        self.assertEqual(inserted, [("9/23", 6), ("9/20", 4), ("9/5", 2)])
        progress = app.load_json(app.PROGRESS_FILE, {})[SLUG]
        self.assertEqual((progress["resume"]["ch"], progress["furthest"]["ch"]), (4, 6))
        self.assertEqual(progress["seen"], [0, 4, 6])  # 三个新章（1/3/5）一个都不在 seen 里
        topic = app.load_json(os.path.join(self.tmp, "topics", f"{TOPIC}.json"), {})
        self.assertEqual(topic["claims"]["alder"]["published_count"], 7)
        with self.assertRaises(chapter_revision.KeyConflict):  # 同 key 不同内容
            self.insert(3, key="insert-0923", title="9/23", text="改过的正文。")
        self.assertEqual(len(app.load_json(self.book("meta.json"), {})["chapters"]), 7)

    def test_legacy_progress_gets_exact_seen_at_insert(self):
        """老记录没有 seen：插章事务里按插章前的旧口径生成 0..旧 furthest 再平移，新章不在里面（复核）。"""
        legacy = {"ch": 2, "page": 3, "mode": 1, "ts": 1, "furthest": {"ch": 3, "page": 1},
                  "resume": {"ch": 2, "page": 3}}
        app.save_json(app.PROGRESS_FILE, {SLUG: dict(legacy)})
        self.insert(1)
        record = app.load_json(app.PROGRESS_FILE, {})[SLUG]
        self.assertEqual(record["seen"], [0, 2, 3, 4])  # 旧 0..3 平移后；新章 1 不在
        self.assertEqual((record["ch"], record["resume"]["ch"], record["furthest"]["ch"]), (3, 3, 4))
        progress_state.record_progress({"slug": SLUG, "ch": 4, "page": 0, "mode": 1})  # 打开别的章
        self.assertEqual(app.load_json(app.PROGRESS_FILE, {})[SLUG]["seen"], [0, 2, 3, 4])
        self.assertNotIn(1, progress_state.load_progress()[SLUG]["seen"])
        progress_state.record_progress({"slug": SLUG, "ch": 1, "page": 0, "mode": 1})  # 真打开新章才算
        self.assertEqual(app.load_json(app.PROGRESS_FILE, {})[SLUG]["seen"], [0, 1, 2, 3, 4])

    def test_legacy_seen_migration_rolls_back_and_respects_cap(self):
        legacy = {"ch": 2, "page": 3, "mode": 1, "ts": 1, "furthest": {"ch": 3, "page": 1},
                  "resume": {"ch": 2, "page": 3}}
        app.save_json(app.PROGRESS_FILE, {SLUG: dict(legacy)})
        self.original = self.snapshot()
        with self.fault("json_progress", RuntimeError), self.assertRaises(chapter_insert.InsertFailed):
            self.insert(1)  # progress 已写出迁移后的 seen，随后失败
        self.assert_rolled_back()
        self.assertNotIn("seen", app.load_json(app.PROGRESS_FILE, {})[SLUG])  # 原字节回来，没有留下迁移痕迹
        huge = dict(legacy, furthest={"ch": 10 ** 9, "page": 0})
        app.save_json(app.PROGRESS_FILE, {SLUG: huge})
        self.insert(1, key="insert-cap-01")
        seen = app.load_json(app.PROGRESS_FILE, {})[SLUG]["seen"]
        self.assertEqual(len(seen), progress_state.SEEN_LIMIT)
        self.assertNotIn(1, seen)
        self.assertEqual(seen[:3], [0, 2, 3])

    def test_insert_key_is_scoped_to_one_book(self):
        mine = self.insert(1)
        other = self.insert(1, slug=OTHER, actor="birch")  # 同一个 key，别的书照插不误
        self.assertEqual((mine["replayed"], other["replayed"]), (False, False))
        self.assertEqual(self.insert(1)["replayed"], True)  # 同书同 key 重放仍幂等
        self.assertEqual(self.insert(1, slug=OTHER, actor="birch")["replayed"], True)
        for slug in (SLUG, OTHER):
            self.assertEqual(app.load_json(self.tx(KEY, "journal.json", slug=slug), {})["phase"], "done")
            records = app.load_json(self.book("inserts.json", slug=slug), [])
            self.assertEqual([(r["key"], r["position"]) for r in records], [(KEY, 1)])
        self.assertEqual(app.load_json(self.book("meta.json", slug=OTHER), {})["chapters"], ["邻一", NEW_TITLE, "邻二"])
        self.assertEqual(len(app.load_json(self.book("meta.json"), {})["chapters"]), 5)
        inserted = [e for e in app.load_json(app.WRITING_EVENTS_FILE, []) if e["kind"] == "chapter_inserted"]
        self.assertEqual(sorted(e["book"] for e in inserted), sorted([SLUG, OTHER]))
        self.assertEqual(len({e["id"] for e in inserted}), 2)
        with self.assertRaises(chapter_revision.KeyConflict):  # 同书同 key 换内容仍 409
            self.insert(1, slug=OTHER, actor="birch", text="换了正文")

    def test_queued_insert_position_follows_the_insert_committed_while_it_waited(self):
        paused, go, box = threading.Event(), threading.Event(), {}
        real_verify = chapter_insert._verify

        def verify(p, tdir):
            if p.key == "insert-a-0001":
                paused.set()
                go.wait(10)
            return real_verify(p, tdir)

        def run(name, **kw):
            try:
                box[name] = self.insert(3, **kw)
            except Exception as exc:
                box[name] = exc

        with patch.object(chapter_insert, "_verify", verify):
            first = threading.Thread(target=run, args=("a",), kwargs={"key": "insert-a-0001", "title": "A"})
            first.start()
            self.assertTrue(paused.wait(10))
            # B 和 A 一样照原编号说「插在原第 4 章前」；B 进门早于 A 提交，拿到门后应换算成 4
            second = threading.Thread(target=run, args=("b",), kwargs={"key": "insert-b-0001", "title": "B"})
            second.start()
            time.sleep(0.2)
            self.assertTrue(second.is_alive())  # B 在等独占门
            go.set()
            first.join(10)
            second.join(10)
        self.assertEqual((box["a"]["chapter"], box["b"]["chapter"]), (3, 4))
        self.assertEqual(app.load_json(self.book("meta.json"), {})["chapters"], TITLES[:3] + ["A", "B"] + TITLES[3:])
        replay = self.insert(3, key="insert-b-0001", title="B")  # 重放按原请求比对，返回现位置
        self.assertEqual((replay["replayed"], replay["chapter"]), (True, 4))

    def test_every_phase_failure_rolls_back_in_process(self):
        for name in FAULTS:
            with self.subTest(name):
                with self.fault(name, RuntimeError), self.assertRaises(chapter_insert.InsertFailed):
                    self.insert(1)
                self.assert_rolled_back()
        self.assert_eight(1, self.insert(1))  # 回滚干净后同 key 重试照常成功

    def test_every_phase_crash_recovers_on_restart(self):
        for name in FAULTS:
            with self.subTest(name):
                with self.fault(name, Crash), self.assertRaises(Crash):
                    self.insert(1)
                if name != "stage_media":  # 暂存阶段还没动正式数据，其余阶段现场已经半截
                    self.assertNotEqual(self.snapshot(), self.original)
                self.assertEqual(self.restart(), {f"{SLUG}/{KEY}": "rolled_back"})
                self.assert_rolled_back()
                self.assertEqual(self.restart(), {})  # 恢复幂等：再跑一遍什么都不做
        self.assert_eight(1, self.insert(1))

    def test_recovery_only_discards_journal_less_dirs_it_recognises(self):
        bare = self.tx("insert-bare-01")  # journal 落盘前就死了：最多只有 orig/
        _put(os.path.join(bare, "orig", "progress.json"), b"{}")
        odd = self.tx("insert-odd-001")  # 不认识的样子（比如旧版平铺布局里的留档）：一个字节不动
        _put(os.path.join(odd, "meta.json"), b"{}")
        self.assertEqual(self.restart(), {f"{SLUG}/insert-bare-01": "rolled_back",
                                          f"{SLUG}/insert-odd-001": "skipped: unknown layout"})
        self.assertFalse(os.path.exists(bare))
        self.assertEqual(_read(os.path.join(odd, "meta.json")), b"{}")
        self.assertEqual(self.snapshot(), self.original)
        self.assertFalse(journal.is_stuck(SLUG))

    def test_crash_after_done_is_kept_on_restart(self):
        real = journal.set_phase

        def set_phase(tdir, record, phase):
            real(tdir, record, phase)
            if phase == "done":
                raise Crash("after done")

        with patch.object(journal, "set_phase", set_phase), self.assertRaises(Crash):
            self.insert(2)
        self.assertEqual(self.restart(), {})
        self.assert_eight(2, None)


class ChapterInsertConcurrencyTests(InsertBase):
    def _parallel(self, *calls):
        barrier, results, errors = threading.Barrier(len(calls)), [None] * len(calls), []

        def run(i, fn):
            barrier.wait()
            try:
                results[i] = fn()
            except Exception as exc:  # 线程里的异常要带回主线程
                errors.append(exc)

        threads = [threading.Thread(target=run, args=(i, fn)) for i, fn in enumerate(calls)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(30)
        self.assertEqual(errors, [])
        return results

    def test_same_key_concurrent_inserts_once(self):
        results = self._parallel(lambda: self.insert(2), lambda: self.insert(2))
        self.assertEqual(sorted(r["replayed"] for r in results), [False, True])
        self.assertEqual({r["chapter"] for r in results}, {2})
        self.assert_eight(2, None)

    def test_different_books_concurrent_inserts_do_not_clobber(self):
        a, b = self._parallel(lambda: self.insert(2, key="insert-mine-01"),
                              lambda: self.insert(1, slug=OTHER, actor="birch", key="insert-other-1"))
        self.assertEqual((a["chapters"], b["chapters"]), (5, 3))
        self.assertEqual(app.load_json(self.book("meta.json", slug=OTHER), {})["chapters"], ["邻一", NEW_TITLE, "邻二"])
        self.assertEqual(_read(self.book("chapters", "002.txt", slug=OTHER)), self.original[f"books/{OTHER}/chapters/001.txt"])
        progress = app.load_json(app.PROGRESS_FILE, {})
        self.assertEqual((progress[SLUG]["ch"], progress[OTHER]["ch"]), (3, 2))
        topic = app.load_json(os.path.join(self.tmp, "topics", f"{TOPIC}.json"), {})
        self.assertEqual((topic["claims"]["alder"]["published_count"], topic["claims"]["birch"]["published_count"]), (5, 3))
        published = {(e["actor"], e["id"]): e["chapter"] for e in app.load_json(app.WRITING_EVENTS_FILE, [])
                     if e["kind"] == "chapter_published"}
        self.assertEqual(published, {("alder", "pg1"): 1, ("alder", "pg2"): 2, ("alder", "pg3"): 4,
                                     ("alder", "pg4"): 5, ("birch", "pc1"): 1, ("birch", "pc2"): 3})
        for key, slug in (("insert-mine-01", SLUG), ("insert-other-1", OTHER)):
            self.assertEqual(app.load_json(self.tx(key, "journal.json", slug=slug), {})["phase"], "done")
        self.assertTrue(os.path.isfile(self.media("chapters", "2", "00.mp3", slug=OTHER)))

    def test_progress_and_annotation_writes_during_insert_are_not_lost(self):
        workers, alive, errors = [], [], []
        real_swap = journal.swap

        def guarded(fn):
            def run():
                try:
                    fn()
                except Exception as exc:
                    errors.append(exc)
            return run

        writes = (
            lambda: progress_state.record_progress({"slug": SLUG, "ch": 1, "page": 7, "mode": 1}),
            # 第 2 章原来没有批注文件：不锁 0..n 的话，这条会写进即将被换下去的旧目录而丢掉
            lambda: annotations.add_annotation(SLUG, 1, {"anchor": "毯子", "note": "插章时新写的", "notify": ["alder"]}),
            lambda: annotations.reply_annotation("birch", SLUG, 0, "a0a0a0a0", "插章时回的话"),
        )

        def paused_swap(tdir, record):  # 暂存已就绪、还没换位：此刻放写手进来
            for fn in writes:
                thread = threading.Thread(target=guarded(fn))
                thread.start()
                workers.append(thread)
            time.sleep(0.3)
            alive.extend(thread.is_alive() for thread in workers)
            return real_swap(tdir, record)

        with patch.object(journal, "swap", paused_swap):
            result = self.insert(2)
        for thread in workers:
            thread.join(10)
        self.assertEqual(errors, [])
        self.assertEqual(alive, [True, True, True])  # 三个写手都卡在插章事务的锁上
        self.assertEqual(result["chapters"], 5)
        progress = app.load_json(app.PROGRESS_FILE, {})[SLUG]
        self.assertEqual((progress["resume"], progress["furthest"]), ({"ch": 1, "page": 7}, {"ch": 4, "page": 1}))
        self.assertEqual(progress["seen"], [0, 1, 3, 4])  # 先平移 [0,2,3]→[0,3,4]，再并进排队写入的第 1 章
        added = app.load_json(self.book("annotations", "001.json"), [])
        self.assertEqual([item["note"] for item in added], ["插章时新写的"])
        first = app.load_json(self.book("annotations", "000.json"), [])[0]
        self.assertEqual([(r["actor"], r["text"]) for r in first["replies"]], [("birch", "插章时回的话")])
        events = [(e["kind"], e["chapter"]) for e in app.load_json(annotation_events.EVENTS_FILE, []) if e["book"] == SLUG]
        self.assertEqual(events[:3], [("annotation_created", 0), ("annotation_replied", 3), ("annotation_created", 4)])
        self.assertEqual(sorted(events[3:]), [("annotation_created", 1), ("annotation_replied", 0)])  # 两个写手先后不定
        self.assertNotIn("001.json", os.listdir(self.tx(KEY, "before_book", "annotations")))  # 留档仍是原样


if __name__ == "__main__":
    unittest.main()
