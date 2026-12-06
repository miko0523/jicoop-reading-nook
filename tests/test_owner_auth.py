# 主人身份配置化 + 主人鉴权可插拔 + 暴露面闸门。
# 覆盖：members.owner.id / legacy_ids 解析与报错；业务代码里没有写死的主人 id；
# 非回环 host 无真实认证拒绝启动；断言模式密钥来源与权限；口令模式 + public_access 下的读写分闸；
# 非回环对端不能用 X-Forwarded-For 冒充本机。起服务的用例都在沙盒子进程里跑。
import base64
import hashlib
import hmac
import importlib.util
import json
import os
import re
import tempfile
import time
import unittest
import uuid

from live_app import APP_DIR, LiveApp, import_only
from member_fixture import LEGACY_OWNER_ID

_spec = importlib.util.spec_from_file_location("members_for_owner_test", os.path.join(APP_DIR, "members.py"))
members = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(members)

MEMBERS = {
    "owner": {"id": "reader-1", "name": "读者甲", "legacy_ids": ["old-reader"]},
    "agents": [{"id": "robin", "name": "知更"}, {"id": "wren", "name": "鹪鹩"}],
}
STRONG = "a-strong-passcode-for-remote-use"
KEY = b"synthetic-owner-auth-test-key-0123456789"


def _assertion(sub, key=KEY, **changes):
    now = int(time.time())
    payload = {"aud": "reading-nook", "exp": now + 60, "iat": now, "nonce": uuid.uuid4().hex,
               "role": "human_owner", "sub": sub, **changes}
    raw = json.dumps(payload, ensure_ascii=True, sort_keys=True, separators=(",", ":")).encode()
    enc = base64.urlsafe_b64encode(raw).rstrip(b"=").decode()
    sig = base64.urlsafe_b64encode(hmac.new(key, f"v1.{enc}".encode(), hashlib.sha256).digest()).rstrip(b"=").decode()
    return f"v1.{enc}.{sig}"


class OwnerIdConfigTests(unittest.TestCase):
    def test_default_owner_id_is_neutral(self):
        table = members.parse({"agents": [{"id": "robin", "name": "知更"}]})
        self.assertEqual(table.owner_id, "owner")
        self.assertEqual(table.owner_ids, ("owner",))
        self.assertTrue(table.is_owner_id("owner"))
        self.assertFalse(table.is_owner_id("robin"))
        self.assertFalse(table.is_owner_id(None))

    def test_custom_id_and_legacy_ids(self):
        table = members.parse(MEMBERS)
        self.assertEqual(table.owner_ids, ("reader-1", "old-reader"))
        self.assertTrue(table.is_owner_id("old-reader"))
        self.assertEqual(table.public_dict()["owner"]["ids"], ["reader-1", "old-reader"])

    def test_bad_owner_ids_rejected_in_chinese(self):
        agents = [{"id": "robin", "name": "知更"}]
        bad = [
            {"owner": {"id": "family"}, "agents": agents},
            {"owner": {"id": "user"}, "agents": agents},
            {"owner": {"id": "robin"}, "agents": agents},          # 撞 AI 成员 id
            {"owner": {"id": "Bad Id"}, "agents": agents},
            {"owner": {"legacy_ids": "old"}, "agents": agents},
            {"owner": {"legacy_ids": ["robin"]}, "agents": agents},  # 历史 id 撞成员：落盘值分不清是谁
            {"owner": {"legacy_ids": ["owner"]}, "agents": agents},  # 与当前 id 重复
            {"owner": {"legacy_ids": ["a", "a"]}, "agents": agents},
            {"owner": {"legacy_ids": ["user"]}, "agents": agents},
            {"owner": {"legacy_ids": [f"x{i}" for i in range(members.MAX_LEGACY_IDS + 1)]}, "agents": agents},
            {"agents": [{"id": "owner", "name": "冒充"}]},             # owner 仍是成员保留字
        ]
        for raw in bad:
            with self.subTest(raw=raw), self.assertRaises(members.MembersConfigError) as ctx:
                members.parse(raw)
            self.assertRegex(str(ctx.exception), r"[一-鿿]")

    def test_no_hardcoded_owner_id_in_business_code(self):
        """业务代码（后端 .py、前端源码、连接器）里不出现任何具体的主人 id 字面量：
        既不出现测试数据里的历史主人 id，也没有「owner 等于某个字符串字面量」的比较。"""
        root = os.path.join(APP_DIR, "..")
        hits = []
        for sub in ("app", "connector"):
            for dirpath, _dirs, files in os.walk(os.path.join(root, sub)):
                for name in files:
                    if not name.endswith((".py", ".js", ".html", ".json")) or "bundle" in name:
                        continue
                    path = os.path.join(dirpath, name)
                    with open(path, encoding="utf-8", errors="replace") as f:
                        for n, line in enumerate(f, 1):
                            compares = "typeof" not in line and re.search(r"""owner\b\S*\s*[!=]==?\s*["'][a-z]""", line)
                            if compares or '"sub"] != "' in line or LEGACY_OWNER_ID in line.lower():
                                hits.append(f"{path}:{n}")
        self.assertEqual(hits, [], "主人 id 必须来自配置")


class StartupGateTests(unittest.TestCase):
    """host 不是回环地址时必须有真实认证，否则拒绝启动（中文报错）。"""

    def _refused(self, config, needle, env=None):
        r = import_only(config, env)
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertIn("拒绝启动", r.stderr)
        self.assertIn(needle, r.stderr)
        return r

    def _ok(self, config, env=None):
        r = import_only(config, env)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_config_example_defaults_to_loopback_passcode(self):
        with open(os.path.join(APP_DIR, "config.example.json"), encoding="utf-8") as f:
            example = json.load(f)
        self.assertEqual(example["host"], "127.0.0.1")
        self.assertEqual(example["owner_auth"], {"mode": "passcode"})
        self.assertEqual(example["members"]["owner"]["id"], "owner")
        self._refused(example, "口令")  # 照抄示例不填口令：拒绝启动
        self._ok({**example, "passcode": "fill-me-in"})
        self._refused({**example, "passcode": "fill-me-in", "host": "0.0.0.0"}, "回环")

    def test_non_loopback_without_auth_refuses(self):
        for host in ("0.0.0.0", "192.0.2.10", "::", ""):
            with self.subTest(host=host):
                self._refused({"host": host, "public_access": True, "passcode": ""}, "回环")
                self._refused({"host": host, "passcode": "short-pass"}, "回环")  # 10 位，不够远程用
                self._refused({"host": host, "passcode": "12345678"}, "回环")

    def test_non_loopback_with_strong_passcode_starts(self):
        self._ok({"host": "0.0.0.0", "passcode": STRONG})
        self._ok({"host": "0.0.0.0", "passcode": STRONG, "public_access": True})

    def test_loopback_keeps_old_rules(self):
        for host in ("127.0.0.1", "localhost", "::1", "127.0.0.2"):
            with self.subTest(host=host):
                self._ok({"host": host, "public_access": True, "passcode": ""})
        self._ok({"passcode": "short-ok"})  # 本机 8 位口令照旧可用
        self._refused({"passcode": ""}, "口令")
        self._refused({"passcode": "0000"}, "0000")

    def test_proxy_assertion_key_sources(self):
        tmp = tempfile.mkdtemp(prefix="rn-owner-key-")
        self.addCleanup(lambda: __import__("shutil").rmtree(tmp, True))
        key_file = os.path.join(tmp, "owner.key")
        with open(key_file, "wb") as f:
            f.write(KEY)
        os.chmod(key_file, 0o600)
        base = {"host": "0.0.0.0", "passcode": "", "public_access": True}
        self._ok({**base, "owner_auth": {"mode": "proxy_assertion", "key_file": key_file}})
        self._ok({**base, "owner_auth": {"mode": "proxy_assertion", "key_file_env": "NOOK_TEST_KEY_FILE"}},
                 {"NOOK_TEST_KEY_FILE": key_file})
        self._ok({**base, "owner_auth": {"mode": "proxy_assertion", "key_env": "NOOK_TEST_KEY"}},
                 {"NOOK_TEST_KEY": KEY.decode()})
        r = self._refused({**base, "owner_auth": {"mode": "proxy_assertion", "key_env": "NOOK_TEST_KEY"}},
                          "密钥", {"NOOK_TEST_KEY": "too-short"})
        self.assertNotIn("too-short", r.stderr, "报错里不带密钥")
        self._refused({**base, "owner_auth": {"mode": "proxy_assertion"}}, "恰好配一个")
        self._refused({**base, "owner_auth": {"mode": "proxy_assertion", "key_file": key_file,
                                              "key_env": "NOOK_TEST_KEY"}}, "恰好配一个")
        self._refused({**base, "owner_auth": {"mode": "proxy_assertion", "key": "inline-secret"}}, "不认识")
        self._refused({**base, "owner_auth": {"mode": "magic"}}, "owner_auth.mode")
        self._refused({**base, "owner_auth": {"mode": "proxy_assertion", "key_file": key_file,
                                              "csrf_cookie": "c"}}, "csrf")
        os.chmod(key_file, 0o644)
        self._refused({**base, "owner_auth": {"mode": "proxy_assertion", "key_file": key_file}}, "0600")


class LiveAuthTests(unittest.TestCase):
    def setUp(self):
        self.app = LiveApp()
        self.addCleanup(self.app.close)
        book = os.path.join(self.app.data, "books", "样书")
        os.makedirs(os.path.join(book, "chapters"))
        os.makedirs(os.path.join(book, "annotations"))
        with open(os.path.join(book, "meta.json"), "w", encoding="utf-8") as f:
            json.dump({"title": "样书", "chapters": ["第一章"]}, f, ensure_ascii=False)
        with open(os.path.join(book, "chapters", "000.txt"), "w", encoding="utf-8") as f:
            f.write("第一段。")

    def test_public_access_with_passcode_reads_anonymous_writes_need_login(self):
        self.app.start({"public_access": True, "passcode": STRONG, "members": MEMBERS})
        self.assertEqual(self.app.req("GET", "/api/books")[0], 200, "匿名可读")
        status, got = self.app.json("GET", "/api/members")
        self.assertEqual(got["viewer"], {"can_manage": False})
        url = "/api/annotations/%E6%A0%B7%E4%B9%A6/0"
        self.assertEqual(self.app.req("POST", url, {"anchor": "第一段", "note": "x"})[0], 401, "匿名不能写")
        self.app.login(STRONG)
        self.assertEqual(self.app.json("GET", "/api/members")[1]["viewer"], {"can_manage": True})
        self.assertEqual(self.app.req("POST", url, {"anchor": "第一段", "note": "x"})[0], 200)
        items = self.app.json("GET", url)[1]
        self.assertEqual(items[0]["owner"], "reader-1", "新批注写当前配置的主人 id")

    def test_public_access_without_passcode_is_read_only(self):
        self.app.start({"public_access": True, "passcode": "", "members": MEMBERS})
        self.assertEqual(self.app.req("GET", "/api/books")[0], 200)
        self.assertEqual(self.app.req("POST", "/api/login", {"passcode": ""})[0], 404)
        for method, path, body in (("POST", "/api/topics", {"prompt": "x"}), ("POST", "/api/progress", {}),
                                   ("DELETE", "/api/books/%E6%A0%B7%E4%B9%A6", None),
                                   ("PUT", "/api/annotations/%E6%A0%B7%E4%B9%A6/0?id=deadbeef", {"note": "x"})):
            with self.subTest(path=path):
                self.assertEqual(self.app.req(method, path, body)[0], 401)

    def test_proxy_assertion_mode_private_site(self):
        tmp = tempfile.mkdtemp(prefix="rn-owner-key-")
        self.addCleanup(lambda: __import__("shutil").rmtree(tmp, True))
        key_file = os.path.join(tmp, "owner.key")
        with open(key_file, "wb") as f:
            f.write(KEY)
        os.chmod(key_file, 0o600)
        self.app.start({"passcode": "", "members": MEMBERS,
                        "owner_auth": {"mode": "proxy_assertion", "header": "X-Test-Owner", "key_file": key_file}})
        self.assertEqual(self.app.req("GET", "/api/books")[0], 401, "非公开站：没断言不能读")
        self.assertEqual(self.app.req("GET", "/api/books", headers={"X-Test-Owner": _assertion("reader-1")})[0], 200)
        self.assertEqual(self.app.req("GET", "/api/books", headers={"X-Test-Owner": _assertion("old-reader")})[0], 401,
                         "断言主体只认配置的 subject（缺省=当前主人 id），历史 id 不行")
        self.assertEqual(self.app.req("GET", "/api/books",
                                      headers={"X-Test-Owner": _assertion("reader-1", key=b"x" * 40)})[0], 401)
        status, _, body = self.app.req("GET", "/api/members", headers={"X-Test-Owner": _assertion("reader-1")})
        self.assertEqual(status, 200)
        self.assertNotIn(KEY.decode(), body.decode())
        self.assertNotIn(key_file, body.decode())

    def test_forwarded_for_only_trusted_from_loopback_peer(self):
        """非回环对端自带 X-Forwarded-For: 127.0.0.1 不能冒充本机（否则可绕过口令限流）。"""
        probe = (
            "import app\n"
            "h = app.Handler.__new__(app.Handler)\n"
            "h.headers = {'X-Forwarded-For': '127.0.0.1'}\n"
            "h.client_address = ('203.0.113.7', 5555)\n"
            "print(h._client_ip())\n"
            "h.client_address = ('127.0.0.1', 5555)\n"
            "h.headers = {'X-Forwarded-For': '198.51.100.9, 127.0.0.1'}\n"
            "print(h._client_ip())\n"
        )
        import subprocess
        import sys

        with open(os.path.join(self.app.code, "config.json"), "w", encoding="utf-8") as f:
            json.dump({"passcode": STRONG, "data_dir": self.app.data}, f)
        r = subprocess.run([sys.executable, "-c", probe], cwd=self.app.code, capture_output=True, text=True,
                           timeout=10)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.split(), ["203.0.113.7", "198.51.100.9"])


if __name__ == "__main__":
    unittest.main()
