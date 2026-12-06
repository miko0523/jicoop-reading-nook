# 作者归属持久化为成员 id（meta.author_id）+ 成员改名 / 移除 + 旧书推断 + 回填工具。
# 起服务的用例都是沙盒子进程（tests/live_app.py），同一个数据目录换配置重启，模拟改配置。
import hashlib
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from urllib.parse import quote

from live_app import APP_DIR, LiveApp

_spec = importlib.util.spec_from_file_location("members_for_author_test", os.path.join(APP_DIR, "members.py"))
members = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(members)

TOOL = os.path.join(APP_DIR, "..", "tools", "backfill_author_ids.py")
PASS = "author-test-passcode-123"
TOK_A, TOK_B = "tok-author-test-alpha-0001", "tok-author-test-beta-0002"


def config(agents, **extra):
    """主人 + 给定成员；token 只给还在表里的成员（移除的成员没有 token）。"""
    tokens = {"robin": TOK_A, "wren": TOK_B}
    ids = [a["id"] for a in agents]
    return {"passcode": PASS, "members": {"owner": {"name": "读者甲"}, "agents": agents},
            "writer_tokens": {k: v for k, v in tokens.items() if k in ids}, **extra}


ROBIN = {"id": "robin", "name": "知更"}
WREN = {"id": "wren", "name": "鹪鹩"}


class ResolveAuthorTests(unittest.TestCase):
    names = {"robin": "知更", "wren": "鹪鹩"}

    def test_rules(self):
        r = lambda meta, owner="读者甲": members.resolve_author(meta, self.names, owner)  # noqa: E731
        self.assertEqual(r({"author_id": "robin", "author": "鹪鹩"}), ("robin", "id"), "id 优先于名字")
        self.assertEqual(r({"author_id": "gone"}), ("gone", "id"), "已移出成员的 id 原样返回")
        self.assertEqual(r({"author_id": "Bad Id", "author": "知更"}), (None, "bad_id"), "畸形 id 不回落到名字")
        self.assertEqual(r({"author": "知更"}), ("robin", "name"))
        self.assertEqual(r({"author": "改名前"}), (None, "unmatched"))
        self.assertEqual(r({"author": "读者甲"}), (None, "unmatched"), "主人不经机器口写书")
        self.assertEqual(r({"author": "知更"}, owner="知更"), (None, "ambiguous"), "与主人同名即歧义")
        self.assertEqual(members.resolve_author({"author": "同"}, {"a": "同", "b": "同"}), (None, "ambiguous"))
        self.assertEqual(r({}), (None, "missing"))
        self.assertEqual(r(None), (None, "missing"))

    def test_init_names_limit_matches(self):
        """给了 init_names：只有 init 身份与当时的名字能推断；之后出现的名字只判歧义。"""
        def r(meta, names, history, init, owner_init=("读者甲",)):
            return members.resolve_author(meta, names, "读者甲", history=history, owner_history=("读者甲",),
                                          init_names=init, owner_init_names=owner_init)
        names = {"robin": "知更鸟", "lark": "夜枭"}
        history = {"robin": ("知更", "知更鸟"), "lark": ("夜枭",)}
        init = {"robin": "知更"}
        self.assertEqual(r({"author": "知更"}, names, history, init), ("robin", "name"), "init 名仍可推断")
        self.assertEqual(r({"author": "知更鸟"}, names, history, init), (None, "later_name"))
        self.assertEqual(r({"author": "夜枭"}, names, history, init), (None, "later_name"), "新成员不认")
        self.assertEqual(r({"author": "无人"}, names, history, init), (None, "unmatched"))
        clash = {"robin": ("知更",), "lark": ("夜枭", "知更")}
        self.assertEqual(r({"author": "知更"}, names, clash, init), (None, "ambiguous"), "别人后来用过也算歧义")
        self.assertEqual(r({"author": "读者甲"}, names, history, init), (None, "unmatched"))


class _Live(unittest.TestCase):
    def setUp(self):
        self.app = LiveApp()
        self.addCleanup(self.app.close)

    def start(self, agents, **extra):
        self.app.start(config(agents, **extra))
        self.app.login(PASS)

    def new_book(self, token, title, key):
        status, got = self.app.json("POST", "/api/writer/books", {
            "start_key": key, "prompt": "", "title": title, "cadence": "free", "serial": True, "private": False,
        }, token=token)
        self.assertIn(status, (200, 201), got)
        return got["claim"]["book_slug"], got["topic"]["id"]

    def publish(self, token, topic_id, key, text="正文第一段。"):
        return self.app.json("POST", f"/api/writer/topics/{topic_id}/publish",
                             {"publish_key": key, "chapter_title": f"章-{key}", "text": text}, token=token)

    def revise(self, token, slug, key):
        return self.app.json("POST", f"/api/writer/books/{quote(slug)}/chapters/0/revise",
                             {"revision_key": key, "text": f"改过的正文 {key}"}, token=token)

    def media(self, token, slug, key):
        return self.app.json("POST", f"/api/writer/books/{quote(slug)}/chapters/0/media",
                             {"media_key": key, "remove_banner": True}, token=token)

    def insert(self, token, slug, key):
        return self.app.json("POST", f"/api/writer/books/{quote(slug)}/chapters/insert",
                             {"insert_key": key, "position": 0, "chapter_title": "插章", "text": "插进来的"},
                             token=token)

    def meta(self, slug):
        with open(os.path.join(self.app.data, "books", slug, "meta.json"), encoding="utf-8") as f:
            return json.load(f)

    def write_legacy_book(self, slug, author, chapters=1):
        book = os.path.join(self.app.data, "books", slug)
        os.makedirs(os.path.join(book, "chapters"))
        os.makedirs(os.path.join(book, "annotations"))
        for i in range(chapters):
            with open(os.path.join(book, "chapters", f"{i:03d}.txt"), "w", encoding="utf-8") as f:
                f.write(f"旧书第 {i} 章。")
        with open(os.path.join(book, "meta.json"), "w", encoding="utf-8") as f:
            json.dump({"title": slug, "chapters": [f"第{i + 1}章" for i in range(chapters)], "author": author,
                       "source": "writing_nook", "status": "published"}, f, ensure_ascii=False)


class OwnershipTests(_Live):
    def test_new_book_records_author_id_and_member_cannot_touch_anothers_book(self):
        self.start([ROBIN, WREN])
        slug, topic = self.new_book(TOK_A, "知更的书", "author-test-a1")
        status, got = self.publish(TOK_A, topic, "pub-a-0001")
        self.assertEqual(status, 200, got)
        self.assertEqual(self.meta(slug)["author_id"], "robin")
        # B（鹪鹩）对 A 的书：改章 / 素材 / 插章一律 403，文件不变
        before = self.meta(slug)
        for name, call in (("revise", self.revise), ("media", self.media), ("insert", self.insert)):
            with self.subTest(op=name):
                status, got = call(TOK_B, slug, f"{name}-by-b-01")
                self.assertEqual(status, 403, got)
                self.assertEqual(got, {"error": "forbidden"})
        self.assertEqual(self.meta(slug), before)
        # A 自己可以
        self.assertEqual(self.revise(TOK_A, slug, "revise-by-a-1")[0], 200)
        self.assertEqual(self.media(TOK_A, slug, "media-by-a-01")[0], 200)

    def test_rename_keeps_ownership_and_shelf_shows_new_name(self):
        self.start([ROBIN, WREN])
        slug, topic = self.new_book(TOK_A, "改名测试", "author-test-r1")
        self.assertEqual(self.publish(TOK_A, topic, "pub-r-0001")[0], 200)
        self.write_legacy_book("旧书-无id", "鹪鹩")
        self.app.start(config([{"id": "robin", "name": "知更鸟（新名）"}, WREN]))
        self.app.login(PASS)
        self.assertEqual(self.revise(TOK_A, slug, "revise-after-rename")[0], 200, "改名后仍能改自己的书")
        status, got = self.publish(TOK_A, topic, "pub-r-0002")
        self.assertEqual(status, 200, got)
        self.assertEqual(got["chapter"], 2, "改名后仍能发布自己书的新章")
        self.assertEqual(self.media(TOK_B, slug, "media-b-after-rename")[0], 403)
        shelf = {b["slug"]: b for b in self.app.json("GET", "/api/books")[1]}
        self.assertEqual(shelf[slug]["author"], "知更鸟（新名）", "书架显示当前成员表的名字")
        self.assertEqual(shelf[slug]["author_id"], "robin")
        self.assertEqual(shelf["旧书-无id"]["author"], "鹪鹩", "没有 id 的旧书显示存的名字")

    def test_unresolvable_legacy_book_refuses_modification_but_reads(self):
        self.write_legacy_book("改过名的旧书", "知更旧名")
        self.write_legacy_book("与主人同名的旧书", "知更")
        cfg = config([ROBIN, WREN])
        cfg["members"]["owner"]["name"] = "知更"  # 主人与成员同名 → 歧义
        self.app.start(cfg)
        self.app.login(PASS)
        for slug in ("改过名的旧书", "与主人同名的旧书"):
            with self.subTest(slug=slug):
                before = self.meta(slug)
                for name, call in (("revise", self.revise), ("media", self.media), ("insert", self.insert)):
                    status, got = call(TOK_A, slug, f"{name}-unres-01")
                    self.assertEqual(status, 403, (name, got))
                    self.assertEqual(got["error"], "author_unresolved")
                    self.assertIn("backfill_author_ids", got["message"])
                self.assertEqual(self.meta(slug), before)
                self.assertEqual(self.app.req("GET", f"/api/chapter/{quote(slug)}/0")[0], 200, "读不受影响")

    def test_legacy_book_inferred_by_unique_name_and_id_added_on_publish(self):
        self.start([ROBIN, WREN])
        slug, topic = self.new_book(TOK_A, "旧书推断", "author-test-l1")
        self.assertEqual(self.publish(TOK_A, topic, "pub-l-0001")[0], 200)
        meta = self.meta(slug)
        del meta["author_id"]  # 模拟升级前写的旧书
        with open(os.path.join(self.app.data, "books", slug, "meta.json"), "w", encoding="utf-8") as f:
            json.dump(meta, f, ensure_ascii=False)
        self.assertEqual(self.revise(TOK_B, slug, "revise-legacy-b")[0], 403)
        self.assertEqual(self.revise(TOK_A, slug, "revise-legacy-a")[0], 200, "显示名唯一匹配 → 推断为 A")
        self.assertNotIn("author_id", self.meta(slug), "改章不顺带改写 meta")
        self.assertEqual(self.publish(TOK_A, topic, "pub-l-0002")[0], 200)
        self.assertEqual(self.meta(slug)["author_id"], "robin", "本人续章时顺带补上 id")


def _tree_digest(root):
    out = {}
    for dirpath, _dirs, files in os.walk(root):
        for name in files:
            path = os.path.join(dirpath, name)
            with open(path, "rb") as f:
                out[os.path.relpath(path, root)] = hashlib.sha256(f.read()).hexdigest()
    return out


class RemovedMemberTests(_Live):
    def test_removed_member_data_untouched_and_topic_status_not_regressed(self):
        self.start([ROBIN, WREN])
        # 主人发一个选题，B 认领并写完（非连载 → completed），A 认领但还没写
        status, topic = self.app.json("POST", "/api/topics", {"prompt": "一起写一个故事"})
        self.assertEqual(status, 201, topic)
        tid = topic["id"]
        claim_b = {"title": "鹪鹩的回应", "cadence": "free", "serial": False, "private": False}
        self.assertEqual(self.app.json("POST", f"/api/writer/topics/{tid}/claim", claim_b, token=TOK_B)[0], 200)
        status, got = self.app.json("POST", f"/api/writer/topics/{tid}/publish",
                                    {"publish_key": "pub-b-0001", "chapter_title": "一", "text": "鹪鹩写的。"},
                                    token=TOK_B)
        self.assertEqual(status, 200, got)
        b_slug = got["claim"]["book_slug"]
        claim_a = {"title": "知更的回应", "cadence": "free", "serial": False, "private": False}
        self.assertEqual(self.app.json("POST", f"/api/writer/topics/{tid}/claim", claim_a, token=TOK_A)[0], 200)
        # B 的自主开书 + 主人在 B 的书上写批注、B 回复
        own_slug, own_topic = self.new_book(TOK_B, "鹪鹩自己的书", "author-test-b1")
        self.assertEqual(self.publish(TOK_B, own_topic, "pub-b-own-1")[0], 200)
        url = f"/api/annotations/{quote(own_slug)}/0"
        self.assertEqual(self.app.req("POST", url, {"anchor": "正文", "note": "写得好", "notify": ["wren"]})[0], 200)
        anno_id = self.app.json("GET", url)[1][0]["id"]
        status, _ = self.app.json("POST", f"/api/agent/annotations/{quote(own_slug)}/0/{anno_id}/reply",
                                  {"text": "谢谢"}, token=TOK_B)
        self.assertEqual(status, 200)

        topic_path = os.path.join(self.app.data, "topics", f"{tid}.json")
        with open(topic_path, encoding="utf-8") as f:
            b_claim_before = json.load(f)["claims"]["wren"]
        books_before = {s: _tree_digest(os.path.join(self.app.data, "books", s)) for s in (b_slug, own_slug)}
        other_topics_before = {
            name: _tree_digest(os.path.join(self.app.data, "topics"))[name]
            for name in os.listdir(os.path.join(self.app.data, "topics")) if name != f"{tid}.json"
        }

        # 换一份把 B 移出成员表的配置重启
        self.app.start(config([ROBIN]))
        self.app.login(PASS)
        for path in ("/", "/v2/", "/api/books", "/api/topics", "/api/members", "/api/pending", "/api/reader/unread",
                     f"/api/annotations/{quote(own_slug)}", url, f"/api/annotations/{quote(own_slug)}/prefs",
                     f"/api/chapter/{quote(own_slug)}/0", f"/read/{quote(own_slug)}/0"):
            with self.subTest(path=path):
                self.assertLess(self.app.req("GET", path)[0], 400, path)
        shelf = {b["slug"]: b for b in self.app.json("GET", "/api/books")[1]}
        self.assertEqual(shelf[own_slug]["author"], "鹪鹩", "移出成员的书显示存下来的名字")
        prefs = self.app.json("GET", f"/api/annotations/{quote(own_slug)}/prefs")[1]
        self.assertEqual(prefs["default_notify"], [], "已移出的成员不再进默认通知（读的是上次的 [wren]，已不合法）")
        public = {t["id"]: t for t in self.app.json("GET", "/api/topics")[1]}
        self.assertIn("wren", public[tid]["claims"], "旧认领仍显示")
        self.assertEqual(self.app.json("GET", url)[1][0]["replies"][0]["actor"], "wren", "旧回复原样")
        # 移出的成员 token 已失效，任何人都不能以他身份改
        self.assertEqual(self.revise(TOK_B, own_slug, "revise-gone-01")[0], 401)
        self.assertEqual(self.revise(TOK_A, own_slug, "revise-other-1")[0], 403)
        # A 写完这一题：B 的旧认领原样保留，选题 fulfilled（不因认领数 ≠ 成员数回退）
        status, got = self.app.json("POST", f"/api/writer/topics/{tid}/publish",
                                    {"publish_key": "pub-a-0001", "chapter_title": "一", "text": "知更写的。"},
                                    token=TOK_A)
        self.assertEqual(status, 200, got)
        with open(topic_path, encoding="utf-8") as f:
            saved = json.load(f)
        self.assertEqual(saved["claims"]["wren"], b_claim_before, "移出成员的认领字节级等价保留")
        self.assertEqual(saved["status"], "fulfilled")
        books_after = {s: _tree_digest(os.path.join(self.app.data, "books", s)) for s in (b_slug, own_slug)}
        self.assertEqual(books_after, books_before, "移出成员的书、章节、批注、素材文件一个字节都不变")
        topics_after = _tree_digest(os.path.join(self.app.data, "topics"))
        for name, digest in other_topics_before.items():
            self.assertEqual(topics_after[name], digest, f"{name} 不被改写")


class TopicStatusUnitTests(unittest.TestCase):
    """_topic_status 的口径：只看在任成员——在任成员都认领了且都完结才 fulfilled；
    已移出成员的认领（完结与否）不参与；只有已移出成员认领过 → open（可认领）。"""

    def test_rule(self):
        tmp = tempfile.mkdtemp(prefix="rn-topic-status-")
        self.addCleanup(shutil.rmtree, tmp, True)
        for name in os.listdir(APP_DIR):
            if name.endswith(".py"):
                shutil.copy(os.path.join(APP_DIR, name), os.path.join(tmp, name))
        with open(os.path.join(tmp, "config.json"), "w", encoding="utf-8") as f:
            json.dump({**config([ROBIN]), "data_dir": os.path.join(tmp, "data")}, f, ensure_ascii=False)
        probe = (
            "import json, app\n"
            "done = {'status': 'completed'}\n"
            "print(json.dumps([\n"
            "  app._topic_status({'robin': done, 'gone': done}),\n"
            "  app._topic_status({'robin': done, 'gone': {'status': 'writing'}}),\n"
            "  app._topic_status({'gone': done}),\n"
            "  app._topic_status({}),\n"
            "  app._topic_status({}, empty='active'),\n"
            "  sorted(app._normalize_topic({'claims': {'gone': done, 'robin': done, 'Bad Key': done}})['claims']),\n"
            "]))\n"
        )
        r = subprocess.run([sys.executable, "-c", probe], cwd=tmp, capture_output=True, text=True, timeout=10)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout),
                         ["fulfilled", "fulfilled", "open", "open", "active", ["gone", "robin"]])


class BackfillToolTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="rn-backfill-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.data = os.path.join(self.tmp, "data")
        self.cfg = os.path.join(self.tmp, "config.json")
        with open(self.cfg, "w", encoding="utf-8") as f:
            json.dump({**config([ROBIN, WREN]), "data_dir": self.data}, f, ensure_ascii=False)
        self.books = {
            "a-book": {"title": "A", "chapters": ["1"], "author": "知更", "source": "writing_nook"},
            "b-book": {"title": "B", "chapters": ["1"], "author": "鹪鹩", "source": "writing_nook", "x": [1, "字"]},
            "has-id": {"title": "C", "chapters": ["1"], "author": "随便", "author_id": "wren", "source": "writing_nook"},
            "renamed": {"title": "D", "chapters": ["1"], "author": "知更旧名", "source": "writing_nook"},
            "imported": {"title": "E", "chapters": ["1"], "author": "知更", "source": "imported"},
        }
        for slug, meta in self.books.items():
            os.makedirs(os.path.join(self.data, "books", slug))
            with open(os.path.join(self.data, "books", slug, "meta.json"), "w", encoding="utf-8") as f:
                json.dump(meta, f, ensure_ascii=False)

    def run_tool(self, *args):
        r = subprocess.run([sys.executable, TOOL, "--config", self.cfg, *args], capture_output=True, text=True,
                           timeout=20)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout

    def read(self, slug):
        with open(os.path.join(self.data, "books", slug, "meta.json"), encoding="utf-8") as f:
            return json.load(f)

    def test_dry_run_writes_nothing_and_apply_is_idempotent(self):
        before = _tree_digest(self.data)
        out = self.run_tool()
        self.assertIn("dry-run", out)
        self.assertIn("将写入  a-book  author_id=robin", out)
        self.assertIn("将写入  b-book  author_id=wren", out)
        self.assertIn("推断不出  renamed  原因=unmatched", out)
        self.assertNotIn("imported", out)
        self.assertNotIn("has-id", out.split("可补")[1])
        self.assertEqual(_tree_digest(self.data), before, "dry-run 一个字节都不写")

        out = self.run_tool("--apply")
        self.assertIn("本次写入 2 本", out)
        self.assertEqual(self.read("a-book"), {**self.books["a-book"], "author_id": "robin"})
        self.assertEqual(self.read("b-book"), {**self.books["b-book"], "author_id": "wren"}, "只加一个键，其余原样")
        for slug in ("has-id", "renamed", "imported"):
            self.assertEqual(self.read(slug), self.books[slug], slug)
        after_first = _tree_digest(self.data)
        out = self.run_tool("--apply")
        self.assertIn("可补：0 本", out)
        self.assertIn("本次写入 0 本", out)
        self.assertEqual(_tree_digest(self.data), after_first, "第二次 apply 不改任何文件")
        self.assertEqual(sorted(os.listdir(os.path.join(self.data, "books", "a-book"))), ["meta.json"], "不留临时文件")


if __name__ == "__main__":
    unittest.main()
