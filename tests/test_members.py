# 成员表配置化：成员 id/名字/颜色由 config.json 的 members 决定，token 单独放 writer_tokens。
# 覆盖：members 解析与报错、writer_tokens 键必须在成员表里（否则拒绝启动）、
# 前端/匿名可达的接口与页面里只有成员表公开字段、绝不出现 token。
# 起服务的用例都在沙盒副本里跑子进程（自定义两位成员，id 与家用 fixture 无关），不碰真配置。
import http.client
import importlib.util
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from urllib.parse import quote

APP_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "app")
# members 是纯模块（不读 config.json）：按文件路径单独加载，不把 app/ 放进 sys.path
_spec = importlib.util.spec_from_file_location("members_under_test", os.path.join(APP_DIR, "members.py"))
members = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(members)

TOKEN_A = "tok-SECRET-marker-7a1f-alpha"
TOKEN_B = "tok-SECRET-marker-7a1f-beta"
NOTIFIER = "tok-SECRET-marker-7a1f-notifier"
SECRET_MARK = "SECRET-marker-7a1f"
TWO_MEMBERS = {
    "owner": {"name": "读者甲", "color": "#AA5500"},
    "agents": [
        {"id": "robin", "name": "知更", "short": "知", "color": "#123456", "due_reminders": True},
        {"id": "wren-2", "name": "鹪鹩", "color": "#abc"},
    ],
}


def _copy_app(tmp):
    for name in os.listdir(APP_DIR):
        if name.endswith(".py"):
            shutil.copy(os.path.join(APP_DIR, name), os.path.join(tmp, name))
    shutil.copytree(os.path.join(APP_DIR, "web"), os.path.join(tmp, "web"))


class ParseTests(unittest.TestCase):
    def test_neutral_example_parses_in_order(self):
        got = members.parse(TWO_MEMBERS)
        self.assertEqual(list(got.names), ["robin", "wren-2"])
        self.assertEqual(got.names["robin"], "知更")
        self.assertEqual(got.agents[1]["short"], "鹪", "short 缺省取名字第一个字")
        self.assertEqual(got.owner, {"name": "读者甲", "short": "读", "color": "#aa5500"})
        self.assertEqual(got.reminder_ids, ("robin",))

    def test_public_dict_has_only_public_fields(self):
        pub = members.parse(TWO_MEMBERS).public_dict()
        self.assertEqual(set(pub), {"owner", "agents"})
        self.assertEqual(set(pub["owner"]), {"id", "ids", "name", "short", "color"})
        self.assertEqual((pub["owner"]["id"], pub["owner"]["ids"]), ("owner", ["owner"]), "主人 id 缺省 owner")
        for agent in pub["agents"]:
            self.assertEqual(set(agent), {"id", "name", "short", "color"})

    def test_missing_members_means_no_agents_and_legacy_owner_name(self):
        got = members.parse(None, legacy_owner_name="老读者")
        self.assertEqual(got.agents, [])
        self.assertEqual(got.owner["name"], "老读者")
        self.assertEqual(members.parse(None).owner["name"], "我")

    def test_supports_one_to_eight_agents(self):
        for n in range(1, 9):
            raw = {"agents": [{"id": f"a{i}", "name": f"成员{i}"} for i in range(n)]}
            got = members.parse(raw)
            self.assertEqual(len(got.agents), n)
            self.assertTrue(all(members.COLOR_RE.fullmatch(a["color"]) for a in got.agents))

    def test_bad_members_rejected_with_chinese_message(self):
        bad = [
            {"agents": [{"id": "Upper", "name": "x"}]},
            {"agents": [{"id": "has space", "name": "x"}]},
            {"agents": [{"id": "a" * 33, "name": "x"}]},
            {"agents": [{"id": "-lead", "name": "x"}]},
            {"agents": [{"id": "family", "name": "x"}]},
            {"agents": [{"id": "user", "name": "x"}]},
            {"agents": [{"id": "a", "name": "x"}, {"id": "a", "name": "y"}]},
            {"agents": [{"id": "a", "name": "同名"}, {"id": "b", "name": "同名"}]},
            {"agents": [{"id": "a", "name": ""}]},
            {"agents": [{"id": "a", "name": "x", "color": "red"}]},
            {"agents": [{"id": "a", "name": "x", "color": "#12345"}]},
            {"agents": [{"id": "a", "name": "x", "token": "t"}]},
            {"agents": [{"id": "a", "name": "x", "nickname": "t"}]},
            {"agents": [{"id": "a", "name": "x", "due_reminders": "yes"}]},
            {"agents": [{"id": f"a{i}", "name": f"n{i}"} for i in range(members.MAX_AGENTS + 1)]},
            {"agents": "a,b"},
            {"owner": {"name": "x", "token": "t"}},
            {"owner": {"color": "orange"}},
            [],
        ]
        for raw in bad:
            with self.subTest(raw=raw), self.assertRaises(members.MembersConfigError) as ctx:
                members.parse(raw)
            self.assertRegex(str(ctx.exception), r"[一-鿿]")

    def test_config_example_is_neutral_and_valid(self):
        with open(os.path.join(APP_DIR, "config.example.json"), encoding="utf-8") as f:
            example = json.load(f)
        table = members.parse(example["members"])
        self.assertEqual(list(table.names), ["claude", "gpt"])
        self.assertEqual(members.check_writer_tokens(example["writer_tokens"], table), {})

    def test_writer_tokens_must_name_known_members(self):
        table = members.parse(TWO_MEMBERS)
        self.assertEqual(members.check_writer_tokens({"robin": TOKEN_A, "wren-2": ""}, table),
                         {"robin": TOKEN_A}, "空 token = 该成员暂不开机器口")
        for raw in ({"ghost": TOKEN_A}, ["robin"], {"robin": 1}, {"robin": TOKEN_A, "wren-2": TOKEN_A}):
            with self.subTest(raw=raw), self.assertRaises(members.MembersConfigError):
                members.check_writer_tokens(raw, table)


class StartupTests(unittest.TestCase):
    def _run(self, config):
        tmp = tempfile.mkdtemp(prefix="rn-members-")
        self.addCleanup(shutil.rmtree, tmp, True)
        for name in os.listdir(APP_DIR):
            if name.endswith(".py"):
                shutil.copy(os.path.join(APP_DIR, name), os.path.join(tmp, name))
        config = {"passcode": "some-strong-pass", "data_dir": os.path.join(tmp, "data"), **config}
        with open(os.path.join(tmp, "config.json"), "w", encoding="utf-8") as f:
            json.dump(config, f, ensure_ascii=False)
        return subprocess.run(
            [sys.executable, "-c", "import json, app; print(json.dumps(list(app.WRITER_NAMES)))"],
            cwd=tmp, capture_output=True, text=True, timeout=10)

    def test_unknown_writer_token_id_refuses_start(self):
        r = self._run({"members": TWO_MEMBERS, "writer_tokens": {"robin": TOKEN_A, "ghost": TOKEN_B}})
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("拒绝启动", r.stderr)
        self.assertIn("ghost", r.stderr)
        self.assertIn("成员表", r.stderr)
        self.assertNotIn(SECRET_MARK, r.stderr + r.stdout, "报错里不得带 token")

    def test_writer_tokens_without_members_refuses_start(self):
        r = self._run({"writer_tokens": {"robin": TOKEN_A}})
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("成员表", r.stderr)

    def test_bad_member_table_refuses_start(self):
        r = self._run({"members": {"agents": [{"id": "Bad Id", "name": "x"}]}})
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("members.agents[0].id", r.stderr)

    def test_notifier_token_equal_to_writer_token_refuses_start(self):
        r = self._run({"members": TWO_MEMBERS, "writer_tokens": {"robin": TOKEN_A}, "notifier_token": TOKEN_A})
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("notifier_token", r.stderr)

    def test_custom_members_start(self):
        r = self._run({"members": TWO_MEMBERS, "writer_tokens": {"robin": TOKEN_A, "wren-2": TOKEN_B}})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout), ["robin", "wren-2"])


class _LiveServer:
    """沙盒副本 + 临时数据目录起一个真实 app.py 子进程。"""

    def __init__(self, public_access, members=None, tokens=None):
        self.tmp = tempfile.mkdtemp(prefix="rn-members-live-")
        _copy_app(self.tmp)
        data = os.path.join(self.tmp, "data")
        book = os.path.join(data, "books", "样书")
        os.makedirs(os.path.join(book, "chapters"))
        os.makedirs(os.path.join(book, "annotations"))
        with open(os.path.join(book, "meta.json"), "w", encoding="utf-8") as f:
            json.dump({"title": "样书", "slug": "样书", "chapters": ["第一章"], "author": "知更",
                       "source": "writing_nook", "status": "published"}, f, ensure_ascii=False)
        with open(os.path.join(book, "chapters", "000.txt"), "w", encoding="utf-8") as f:
            f.write("第一段。\n第二段。")
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.port = s.getsockname()[1]
        config = {
            "passcode": "" if public_access else "live-test-passcode-1234",
            "public_access": public_access, "host": "127.0.0.1", "port": self.port,
            "data_dir": data, "members": members or TWO_MEMBERS,
            "writer_tokens": tokens or {"robin": TOKEN_A, "wren-2": TOKEN_B}, "notifier_token": NOTIFIER,
        }
        with open(os.path.join(self.tmp, "config.json"), "w", encoding="utf-8") as f:
            json.dump(config, f, ensure_ascii=False)
        self.proc = subprocess.Popen([sys.executable, os.path.join(self.tmp, "app.py")],
                                     stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        deadline = time.time() + 10
        while time.time() < deadline:
            try:
                socket.create_connection(("127.0.0.1", self.port), timeout=0.2).close()
                break
            except OSError:
                if self.proc.poll() is not None:
                    raise RuntimeError(self.proc.stderr.read().decode()) from None
                time.sleep(0.05)
        self.cookie = None
        if not public_access:
            status, headers, _ = self.req("POST", "/api/login",
                                          json.dumps({"passcode": "live-test-passcode-1234"}).encode())
            assert status == 200, status
            self.cookie = headers["set-cookie"].split(";")[0]

    def req(self, method, path, body=None, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        hdrs = dict(headers or {})
        if self.cookie:
            hdrs["Cookie"] = self.cookie
        conn.request(method, path, body=body, headers=hdrs)
        resp = conn.getresponse()
        data = resp.read()
        got = {k.lower(): v for k, v in resp.getheaders()}
        conn.close()
        return resp.status, got, data

    def close(self):
        self.proc.terminate()
        try:
            self.proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.proc.kill()
        self.proc.stdout.close()
        self.proc.stderr.close()
        shutil.rmtree(self.tmp, ignore_errors=True)


SLUG = quote("样书")
# 前端（新 /v2/ 与旧版内嵌页）和匿名访问者能走到的页面与接口
FRONT_PATHS = [
    "/", "/index.html", "/write", "/ds", f"/read/{SLUG}/0", "/v2/", "/v2/index.html",
    "/api/members", "/api/books", "/api/topics", "/api/progress", "/api/library",
    f"/api/chapter/{SLUG}/0", f"/api/annotations/{SLUG}", f"/api/annotations/{SLUG}/0",
    f"/api/annotations/{SLUG}/prefs", "/api/reader/unread", "/api/pending",
]


class NoTokenLeakTests(unittest.TestCase):
    """配置里的 token 设成特征串，遍历前端可达的页面/接口，特征串一个字都不许出现。"""

    def _check_server(self, server):
        for path in FRONT_PATHS:
            with self.subTest(path=path):
                status, headers, body = server.req("GET", path)
                self.assertLess(status, 500, path)
                text = body.decode("utf-8", "replace") + json.dumps(headers)
                self.assertNotIn(SECRET_MARK, text, f"{path} 泄露了 token")
        status, _, body = server.req("GET", "/api/members")
        self.assertEqual(status, 200)
        got = json.loads(body)
        self.assertEqual(got.pop("viewer"), {"can_manage": server.cookie is not None},
                         "口令会话 = 主人可管理；公开模式匿名 = 不能管理")
        self.assertEqual(got.pop("auth"), {"mode": "passcode"})
        self.assertEqual(got.pop("site"), {"name": "读书角", "home_link": None, "flip_sound_url": None},
                         "站点段只有站名、返回链接与翻页音效")
        self.assertEqual(got, {
            "owner": {"id": "owner", "ids": ["owner"], "name": "读者甲", "short": "读", "color": "#aa5500"},
            "agents": [
                {"id": "robin", "name": "知更", "short": "知", "color": "#123456"},
                {"id": "wren-2", "name": "鹪鹩", "short": "鹪", "color": "#aabbcc"},
            ],
        })
        # 旧版内嵌页的人名人色也来自成员表
        _, _, page = server.req("GET", f"/read/{SLUG}/0")
        page = page.decode()
        self.assertIn('"robin": "知更"', page)
        self.assertIn(".br.actor-wren-2{", page)
        self.assertNotIn("__MEMBER_", page)

    def test_passcode_mode_logged_in(self):
        server = _LiveServer(public_access=False)
        self.addCleanup(server.close)
        self._check_server(server)

    def test_passcode_mode_anonymous_sees_nothing(self):
        server = _LiveServer(public_access=False)
        self.addCleanup(server.close)
        server.cookie = None
        status, _, body = server.req("GET", "/api/members")
        self.assertEqual(status, 401)
        self.assertNotIn(SECRET_MARK, body.decode())

    def test_public_mode_anonymous(self):
        server = _LiveServer(public_access=True)
        self.addCleanup(server.close)
        self._check_server(server)

    def test_writer_token_identifies_member_and_unknown_is_rejected(self):
        server = _LiveServer(public_access=True)
        self.addCleanup(server.close)
        status, _, body = server.req("GET", "/api/agent/summary",
                                     headers={"Authorization": f"Bearer {TOKEN_B}"})
        self.assertEqual(status, 200, body)
        body = json.dumps({"start_key": "members-live-01", "prompt": "", "title": "知更的书",
                           "cadence": "free", "serial": False, "private": False}).encode()
        status, _, data = server.req("POST", "/api/writer/books", body,
                                     {"Authorization": f"Bearer {TOKEN_A}", "Content-Type": "application/json"})
        self.assertIn(status, (200, 201), data)
        self.assertEqual(json.loads(data)["claim"]["actor"], "robin")
        status, _, _ = server.req("GET", "/api/agent/summary",
                                  headers={"Authorization": "Bearer tok-not-a-member"})
        self.assertEqual(status, 401)

    def test_longest_member_id_can_start_book_with_long_title(self):
        """成员 id 取到上限 32 位、书名又很长时，自主开书不能因为 slug 超 80 位而失败。"""
        long_id = "a" + "b" * 31
        members = {"owner": {"name": "小读者"}, "agents": [{"id": long_id, "name": "长名成员"}]}
        server = _LiveServer(public_access=True, members=members, tokens={long_id: TOKEN_A})
        self.addCleanup(server.close)
        for n, title in enumerate(("很" * 60, "x" * 60, "短")):
            body = json.dumps({"start_key": f"members-long-{n:02d}", "prompt": "", "title": title,
                               "cadence": "free", "serial": False, "private": False}).encode()
            status, _, data = server.req("POST", "/api/writer/books", body,
                                         {"Authorization": f"Bearer {TOKEN_A}", "Content-Type": "application/json"})
            self.assertIn(status, (200, 201), data)
            slug = json.loads(data)["claim"]["book_slug"]
            self.assertLessEqual(len(slug), 80, slug)
            self.assertTrue(slug.endswith("-" + long_id), slug)


if __name__ == "__main__":
    unittest.main()
