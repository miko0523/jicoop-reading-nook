"""反向代理身份断言：校验前置网关签发的 HMAC 主人断言（可选验证器，默认不启用）。

适用场景：读书角挂在一个已经做了登录的反向代理/网关后面，由网关在每个请求上附一个
短时效、带签名的断言头，读书角据此认出「这是主人」。不启用时（默认口令模式）本模块
只被 import，不会被调用。

断言格式（与网关约定，字段固定、多一个少一个都拒）：
    v1.<base64url(规范 JSON)>.<base64url(HMAC-SHA256(key, "v1.<payload>"))>
    payload = {"aud", "exp", "iat", "nonce", "role", "sub"}
校验项：签名、规范 JSON、aud / sub / role 精确相等、iat 不超前 5 秒、exp 未过期、
exp - iat 恰为 ttl、nonce ≥ 12 字符；可选拒绝重放（同一 nonce 在有效期内只认一次）。
密钥只从环境变量或单独文件读（文件必须 0600），绝不进成员表、不下发前端。
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import stat
import threading
import time
from pathlib import Path

FIELDS = {"aud", "exp", "iat", "nonce", "role", "sub"}
DEFAULT_AUDIENCE = "reading-nook"
DEFAULT_ROLE = "human_owner"
DEFAULT_TTL = 60
MIN_KEY_BYTES = 32
CLOCK_SKEW = 5


def load_key(path: str) -> bytes:
    """读单独的密钥文件：必须 0600、去掉首尾空白后至少 32 字节。"""
    if not path:
        raise ValueError("identity key unavailable")
    key_path = Path(path)
    mode = stat.S_IMODE(key_path.stat().st_mode)
    if mode != 0o600:
        raise PermissionError("identity key must be 0600")
    key = key_path.read_bytes().strip()
    if len(key) < MIN_KEY_BYTES:
        raise ValueError("identity key too short")
    return key


def _decode(segment: str) -> bytes:
    if not segment or "=" in segment:
        raise ValueError("invalid base64url")
    raw = base64.urlsafe_b64decode(segment + "=" * (-len(segment) % 4))
    if base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii") != segment:
        raise ValueError("noncanonical base64url")
    return raw


def verify(token: str, key: bytes, now: int | None = None, *, subject: str,
           audience: str = DEFAULT_AUDIENCE, role: str = DEFAULT_ROLE, ttl: int = DEFAULT_TTL) -> dict:
    """校验一条断言，返回 payload；任何一项不符都抛 ValueError（不区分原因，免得给探测者提示）。"""
    try:
        version, encoded, signature = token.split(".")
        if version != "v1":
            raise ValueError
        signed = f"v1.{encoded}".encode("ascii")
        expected = hmac.new(key, signed, hashlib.sha256).digest()
        if not hmac.compare_digest(_decode(signature), expected):
            raise ValueError
        payload_bytes = _decode(encoded)
        payload = json.loads(payload_bytes)
        canonical = json.dumps(payload, ensure_ascii=True, sort_keys=True, separators=(",", ":")).encode("ascii")
        if payload_bytes != canonical:
            raise ValueError
    except Exception:
        raise ValueError("invalid identity assertion") from None
    checked_at = int(time.time()) if now is None else now
    if not isinstance(payload, dict) or set(payload) != FIELDS:
        raise ValueError("invalid identity fields")
    if payload["aud"] != audience or payload["sub"] != subject or payload["role"] != role:
        raise ValueError("wrong identity")
    if not isinstance(payload["nonce"], str) or len(payload["nonce"]) < 12:
        raise ValueError("invalid nonce")
    issued, expires = payload["iat"], payload["exp"]
    if (
        type(issued) is not int
        or type(expires) is not int
        or issued > checked_at + CLOCK_SKEW
        or expires <= checked_at
        or expires - issued != ttl
    ):
        raise ValueError("invalid assertion lifetime")
    return payload


class AssertionVerifier:
    """一份配置好的断言验证器：头名、密钥来源、期望的 aud/sub/role/ttl、是否拒绝重放。

    密钥每次校验时现读（便于轮换）；读不到、权限不对、太短一律校验失败（fail closed）。
    """

    def __init__(self, *, header: str, subject: str, audience: str = DEFAULT_AUDIENCE,
                 role: str = DEFAULT_ROLE, ttl: int = DEFAULT_TTL, key_file: str = "",
                 key_file_env: str = "", key_env: str = "", reject_replay: bool = True):
        self.header = header
        self.subject = subject
        self.audience = audience
        self.role = role
        self.ttl = ttl
        self.key_file = key_file
        self.key_file_env = key_file_env
        self.key_env = key_env
        self.reject_replay = reject_replay
        self._seen = {}  # nonce → exp；只在 reject_replay 时用
        self._seen_lock = threading.Lock()

    def load_key(self) -> bytes:
        if self.key_env:
            key = os.environ.get(self.key_env, "").strip().encode("utf-8")
            if len(key) < MIN_KEY_BYTES:
                raise ValueError("identity key unavailable or too short")
            return key
        path = self.key_file or os.environ.get(self.key_file_env, "")
        return load_key(path)

    def _remember_nonce(self, nonce: str, expires: int, now: int) -> None:
        with self._seen_lock:
            for old, old_exp in list(self._seen.items()):
                if old_exp <= now:
                    del self._seen[old]
            if nonce in self._seen:
                raise ValueError("replayed assertion")
            self._seen[nonce] = expires

    def verify_token(self, token: str, now: int | None = None) -> dict:
        checked_at = int(time.time()) if now is None else now
        payload = verify(token, self.load_key(), checked_at, subject=self.subject,
                         audience=self.audience, role=self.role, ttl=self.ttl)
        if self.reject_replay:
            self._remember_nonce(payload["nonce"], payload["exp"], checked_at)
        return payload

    def is_owner(self, headers) -> bool:
        """请求头里有合法断言 → True；缺失、畸形、过期、重放、密钥不可用一律 False。"""
        try:
            value = headers.get(self.header, "")
            if not value:
                return False
            self.verify_token(value)
            return True
        except (OSError, ValueError, PermissionError):
            return False
