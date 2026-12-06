"""反向代理断言验证器（owner_auth.mode=proxy_assertion）+ 公开只读 + 主人批注归属。

签名、规范 JSON、aud/sub/role、过期/超前、重放、密钥文件权限、主体不符、断言头名可配、
匿名写一律 401、主人批注（含 legacy_ids 历史 id）可改删；可选 CSRF cookie/头名只在配置了时下发前端。
"""

import atexit
import base64
import hashlib
import hmac
import http.client
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
import uuid
from pathlib import Path

from member_fixture import LEGACY_OWNER_ID, TEST_MEMBERS

FIRST_AGENT = TEST_MEMBERS["agents"][0]["id"]

APP_DIR = Path(__file__).resolve().parents[1] / "app"
WEB_DIR = APP_DIR / "web"
SANDBOX = Path(tempfile.mkdtemp(prefix="rn-proxy-assert-app-"))
for file in APP_DIR.glob("*.py"):
    shutil.copy(file, SANDBOX / file.name)
(SANDBOX / "config.json").write_text(
    json.dumps({"passcode": "synthetic-sso3-passcode", "host": "127.0.0.1", "members": TEST_MEMBERS}),
    encoding="utf-8",
)
sys.path.insert(0, str(SANDBOX))
atexit.register(shutil.rmtree, SANDBOX, True)

import owner_assertion  # noqa: E402
import owner_auth  # noqa: E402
import web_static  # noqa: E402

import app  # noqa: E402


def encode(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).rstrip(b"=").decode("ascii")


def signed_assertion(key: bytes, payload: dict) -> str:
    raw = json.dumps(payload, ensure_ascii=True, sort_keys=True, separators=(",", ":")).encode("ascii")
    encoded = encode(raw)
    signature = hmac.new(key, f"v1.{encoded}".encode(), hashlib.sha256).digest()
    return f"v1.{encoded}.{encode(signature)}"


HEADER = "X-Owner-Assertion"


class _ServerBase(unittest.TestCase):
    """进程内起一个 Handler：public_access=true + 断言验证器；子类决定 owner_auth 配置。"""

    owner_auth_extra: dict = {}

    @classmethod
    def setUpClass(cls):
        cls.original_public_access = app.PUBLIC_ACCESS
        cls.original_owner_auth = app.OWNER_AUTH
        cls.original_web_dir = web_static.WEB_DIR
        # 数据路径类的模块全局在 tearDownClass 里还原，避免临时目录删掉后污染后面跑的测试文件
        cls.original_paths = [(mod, name, getattr(mod, name)) for mod, name in (
            (app, "DATA_DIR"), (app, "BOOKS_DIR"), (app, "PROGRESS_FILE"), (app, "LIBRARY_FILE"),
            (app, "TOPICS_DIR"), (app, "DRAFTS_DIR"), (app, "WRITING_EVENTS_FILE"), (app, "WRITER_TOKENS"),
            (app.annotation_events, "EVENTS_FILE"), (app.annotation_targets, "PREFS_FILE"),
            (app.reader_state, "SEEN_FILE"))]
        cls.tmp = Path(tempfile.mkdtemp(prefix="rn-proxy-assert-data-"))
        cls.key = b"synthetic-only-sso3-test-key-32-bytes"
        cls.key_file = cls.tmp / "reader_assertion.test.key"
        cls.key_file.write_bytes(cls.key)
        cls.key_file.chmod(0o600)
        cls.header = cls.owner_auth_extra.get("header", HEADER)
        app.OWNER_AUTH = owner_auth.parse(
            {"mode": "proxy_assertion", "header": cls.header, "key_file": str(cls.key_file),
             **cls.owner_auth_extra},
            owner_id=app.MEMBERS.owner_id, passcode="", public_access=True, host="127.0.0.1")
        web_static.WEB_DIR = str(cls.tmp / "web")
        shutil.copytree(WEB_DIR, web_static.WEB_DIR, ignore=shutil.ignore_patterns("covers", "fonts"))
        synthetic_cover = Path(web_static.WEB_DIR) / "covers" / "synthetic"
        synthetic_cover.mkdir(parents=True)
        png = base64.b64decode(
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+/p6sAAAAASUVORK5CYII="
        )
        (synthetic_cover / "cover.png").write_bytes(png)
        (synthetic_cover / "spine.png").write_bytes(png)
        app.PUBLIC_ACCESS = True
        app.DATA_DIR = str(cls.tmp)
        app.BOOKS_DIR = str(cls.tmp / "books")
        app.PROGRESS_FILE = str(cls.tmp / "progress.json")
        app.LIBRARY_FILE = str(cls.tmp / "library.json")
        app.TOPICS_DIR = str(cls.tmp / "topics")
        app.DRAFTS_DIR = str(cls.tmp / "drafts")
        app.WRITING_EVENTS_FILE = str(cls.tmp / "writing_events.json")
        app.annotation_events.EVENTS_FILE = str(cls.tmp / "annotation_events.json")
        app.annotation_targets.PREFS_FILE = str(cls.tmp / "annotation_prefs.json")
        app.reader_state.SEEN_FILE = str(cls.tmp / "reader_seen.json")
        app.WRITER_TOKENS = {FIRST_AGENT: "synthetic-writer-token"}
        os.makedirs(app.BOOKS_DIR, exist_ok=True)
        os.makedirs(app.TOPICS_DIR, exist_ok=True)
        os.makedirs(app.DRAFTS_DIR, exist_ok=True)
        cls.server = app.ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        app.PUBLIC_ACCESS = cls.original_public_access
        app.OWNER_AUTH = cls.original_owner_auth
        web_static.WEB_DIR = cls.original_web_dir
        for mod, name, value in cls.original_paths:
            setattr(mod, name, value)
        cls.key_file.unlink(missing_ok=True)
        shutil.rmtree(cls.tmp, ignore_errors=True)

    @classmethod
    def request(cls, method, path, body=None, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", cls.port, timeout=10)
        conn.request(method, path, body, headers or {})
        response = conn.getresponse()
        result = response.status, dict(response.getheaders()), response.read()
        conn.close()
        return result

    @classmethod
    def payload(cls, **updates):
        now = int(time.time())
        result = {
            "aud": "reading-nook",
            "exp": now + 60,
            "iat": now,
            "nonce": f"synthetic-{uuid.uuid4().hex}",  # 每次新 nonce：验证器默认拒绝重放
            "role": "human_owner",
            "sub": app.MEMBERS.owner_id,
        }
        result.update(updates)
        return result

    @classmethod
    def owner_headers(cls, **changes):
        token = signed_assertion(cls.key, cls.payload(**changes))
        return {cls.header: token}

    def verify(self, token, key=None, now=None, **kw):
        kw.setdefault("subject", app.MEMBERS.owner_id)
        return owner_assertion.verify(token, key or self.key, now, **kw)


class ProxyAssertionTests(_ServerBase):
    def test_assertion_exact_owner_audience_lifetime_and_key_mode(self):
        payload = self.verify(signed_assertion(self.key, self.payload()))
        self.assertEqual((payload["sub"], payload["role"], payload["aud"]),
                         (app.MEMBERS.owner_id, "human_owner", "reading-nook"))
        now = int(time.time())
        self.verify(signed_assertion(self.key, self.payload(iat=now + 5, exp=now + 65)), now=now)
        bad = (
            self.payload(aud="other"),
            self.payload(sub="someone-else"),                       # 主体不符
            self.payload(sub=LEGACY_OWNER_ID),                      # 历史 id 不能当断言主体（主体只认配置的 subject）
            self.payload(role="reader"),
            self.payload(exp=int(time.time()) - 1, iat=int(time.time()) - 61),  # 过期
            self.payload(iat=int(time.time()) + 6, exp=int(time.time()) + 66),  # 超前
            self.payload(exp=int(time.time()) + 120),               # 寿命不等于 ttl
            self.payload(nonce="short"),
            self.payload(extra=True),
        )
        for item in bad:
            with self.subTest(payload=item), self.assertRaises(ValueError):
                self.verify(signed_assertion(self.key, item))
        reversed_payload = dict(reversed(list(self.payload().items())))
        noncanonical = encode(json.dumps(reversed_payload, ensure_ascii=True, separators=(",", ":")).encode("ascii"))
        signature = encode(hmac.new(self.key, f"v1.{noncanonical}".encode(), hashlib.sha256).digest())
        with self.assertRaises(ValueError):
            self.verify(f"v1.{noncanonical}.{signature}")
        with self.assertRaises(ValueError):
            self.verify(signed_assertion(self.key, self.payload()), key=b"different-synthetic-key")
        token = signed_assertion(self.key, self.payload())
        with self.assertRaises(ValueError):
            self.verify(token[:-1] + ("A" if token[-1] != "A" else "B"))
        self.key_file.chmod(0o644)
        with self.assertRaises(PermissionError):
            owner_assertion.load_key(str(self.key_file))
        self.assertFalse(app.OWNER_AUTH.assertion_ok(self.owner_headers()), "密钥文件权限不对时 fail closed")
        self.key_file.chmod(0o600)

    def test_replay_is_rejected_by_default_and_configurable(self):
        verifier = owner_assertion.AssertionVerifier(
            header=HEADER, subject=app.MEMBERS.owner_id, key_file=str(self.key_file))
        token = signed_assertion(self.key, self.payload())
        verifier.verify_token(token)
        with self.assertRaises(ValueError):
            verifier.verify_token(token)
        # 服务里同一个断言第二次来也不认
        headers = self.owner_headers()
        body = b'{"prompt":"synthetic replay"}'
        self.assertEqual(self.request("POST", "/api/topics", body, {**headers, "Content-Type": "application/json"})[0], 201)
        self.assertEqual(self.request("POST", "/api/topics", body, {**headers, "Content-Type": "application/json"})[0], 401)
        lenient = owner_assertion.AssertionVerifier(
            header=HEADER, subject=app.MEMBERS.owner_id, key_file=str(self.key_file), reject_replay=False)
        lenient.verify_token(token)
        lenient.verify_token(token)

    def test_header_name_and_subject_come_from_config(self):
        self.assertEqual(app.OWNER_AUTH.verifier.header, HEADER)
        token = signed_assertion(self.key, self.payload())
        # 断言放在别的头名下不算数
        status, _, _ = self.request("POST", "/api/topics", b'{"prompt":"x"}',
                                    {"X-Other-Identity": token, "Content-Type": "application/json"})
        self.assertEqual(status, 401)
        status, _, raw = self.request("GET", "/api/members", headers=self.owner_headers())
        got = json.loads(raw)
        self.assertEqual(got["viewer"], {"can_manage": True})
        self.assertEqual(got["auth"], {"mode": "proxy_assertion"})
        self.assertNotIn(str(self.key_file), raw.decode())
        self.assertNotIn(self.key.decode(), raw.decode())
        self.assertEqual(json.loads(self.request("GET", "/api/members")[2])["viewer"], {"can_manage": False})
        self.assertEqual(self.request("POST", "/api/login", b'{"passcode":"x"}')[0], 404, "断言模式不开口令登录")

    def test_public_reads_work_and_human_writes_fail_closed(self):
        status, _, page = self.request("GET", "/v2/")
        self.assertEqual(status, 200)
        self.assertIn(b"js/app.bundle.js", page)
        self.assertEqual(self.request("GET", "/api/books")[0], 200)
        blocked = (
            ("POST", "/api/topics", b'{"prompt":"synthetic"}'),
            ("POST", "/api/progress", b"{}"),
            ("POST", "/api/library", b"{}"),
            ("POST", "/api/reader/seen", b"{}"),
            ("POST", "/api/annotations/synthetic/0", b"{}"),
            ("POST", "/api/upload", b""),
            ("POST", "/api/bg", b""),
            ("PUT", "/api/annotations/synthetic/0?id=deadbeef", b"{}"),
            ("DELETE", "/api/annotations/synthetic/0?id=deadbeef", None),
            ("DELETE", "/api/books/synthetic", None),
        )
        for method, path, body in blocked:
            self.assertEqual(self.request(method, path, body)[0], 401, f"{method} {path}")
        for token in ("forged", signed_assertion(self.key, self.payload(aud="other")),
                      signed_assertion(self.key, self.payload(sub="someone-else"))):
            status, _, _ = self.request(
                "POST",
                "/api/topics",
                b'{"prompt":"synthetic"}',
                {HEADER: token, "Content-Type": "application/json"},
            )
            self.assertEqual(status, 401)

    def test_owner_upload_and_owned_annotation_create_edit_delete(self):
        body = "第一章\nsynthetic chapter text".encode()
        status, _, raw = self.request(
            "POST",
            "/api/upload",
            body,
            {**self.owner_headers(), "X-Filename": "synthetic-book.txt"},
        )
        self.assertEqual(status, 200, raw)
        slug = json.loads(raw)["slug"]
        status, _, raw = self.request(
            "POST",
            f"/api/annotations/{slug}/0",
            b'{"anchor":"synthetic","note":"first"}',
            {**self.owner_headers(), "Content-Type": "application/json"},
        )
        self.assertEqual(status, 200, raw)
        items = json.loads(self.request("GET", f"/api/annotations/{slug}/0")[2])
        self.assertEqual(items[0]["owner"], app.MEMBERS.owner_id, "新批注只写当前主人 id")
        annotation_id = items[0]["id"]
        status, _, _ = self.request(
            "PUT",
            f"/api/annotations/{slug}/0?id={annotation_id}",
            b'{"note":"edited"}',
            {**self.owner_headers(), "Content-Type": "application/json"},
        )
        self.assertEqual(status, 200)
        items = json.loads(self.request("GET", f"/api/annotations/{slug}/0")[2])
        self.assertEqual(items[0]["note"], "edited")
        status, _, _ = self.request(
            "DELETE", f"/api/annotations/{slug}/0?id={annotation_id}", headers=self.owner_headers()
        )
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(self.request("GET", f"/api/annotations/{slug}/0")[2]), [])

    def test_historical_annotation_cannot_be_claimed_or_mutated(self):
        slug = "synthetic-history"
        book = Path(app.BOOKS_DIR) / slug
        (book / "annotations").mkdir(parents=True)
        (book / "chapters").mkdir()
        (book / "meta.json").write_text(json.dumps({"title": "Synthetic", "chapters": ["1"]}))
        (book / "annotations" / "000.json").write_text(
            json.dumps([{"id": "deadbeef", "who": "user", "note": "synthetic old note"}])
        )
        status, _, _ = self.request(
            "PUT",
            f"/api/annotations/{slug}/0?id=deadbeef",
            b'{"note":"x"}',
            {**self.owner_headers(), "Content-Type": "application/json"},
        )
        self.assertEqual(status, 403)
        status, _, _ = self.request("DELETE", f"/api/annotations/{slug}/0?id=deadbeef", headers=self.owner_headers())
        self.assertEqual(status, 403)

    def test_legacy_owner_id_annotation_is_owner_but_not_rewritten(self):
        """落盘旧批注 owner 是历史 id（legacy_ids）：读取时等价识别为主人，可改可删；没改的条目字节不变。"""
        slug = "synthetic-legacy-owner"
        book = Path(app.BOOKS_DIR) / slug
        (book / "annotations").mkdir(parents=True)
        (book / "chapters").mkdir()
        (book / "chapters" / "000.txt").write_text("synthetic")
        (book / "meta.json").write_text(json.dumps({"title": "Synthetic", "chapters": ["1"]}))
        items = [
            {"id": "aaaa0001", "who": "user", "note": "legacy a", "owner": LEGACY_OWNER_ID},
            {"id": "aaaa0002", "who": "user", "note": "legacy b", "owner": LEGACY_OWNER_ID},
            {"id": "aaaa0003", "who": "user", "note": "stranger", "owner": "not-the-owner"},
        ]
        path = book / "annotations" / "000.json"
        path.write_text(json.dumps(items))
        members_view = json.loads(self.request("GET", "/api/members")[2])
        self.assertEqual(members_view["owner"]["ids"], [app.MEMBERS.owner_id, LEGACY_OWNER_ID])
        status, _, _ = self.request(
            "PUT", f"/api/annotations/{slug}/0?id=aaaa0001", b'{"note":"edited"}',
            {**self.owner_headers(), "Content-Type": "application/json"})
        self.assertEqual(status, 200)
        saved = json.loads(path.read_text())
        self.assertEqual(saved[0]["note"], "edited")
        self.assertEqual(saved[0]["owner"], LEGACY_OWNER_ID, "历史 owner 值不被改写")
        self.assertEqual(saved[1], items[1])
        status, _, _ = self.request("PUT", f"/api/annotations/{slug}/0?id=aaaa0003", b'{"note":"x"}',
                                    {**self.owner_headers(), "Content-Type": "application/json"})
        self.assertEqual(status, 403, "owner 既不是当前 id 也不在 legacy_ids：不是主人的")
        status, _, _ = self.request("DELETE", f"/api/annotations/{slug}/0?id=aaaa0002", headers=self.owner_headers())
        self.assertEqual(status, 200)
        self.assertEqual([item["id"] for item in json.loads(path.read_text())], ["aaaa0001", "aaaa0003"])

    def test_removed_legacy_redirect_key_is_rejected(self):
        """旧版的 owner_auth.legacy_redirect（旧域名迁移）已移除：再写这个键按不认识的字段拒绝启动。"""
        with self.assertRaises(owner_auth.OwnerAuthConfigError) as caught:
            owner_auth.parse(
                {"mode": "proxy_assertion", "key_file": str(self.key_file),
                 "legacy_redirect": {"mount_header": "X-Mount", "mount_value": "reader"}},
                owner_id=app.MEMBERS.owner_id, passcode="", public_access=True, host="127.0.0.1")
        self.assertIn("legacy_redirect", str(caught.exception))
        self.assertFalse(hasattr(app.OWNER_AUTH, "maybe_legacy_redirect"))

    def test_machine_bearer_contract_stays_independent(self):
        status, _, _ = self.request(
            "GET", "/api/agent/books", headers={"Authorization": "Bearer synthetic-writer-token"}
        )
        self.assertEqual(status, 200)
        self.assertEqual(self.request("GET", "/api/agent/books")[0], 401)



class CsrfNamesTests(_ServerBase):
    """网关自己做 CSRF 时：cookie/头名经 /api/members 的 auth 段下发前端；读书角本身不校验它。"""

    owner_auth_extra = {
        "header": "X-Gateway-Identity",
        "csrf_cookie": "gateway_owner_csrf", "csrf_header": "X-Gateway-CSRF",
    }

    def test_csrf_names_are_published_to_frontend_only_when_configured(self):
        got = json.loads(self.request("GET", "/api/members")[2])
        self.assertEqual(got["auth"], {"mode": "proxy_assertion", "csrf_cookie": "gateway_owner_csrf",
                                       "csrf_header": "X-Gateway-CSRF"})


if __name__ == "__main__":
    unittest.main()
