# deploy/set_media_editors.py 部署小脚本
# 跑法：在仓库根目录 python3 -m pytest -q tests/test_set_media_editors.py
# 覆盖：只改 imported 书的 media_editors 一个字段；其余 meta 字段与顺序原样；拒绝 writing_nook 书/
# 不存在的书/坏 meta/未知 actor/穿越 slug 且文件不动；原子换位失败不留半截；保持文件权限；
# 输出只含这一个字段；与服务端 media_access 判定对账。
# 复核返修：--clear 撤权（与 --editors 互斥、必须给其一）；原属主保不住（chown 失败）
# 必须在 os.replace 之前整体失败，原件不动、无残留 tmp，属主本来就保得住时不误报。
import contextlib
import errno
import importlib.util
import io
import json
import os
import shutil
import stat
import sys
import tempfile
import unittest
import unittest.mock
from member_fixture import TEST_MEMBERS

HERE = os.path.dirname(os.path.abspath(__file__))
APP_DIR = os.path.join(HERE, "..", "app")
SCRIPT = os.path.join(HERE, "..", "deploy", "set_media_editors.py")

_SANDBOX = tempfile.mkdtemp(prefix="rn-set-editors-sandbox-")
for _name in os.listdir(APP_DIR):
    if _name.endswith(".py"):
        shutil.copy(os.path.join(APP_DIR, _name), os.path.join(_SANDBOX, _name))
with open(os.path.join(_SANDBOX, "config.json"), "w", encoding="utf-8") as _f:
    json.dump({"passcode": "unit-test-passcode-9f3k", "host": "127.0.0.1", "members": TEST_MEMBERS}, _f)
sys.path.insert(0, _SANDBOX)
CONFIG = os.path.join(_SANDBOX, "config.json")  # 脚本按这份配置的成员表核对 --editors

import media_access  # noqa: E402

import app  # noqa: E402

_spec = importlib.util.spec_from_file_location("set_media_editors", SCRIPT)
script = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(script)

IMPORTED_META = {"title": "克拉拉与太阳", "chapters": ["第一章", "第二章"],
                 "created": "2026-10-02 10:00", "source": "imported"}


class SetMediaEditorsTests(unittest.TestCase):
    def setUp(self):
        self.data_dir = tempfile.mkdtemp(prefix="rn-set-editors-")
        self.addCleanup(shutil.rmtree, self.data_dir, True)
        self.slug = "克拉拉与太阳"
        self.meta_path = self._make(self.slug, dict(IMPORTED_META))

    def _make(self, slug, meta):
        bdir = os.path.join(self.data_dir, "books", slug)
        os.makedirs(bdir, exist_ok=True)
        path = os.path.join(bdir, "meta.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(meta, f, ensure_ascii=False, indent=1)
        return path

    def _run(self, *extra, slug=None, editors="birch", clear=False):
        argv = ["--data-dir", self.data_dir, "--slug", self.slug if slug is None else slug]
        argv += ["--clear"] if clear else ["--config", CONFIG, "--editors", editors]
        argv += extra
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = script.main(argv)
        return code, out.getvalue(), err.getvalue()

    def _bytes(self, path=None):
        with open(path or self.meta_path, "rb") as f:
            return f.read()

    def test_sets_field_and_touches_nothing_else(self):
        before = self._bytes()
        code, out, err = self._run(editors="birch")
        self.assertEqual((code, err), (0, ""))
        meta = json.loads(self._bytes())
        self.assertEqual(meta["media_editors"], ["birch"])
        expected = dict(IMPORTED_META, media_editors=["birch"])
        self.assertEqual(meta, expected)
        self.assertEqual(list(meta), list(expected))  # 键顺序：新字段追加在末尾，其余不动
        self.assertNotEqual(self._bytes(), before)
        # 只打印这一个字段：改前 absent，改后名单；不泄露 meta 其他内容
        self.assertIn("media_editors before: (absent)", out)
        self.assertIn('media_editors after:  ["birch"]', out)
        self.assertNotIn("克拉拉", out)
        self.assertNotIn("chapters", out)
        # 服务端判定认这份产物
        self.assertTrue(media_access.is_media_editor(meta, "birch"))
        self.assertFalse(media_access.is_media_editor(meta, "alder"))

    def test_replaces_not_appends_and_dedups(self):
        self._run(editors="birch")
        code, out, _ = self._run(editors="alder, birch,alder")
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(self._bytes())["media_editors"], ["alder", "birch"])
        self.assertIn('media_editors before: ["birch"]', out)
        self.assertIn('media_editors after:  ["alder", "birch"]', out)

    def test_same_value_does_not_rewrite(self):
        self._run(editors="birch")
        mtime_ns = os.stat(self.meta_path).st_mtime_ns
        data = self._bytes()
        code, out, _ = self._run(editors="birch")
        self.assertEqual(code, 0)
        self.assertEqual(self._bytes(), data)
        self.assertEqual(os.stat(self.meta_path).st_mtime_ns, mtime_ns)
        self.assertIn('media_editors before: ["birch"]', out)

    def test_malformed_existing_field_is_shown_and_replaced(self):
        self._make(self.slug, dict(IMPORTED_META, media_editors=["birch", 5]))
        code, out, _ = self._run(editors="birch")
        self.assertEqual(code, 0)
        self.assertIn('media_editors before: ["birch", 5]', out)
        self.assertEqual(json.loads(self._bytes())["media_editors"], ["birch"])

    def test_rejects_non_imported_missing_and_bad_meta_without_touching_files(self):
        wn = self._make("写书信箱的书", {"title": "x", "chapters": ["a"], "source": "writing_nook",
                                         "author": "桤木"})
        legacy = self._make("无来源旧书", {"title": "x", "chapters": ["a"]})
        broken = os.path.join(self.data_dir, "books", "坏书")
        os.makedirs(broken)
        broken_meta = os.path.join(broken, "meta.json")
        with open(broken_meta, "w", encoding="utf-8") as f:
            f.write("{not json")
        listy = self._make("数组meta", [])
        for slug, path in (("写书信箱的书", wn), ("无来源旧书", legacy), ("坏书", broken_meta),
                           ("数组meta", listy)):
            with self.subTest(slug=slug):
                before = self._bytes(path)
                code, out, err = self._run(slug=slug)
                self.assertEqual(code, 1)
                self.assertEqual(out, "")
                self.assertIn("拒绝", err)
                self.assertEqual(self._bytes(path), before)
        code, _, err = self._run(slug="不存在的书")
        self.assertEqual(code, 1)
        self.assertIn("找不到", err)

    def test_rejects_bad_editors_and_bad_slug(self):
        before = self._bytes()
        for editors in ("", ",", "birch,", "birch,,alder", " ", "birch,nobody", "Birch", "all"):
            with self.subTest(editors=editors):
                code, out, err = self._run(editors=editors)
                self.assertEqual((code, out), (1, ""))
                self.assertIn("拒绝", err)
        for slug in ("../books/克拉拉与太阳", "a/b", "..", "", "x" * 81):
            with self.subTest(slug=slug):
                code, _, err = self._run(slug=slug)
                self.assertEqual(code, 1)
                self.assertIn("拒绝", err)
        self.assertEqual(self._bytes(), before)

    def test_rejects_symlinked_meta(self):
        real = os.path.join(self.data_dir, "elsewhere.json")
        shutil.move(self.meta_path, real)
        os.symlink(real, self.meta_path)
        before = self._bytes(real)
        code, _, err = self._run()
        self.assertEqual(code, 1)
        self.assertIn("软链", err)
        self.assertEqual(self._bytes(real), before)

    def test_replace_failure_leaves_original_and_no_tmp(self):
        before = self._bytes()
        with unittest.mock.patch.object(script.os, "replace", side_effect=OSError("boom")):
            with self.assertRaises(OSError):
                self._run()
        self.assertEqual(self._bytes(), before)
        self.assertEqual(os.listdir(os.path.dirname(self.meta_path)), ["meta.json"])

    def test_preserves_file_mode(self):
        os.chmod(self.meta_path, 0o640)
        self._run()
        self.assertEqual(stat.S_IMODE(os.stat(self.meta_path).st_mode), 0o640)
        self.assertEqual(os.listdir(os.path.dirname(self.meta_path)), ["meta.json"])

    # ---- 复核返修 1：--clear 撤权 ----
    def test_clear_removes_only_the_field(self):
        self._make(self.slug, dict(IMPORTED_META, media_editors=["birch", "alder"]))
        code, out, err = self._run(clear=True)
        self.assertEqual((code, err), (0, ""))
        meta = json.loads(self._bytes())
        self.assertEqual(meta, IMPORTED_META)
        self.assertEqual(list(meta), list(IMPORTED_META))
        self.assertIn('media_editors before: ["birch", "alder"]', out)
        self.assertIn("media_editors after:  (absent)", out)
        self.assertNotIn("克拉拉", out)  # 只打印这一个字段
        self.assertFalse(media_access.is_media_editor(meta, "birch"))
        self.assertEqual(os.listdir(os.path.dirname(self.meta_path)), ["meta.json"])

    def test_clear_roundtrip_with_editors(self):
        self._run(editors="birch")
        self._run(clear=True)
        self.assertEqual(json.loads(self._bytes()), IMPORTED_META)
        code, out, _ = self._run(editors="alder")
        self.assertEqual(code, 0)
        self.assertIn("media_editors before: (absent)", out)

    def test_clear_without_field_is_a_noop(self):
        before = self._bytes()
        mtime_ns = os.stat(self.meta_path).st_mtime_ns
        code, out, err = self._run(clear=True)
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(self._bytes(), before)
        self.assertEqual(os.stat(self.meta_path).st_mtime_ns, mtime_ns)
        self.assertIn("media_editors before: (absent)", out)
        self.assertIn("media_editors after:  (absent)", out)

    def test_clear_removes_malformed_and_null_fields(self):
        for value, shown in ((["birch", 5], '["birch", 5]'), (None, "null"), ("birch", '"birch"'), ([], "[]")):
            with self.subTest(value=value):
                self._make(self.slug, dict(IMPORTED_META, media_editors=value))
                code, out, _ = self._run(clear=True)
                self.assertEqual(code, 0)
                self.assertIn(f"media_editors before: {shown}", out)
                self.assertEqual(json.loads(self._bytes()), IMPORTED_META)

    def test_clear_rejects_non_imported_and_missing_books(self):
        wn = self._make("写书信箱的书", {"title": "x", "chapters": ["a"], "source": "writing_nook",
                                         "author": "桤木", "media_editors": ["birch"]})
        legacy = self._make("无来源旧书", {"title": "x", "chapters": ["a"], "media_editors": ["birch"]})
        for slug, path in (("写书信箱的书", wn), ("无来源旧书", legacy)):
            with self.subTest(slug=slug):
                before = self._bytes(path)
                code, out, err = self._run(slug=slug, clear=True)
                self.assertEqual((code, out), (1, ""))
                self.assertIn("拒绝", err)
                self.assertEqual(self._bytes(path), before)
        code, _, err = self._run(slug="不存在的书", clear=True)
        self.assertEqual(code, 1)
        self.assertIn("找不到", err)
        code, _, err = self._run(slug="../books/克拉拉与太阳", clear=True)
        self.assertEqual(code, 1)

    def test_clear_is_atomic_and_keeps_mode(self):
        self._make(self.slug, dict(IMPORTED_META, media_editors=["birch"]))
        os.chmod(self.meta_path, 0o640)
        before = self._bytes()
        with unittest.mock.patch.object(script.os, "replace", side_effect=OSError("boom")):
            with self.assertRaises(OSError):
                self._run(clear=True)
        self.assertEqual(self._bytes(), before)
        self.assertEqual(os.listdir(os.path.dirname(self.meta_path)), ["meta.json"])
        self._run(clear=True)
        self.assertEqual(stat.S_IMODE(os.stat(self.meta_path).st_mode), 0o640)
        self.assertNotIn("media_editors", json.loads(self._bytes()))

    def test_editors_and_clear_are_mutually_exclusive_and_one_is_required(self):
        before = self._bytes()
        base = ["--data-dir", self.data_dir, "--slug", self.slug]
        for extra in (["--editors", "birch", "--clear"], []):
            with self.subTest(extra=extra):
                with contextlib.redirect_stderr(io.StringIO()) as err:
                    with self.assertRaises(SystemExit) as cm:
                        script.main(base + extra)
                self.assertEqual(cm.exception.code, 2)
                self.assertIn("--clear", err.getvalue())
        self.assertEqual(self._bytes(), before)

    # ---- 复核返修 2：属主保不住 → 换位之前失败 ----
    def test_chown_failure_aborts_before_replace_keeping_original(self):
        errors = (PermissionError(errno.EPERM, "Operation not permitted"),
                  OSError(errno.EINVAL, "Invalid argument"))
        for exc in errors:
            for clear in (False, True):
                with self.subTest(exc=type(exc).__name__, clear=clear):
                    self._make(self.slug, dict(IMPORTED_META, media_editors=["alder"]))
                    before = self._bytes()
                    with unittest.mock.patch.object(script.os, "chown", side_effect=exc), \
                            unittest.mock.patch.object(script.os, "replace", wraps=os.replace) as replace:
                        code, out, err = self._run(clear=clear)
                    self.assertNotEqual(code, 0)
                    self.assertEqual(out, "")
                    self.assertIn("拒绝", err)
                    self.assertIn("属主", err)
                    replace.assert_not_called()
                    self.assertEqual(self._bytes(), before)
                    self.assertEqual(os.listdir(os.path.dirname(self.meta_path)), ["meta.json"])

    def test_owner_already_ours_is_not_a_false_alarm(self):
        st = os.stat(self.meta_path)
        self.assertEqual(st.st_uid, os.geteuid())  # 本测试里原文件属主就是执行者
        with unittest.mock.patch.object(script.os, "chown", wraps=os.chown) as chown:
            code, out, err = self._run()
        self.assertEqual((code, err), (0, ""))
        chown.assert_called_once()
        self.assertEqual(chown.call_args[0][1:], (st.st_uid, st.st_gid))  # 照原属主 chown，不是静默放过
        self.assertEqual(json.loads(self._bytes())["media_editors"], ["birch"])
        after = os.stat(self.meta_path)
        self.assertEqual((after.st_uid, after.st_gid), (st.st_uid, st.st_gid))
        self.assertIn('media_editors after:  ["birch"]', out)

    def test_known_actors_match_server(self):
        self.assertEqual(list(script.load_known_actors(CONFIG)), list(app.WRITER_NAMES))

    def test_editors_require_a_readable_config_with_members(self):
        before = self._bytes()
        for config in (None, os.path.join(self.data_dir, "nope.json")):
            argv = ["--data-dir", self.data_dir, "--slug", self.slug, "--editors", "birch"]
            argv += ["--config", config] if config else []
            err = io.StringIO()
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
                self.assertEqual(script.main(argv), 1)
            self.assertIn("config", err.getvalue())
        empty = os.path.join(self.data_dir, "empty.json")
        with open(empty, "w", encoding="utf-8") as f:
            json.dump({"passcode": "x"}, f)
        argv = ["--config", empty, "--data-dir", self.data_dir, "--slug", self.slug, "--editors", "birch"]
        err = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
            self.assertEqual(script.main(argv), 1)
        self.assertIn("成员表", err.getvalue())
        self.assertEqual(self._bytes(), before)
        self.assertEqual(script.SLUG_RE.pattern, app.SLUG_RE.pattern)


if __name__ == "__main__":
    unittest.main()
