# 成员登记册（data_dir/member_registry.json）：初始化/更新/原子写/读坏拒绝启动；
# id 不重分配（移出后再出现要显式 reinstated）；主人 id 与成员 id 互不借用；
# 回填先于改名/移除（有未回填旧书拒绝启动，回填后可启动）；历史名字参与推断（跨身份重名一律不明）；
# 启动被拒时登记册一个字节不变；回填工具 --map；归属不变量（推断只认登记册 init 时的身份与名字）。
import hashlib
import importlib.util
import json
import os
import subprocess
import sys
import unittest
from urllib.parse import quote

from live_app import APP_DIR, LiveApp

_spec = importlib.util.spec_from_file_location("members_for_registry_test", os.path.join(APP_DIR, "members.py"))
members = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(members)

REG = "member_registry.json"
PASS = "registry-test-passcode-1"
TOKENS = {"robin": "tok-registry-robin-0001", "wren": "tok-registry-wren-00002", "lark": "tok-registry-lark-00003"}
TOOL = os.path.join(APP_DIR, "..", "tools", "backfill_author_ids.py")


def cfg(agents, owner=None, reinstated=None, **extra):
    m = {"owner": owner or {"name": "读者甲"}, "agents": agents}
    if reinstated is not None:
        m["reinstated"] = reinstated
    ids = [a["id"] for a in agents]
    return {"passcode": PASS, "members": m, "writer_tokens": {k: v for k, v in TOKENS.items() if k in ids}, **extra}


def A(agent_id, name):
    return {"id": agent_id, "name": name}


class _Base(unittest.TestCase):
    def setUp(self):
        self.app = LiveApp()
        self.addCleanup(self.app.close)

    @property
    def reg_path(self):
        return os.path.join(self.app.data, REG)

    def reg(self):
        with open(self.reg_path, encoding="utf-8") as f:
            return json.load(f)

    def reg_bytes(self):
        if not os.path.exists(self.reg_path):
            return None
        with open(self.reg_path, "rb") as f:
            return hashlib.sha256(f.read()).hexdigest()

    def start(self, config):
        self.app.start(config)
        self.app.login(PASS)

    def refused(self, config, *needles):
        before = self.reg_bytes()
        with self.assertRaises(RuntimeError) as ctx:
            self.app.start(config)
        err = str(ctx.exception)
        self.assertIn("拒绝启动", err)
        for needle in needles:
            self.assertIn(needle, err)
        self.assertEqual(self.reg_bytes(), before, "启动被拒：登记册一个字节都不变（不存在的仍不存在）")
        return err

    def legacy_book(self, slug, author):
        book = os.path.join(self.app.data, "books", slug)
        os.makedirs(os.path.join(book, "chapters"))
        os.makedirs(os.path.join(book, "annotations"))
        with open(os.path.join(book, "chapters", "000.txt"), "w", encoding="utf-8") as f:
            f.write("旧书正文。")
        with open(os.path.join(book, "meta.json"), "w", encoding="utf-8") as f:
            json.dump({"title": slug, "chapters": ["一"], "author": author, "source": "writing_nook",
                       "status": "published"}, f, ensure_ascii=False)

    def meta(self, slug):
        with open(os.path.join(self.app.data, "books", slug, "meta.json"), encoding="utf-8") as f:
            return json.load(f)

    def revise(self, actor, slug, key):
        return self.app.json("POST", f"/api/writer/books/{quote(slug)}/chapters/0/revise",
                             {"revision_key": key, "text": f"改 {key}"}, token=TOKENS[actor])

    def tool(self, config, *args):
        path = os.path.join(self.app.code, "tool-config.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump({**config, "data_dir": self.app.data}, f, ensure_ascii=False)
        r = subprocess.run([sys.executable, TOOL, "--config", path, *args], capture_output=True, text=True,
                           timeout=20)
        return r


class ParseReinstatedTests(unittest.TestCase):
    def test_reinstated_must_name_configured_agents(self):
        agents = [A("robin", "知更")]
        self.assertEqual(members.parse({"agents": agents, "reinstated": ["robin"]}).reinstated, ("robin",))
        for bad in ("robin", ["ghost"], ["robin", "robin"], [1]):
            with self.subTest(bad=bad), self.assertRaises(members.MembersConfigError):
                members.parse({"agents": agents, "reinstated": bad})


class RegistryLifecycleTests(_Base):
    def test_init_update_and_no_rewrite_when_unchanged(self):
        self.assertIsNone(self.reg_bytes())
        self.start(cfg([A("robin", "知更"), A("wren", "鹪鹩")]))
        reg = self.reg()
        self.assertEqual(reg["format"], "reading-nook-member-registry/1")
        self.assertEqual({k: (v["status"], v["names"]) for k, v in reg["agents"].items()},
                         {"robin": ("active", ["知更"]), "wren": ("active", ["鹪鹩"])})
        self.assertEqual(reg["owner"]["ids"], ["owner"])
        self.assertEqual(reg["owner"]["names"], ["读者甲"])
        same = self.reg_bytes()
        self.start(cfg([A("robin", "知更"), A("wren", "鹪鹩")]))
        self.assertEqual(self.reg_bytes(), same, "配置没变：不重写")
        self.start(cfg([A("robin", "知更鸟"), A("lark", "云雀")], owner={"name": "读者乙"}))
        reg = self.reg()
        self.assertEqual(reg["agents"]["robin"]["names"], ["知更", "知更鸟"])
        self.assertEqual(reg["agents"]["robin"]["events"][-1]["event"], "renamed")
        self.assertEqual(reg["agents"]["wren"]["status"], "removed")
        self.assertEqual(reg["agents"]["lark"]["events"][0]["event"], "added")
        self.assertEqual(reg["owner"]["names"], ["读者甲", "读者乙"])
        self.assertEqual(sorted(os.listdir(self.app.data)).count(REG + ".tmp"), 0, "原子写不留临时文件")

    def test_corrupt_registry_refuses_start(self):
        self.start(cfg([A("robin", "知更")]))
        self.app.stop()
        for content in (b"{not json", b'{"format": "something-else"}',
                        json.dumps({"format": "reading-nook-member-registry/1", "agents": {"Bad Id": {}},
                                    "owner": {"ids": ["owner"], "names": ["x"], "events": []}}).encode()):
            with self.subTest(content=content[:30]):
                with open(self.reg_path, "wb") as f:
                    f.write(content)
                self.refused(cfg([A("robin", "知更")]), "登记册")

    def test_refused_first_start_leaves_no_registry(self):
        self.refused(cfg([A("robin", "知更")], owner_auth={"mode": "magic"}), "owner_auth")
        self.assertIsNone(self.reg_bytes())


class IdReuseTests(_Base):
    def test_removed_id_cannot_be_reused_unless_reinstated(self):
        self.start(cfg([A("robin", "知更"), A("wren", "鹪鹩")]))
        self.start(cfg([A("robin", "知更")]))
        err = self.refused(cfg([A("robin", "知更"), A("wren", "新来的")]), "wren", "不重新分配", "reinstated")
        self.assertIn("鹪鹩", err, "报错里说明这个 id 原来是谁")
        self.start(cfg([A("robin", "知更"), A("wren", "鹪鹩")], reinstated=["wren"]))
        entry = self.reg()["agents"]["wren"]
        self.assertEqual(entry["status"], "active")
        self.assertEqual([e["event"] for e in entry["events"]], ["init", "removed", "reinstated"])
        self.start(cfg([A("robin", "知更"), A("wren", "鹪鹩")], reinstated=["wren"]))  # 留着声明也能再起
        self.refused(cfg([A("robin", "知更"), A("lark", "云雀")], reinstated=["lark"]), "没有移出记录")

    def test_owner_and_agent_ids_never_swap(self):
        owner = {"name": "读者甲", "id": "reader", "legacy_ids": ["old-reader"]}
        self.start(cfg([A("robin", "知更")], owner=owner))
        self.assertEqual(self.reg()["owner"]["ids"], ["reader", "old-reader"])
        # 去掉 legacy id 再把它分给成员：拒绝
        self.refused(cfg([A("robin", "知更"), A("old-reader", "冒名")], owner={"name": "读者甲", "id": "reader"}),
                     "old-reader")
        # 历史主人 id 不能从 legacy_ids 里悄悄去掉
        self.refused(cfg([A("robin", "知更")], owner={"name": "读者甲", "id": "reader"}), "legacy_ids")
        # 成员用过的 id 不能拿来当主人 id
        self.refused(cfg([A("wren", "鹪鹩")], owner={"name": "读者甲", "id": "robin",
                                                    "legacy_ids": ["reader", "old-reader"]}), "robin")


class BackfillBeforeRenameTests(_Base):
    def _setup_legacy(self):
        self.start(cfg([A("robin", "知更"), A("wren", "鹪鹩")]))
        self.app.stop()
        self.legacy_book("知更的旧书", "知更")
        self.legacy_book("鹪鹩的旧书", "鹪鹩")

    def test_rename_with_unbackfilled_books_refused_then_ok(self):
        self._setup_legacy()
        renamed = cfg([A("robin", "知更鸟"), A("wren", "鹪鹩")])
        err = self.refused(renamed, "1 本", "知更的旧书", "backfill_author_ids.py", "--config", "--apply")
        self.assertNotIn("鹪鹩的旧书", err, "只列受这次变更影响的书")
        r = self.tool(renamed)  # 用改名后的配置跑也行：工具读登记册里的历史名字
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("将写入  知更的旧书  author_id=robin", r.stdout)
        self.assertNotIn("author_id", self.meta("知更的旧书"), "dry-run 不写")
        self.assertEqual(self.tool(renamed, "--apply").returncode, 0)
        self.assertEqual(self.meta("知更的旧书")["author_id"], "robin")
        self.start(renamed)
        self.assertEqual(self.revise("robin", "知更的旧书", "rev-after-rename")[0], 200)

    def test_remove_with_unbackfilled_books_refused_then_ok(self):
        self._setup_legacy()
        original = cfg([A("robin", "知更"), A("wren", "鹪鹩")])
        removed = cfg([A("robin", "知更")])
        self.refused(removed, "移除 wren", "鹪鹩的旧书")
        self.assertEqual(self.tool(original, "--apply").returncode, 0, "用原来那份配置回填")
        self.start(removed)
        self.assertEqual(self.reg()["agents"]["wren"]["status"], "removed")
        self.assertEqual(self.meta("鹪鹩的旧书")["author_id"], "wren")
        self.assertEqual(self.revise("robin", "鹪鹩的旧书", "rev-other-01")[0], 403)


class HistoryInferenceTests(_Base):
    def test_history_names_used_and_cross_identity_duplicates_are_ambiguous(self):
        self.start(cfg([A("robin", "知更"), A("wren", "鹪鹩")], owner={"name": "旧主人名"}))
        self.start(cfg([A("robin", "知更鸟"), A("wren", "鹪鹩")], owner={"name": "新主人名"}))
        self.app.stop()
        self.legacy_book("备份恢复的旧书", "知更")      # 只有 robin 用过这个名字
        self.legacy_book("主人旧名的书", "旧主人名")    # 只对上主人：不能推断
        self.start(cfg([A("robin", "知更鸟"), A("wren", "鹪鹩")], owner={"name": "新主人名"}))
        self.assertEqual(self.revise("robin", "备份恢复的旧书", "rev-hist-01")[0], 200, "历史名字参与唯一推断")
        self.assertEqual(self.revise("wren", "备份恢复的旧书", "rev-hist-02")[0], 403)
        status, got = self.revise("robin", "主人旧名的书", "rev-hist-03")
        self.assertEqual((status, got["error"]), (403, "author_unresolved"))
        # wren 改名成 robin 用过的旧名、再改成主人用过的旧名：这两个名字都对应两个身份 → 一律不明
        # （这两次改名不涉及 wren 名下的旧书，回填闸门不拦）
        self.start(cfg([A("robin", "知更鸟"), A("wren", "知更")], owner={"name": "新主人名"}))
        self.start(cfg([A("robin", "知更鸟"), A("wren", "旧主人名")], owner={"name": "新主人名"}))
        for actor in ("robin", "wren"):
            status, got = self.revise(actor, "备份恢复的旧书", f"rev-dup-{actor}")
            self.assertEqual((status, got["error"]), (403, "author_unresolved"), "「知更」属于过 robin 和 wren")
            status, got = self.revise(actor, "主人旧名的书", f"rev-own-{actor}")
            self.assertEqual((status, got["error"]), (403, "author_unresolved"), "「旧主人名」属于过主人和 wren")

    def test_first_init_does_not_make_older_books_writable(self):
        """升级第一次启动：登记册只记当前配置，不据此推断更早的归属；更早的名字的书仍拒绝修改，靠 --map 解套。"""
        self.legacy_book("升级前改过名的书", "知更旧笔名")
        self.legacy_book("当前名字的书", "知更")
        config = cfg([A("robin", "知更")])
        self.start(config)
        self.assertEqual(self.reg()["agents"]["robin"]["names"], ["知更"], "初始化只记当前名字")
        status, got = self.revise("robin", "升级前改过名的书", "rev-init-01")
        self.assertEqual((status, got["error"]), (403, "author_unresolved"))
        self.assertNotIn("author_id", self.meta("升级前改过名的书"))
        self.app.stop()
        r = self.tool(config)
        self.assertIn("推断不出  升级前改过名的书  原因=unmatched", r.stdout)
        before = self.meta("升级前改过名的书")
        r = self.tool(config, "--map", "知更旧笔名=robin")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("将写入  升级前改过名的书  author_id=robin（显示名 知更旧笔名，手工映射）", r.stdout)
        self.assertEqual(self.meta("升级前改过名的书"), before, "--map 默认也是 dry-run")
        self.assertIn("本次写入 2 本", self.tool(config, "--map", "知更旧笔名=robin", "--apply").stdout)
        self.assertEqual(self.meta("升级前改过名的书")["author_id"], "robin")
        again = self.tool(config, "--map", "知更旧笔名=robin", "--apply")
        self.assertIn("本次写入 0 本", again.stdout, "幂等")
        bad = self.tool(config, "--map", "某人=nobody")
        self.assertNotEqual(bad.returncode, 0)
        self.assertIn("成员", bad.stderr)
        self.start(config)
        self.assertEqual(self.revise("robin", "升级前改过名的书", "rev-init-02")[0], 200)


class InitOnlyInferenceTests(_Base):
    """归属不变量：首次登记之后，原本推断不出作者的旧书，不能仅因成员表变化就自动获得归属。"""

    def unresolved(self, actor, slug, key):
        before = self.meta(slug)
        status, got = self.revise(actor, slug, key)
        self.assertEqual((status, got.get("error")), (403, "author_unresolved"), got)
        self.assertEqual(self.meta(slug), before, "修改被拒，文件不变")
        self.assertEqual(self.app.req("GET", f"/api/chapter/{quote(slug)}/0")[0], 200, "读不受影响")
        shelf = {b["slug"]: b for b in self.app.json("GET", "/api/books")[1]}
        self.assertEqual(shelf[slug]["author"], self.meta(slug)["author"])

    def test_new_member_with_that_name_does_not_get_the_book(self):
        self.legacy_book("夜枭的旧书", "夜枭")
        self.start(cfg([A("robin", "知更")]))
        self.unresolved("robin", "夜枭的旧书", "rev-owl-01")
        self.start(cfg([A("robin", "知更"), A("lark", "夜枭")]))
        self.unresolved("lark", "夜枭的旧书", "rev-owl-02")

    def test_active_member_renamed_to_that_name_does_not_get_the_book(self):
        self.legacy_book("夜枭的旧书", "夜枭")
        self.start(cfg([A("robin", "知更"), A("wren", "鹪鹩")]))
        self.unresolved("wren", "夜枭的旧书", "rev-owl-03")
        self.start(cfg([A("robin", "知更"), A("wren", "夜枭")]))
        self.unresolved("wren", "夜枭的旧书", "rev-owl-04")
        # 恢复时带的新名字也一样
        self.start(cfg([A("robin", "知更")]))
        self.start(cfg([A("robin", "知更"), A("wren", "夜枭")], reinstated=["wren"]))
        self.unresolved("wren", "夜枭的旧书", "rev-owl-05")

    def test_init_member_renamed_keeps_init_name_but_not_new_name(self):
        self.start(cfg([A("robin", "知更"), A("wren", "鹪鹩")]))
        self.start(cfg([A("robin", "知更鸟"), A("wren", "鹪鹩")]))
        self.app.stop()
        self.legacy_book("按init名写的书", "知更")
        self.legacy_book("按新名写的书", "知更鸟")
        self.start(cfg([A("robin", "知更鸟"), A("wren", "鹪鹩")]))
        self.assertEqual(self.revise("robin", "按init名写的书", "rev-init-name")[0], 200, "init 时的名字仍可唯一推断")
        self.unresolved("robin", "按新名写的书", "rev-new-name")

    def test_backfill_lists_later_names_separately(self):
        self.legacy_book("夜枭的旧书", "夜枭")
        self.legacy_book("知更的旧书", "知更")
        config = cfg([A("robin", "知更"), A("lark", "夜枭")])
        self.start(cfg([A("robin", "知更")]))
        self.start(config)
        self.app.stop()
        r = self.tool(config)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("将写入  知更的旧书  author_id=robin", r.stdout)
        self.assertIn("名字是登记册建立之后才出现的（1 本）", r.stdout)
        self.assertIn("需人工确认  夜枭的旧书", r.stdout)
        self.assertIn("--map", r.stdout)
        self.assertNotIn("推断不出  夜枭的旧书", r.stdout)
        self.assertIn("本次写入 1 本", self.tool(config, "--apply").stdout)
        self.assertNotIn("author_id", self.meta("夜枭的旧书"), "自动回填不认登记册之后才出现的名字")
        self.assertIn("本次写入 1 本", self.tool(config, "--map", "夜枭=lark", "--apply").stdout)
        self.assertEqual(self.meta("夜枭的旧书")["author_id"], "lark")

    def test_registry_written_by_previous_version_is_read(self):
        """b43b67f 写出的登记册（同一 format，没有专门的 init 字段）原样可读；init 名从 init 事件取。"""
        os.makedirs(self.app.data, exist_ok=True)
        old = {
            "format": "reading-nook-member-registry/1",
            "agents": {
                "robin": {"status": "active", "names": ["知更", "知更鸟"], "events": [
                    {"at": "2026-12-06 04:51", "event": "init", "name": "知更"},
                    {"at": "2026-12-06 04:52", "event": "renamed", "name": "知更鸟"}]},
                "lark": {"status": "active", "names": ["夜枭"], "events": [
                    {"at": "2026-12-06 04:52", "event": "added", "name": "夜枭"}]},
            },
            "owner": {"ids": ["owner"], "names": ["读者甲"], "events": [
                {"at": "2026-12-06 04:51", "event": "init", "name": "读者甲"}]},
        }
        with open(self.reg_path, "w", encoding="utf-8") as f:
            json.dump(old, f, ensure_ascii=False, indent=1)
        before = self.reg_bytes()
        self.legacy_book("知更的旧书", "知更")
        self.legacy_book("夜枭的旧书", "夜枭")
        self.start(cfg([A("robin", "知更鸟"), A("lark", "夜枭")]))
        self.assertEqual(self.reg_bytes(), before, "配置与登记册一致：照原样读，不重写")
        self.assertEqual(self.revise("robin", "知更的旧书", "rev-compat-01")[0], 200)
        self.unresolved("lark", "夜枭的旧书", "rev-compat-02")


if __name__ == "__main__":
    unittest.main()
