"""主人（人类读者）鉴权：可插拔验证器 + 启动时的暴露面闸门。

两种模式，config.json 的 owner_auth 段选一种（缺省即口令模式）：

    "owner_auth": {"mode": "passcode"}
        上游原版：POST /api/login 用 passcode 换一个 HMAC 签名会话 cookie（rk，7 天），
        同 IP 连续失败限流。会话即主人。

    "owner_auth": {
        "mode": "proxy_assertion",
        "header": "X-Owner-Assertion",          # 网关附断言的请求头名
        "key_file_env": "NOOK_OWNER_ASSERTION_KEY_FILE",  # 三选一：环境变量里放密钥文件路径
        # "key_file": "/etc/reading-nook/owner.key",      #         或直接写密钥文件路径（文件须 0600）
        # "key_env": "NOOK_OWNER_ASSERTION_KEY",          #         或环境变量里直接放密钥
        "subject": "owner",                     # 断言 sub 必须等于它；缺省 = members.owner.id
        "audience": "reading-nook", "role": "human_owner", "ttl": 60,
        "reject_replay": true,                  # 同一 nonce 有效期内只认一次
        "csrf_cookie": "", "csrf_header": ""    # 可选：网关自己做 CSRF 时，前端从这个 cookie
                                                # 取值放进这个请求头（读书角本身不校验它）
    }
        读书角挂在已经做了登录的反向代理后面：每个请求由网关附一个短时效签名断言，
        验过即主人；/api/login 关闭。密钥只从环境变量或单独文件读，不进成员表、不下发前端。

public_access（匿名可读）与这里正交：public_access=true 时所有人可读，写操作仍只给主人。

暴露面闸门（parse 时检查，不满足就抛 OwnerAuthConfigError，app.py 打印后拒绝启动）：
- host 不是回环地址时必须有真实认证：口令模式下口令 ≥ MIN_REMOTE_PASSCODE 位且不是已知弱口令，
  或启用 proxy_assertion 且密钥当下可读。public_access=true 也不例外（不允许无认证地直接对外）。
"""
import ipaddress
import re

import owner_assertion

MODES = ("passcode", "proxy_assertion")
HEADER_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9-]{0,63}$")
COOKIE_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
ENV_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,127}$")
MIN_REMOTE_PASSCODE = 12
WEAK_PASSCODES = frozenset({"0000", "1234", "123456", "12345678", "password", "passcode"})
_PASSCODE_KEYS = frozenset({"mode"})
_PROXY_KEYS = frozenset({
    "mode", "header", "key_file", "key_file_env", "key_env", "subject", "audience", "role", "ttl",
    "reject_replay", "csrf_cookie", "csrf_header",
})


class OwnerAuthConfigError(ValueError):
    """owner_auth 配置不合法或暴露面不安全；消息是给人看的中文。"""


def is_loopback_host(host):
    """监听地址是不是只有本机能连：localhost / 127.0.0.0/8 / ::1。空串与 0.0.0.0 都不是。"""
    host = str(host or "").strip().strip("[]")
    if host.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


class OwnerAuth:
    """解析后的主人鉴权配置（只读）。verifier 只在 proxy_assertion 模式下存在。"""

    def __init__(self, mode, verifier=None, csrf_cookie="", csrf_header=""):
        self.mode = mode
        self.verifier = verifier
        self.csrf_cookie = csrf_cookie
        self.csrf_header = csrf_header

    @property
    def login_enabled(self):
        return self.mode == "passcode"

    def public_dict(self):
        """给前端的形状：只有模式和（可选的）CSRF cookie/头名，绝不带密钥或其来源。"""
        out = {"mode": self.mode}
        if self.csrf_cookie and self.csrf_header:
            out["csrf_cookie"] = self.csrf_cookie
            out["csrf_header"] = self.csrf_header
        return out

    def assertion_ok(self, headers):
        return bool(self.verifier) and self.verifier.is_owner(headers)


def _str(raw, key, default, pattern, where):
    value = raw.get(key, default)
    if not isinstance(value, str) or (value and not pattern.fullmatch(value)):
        raise OwnerAuthConfigError(f"{where}.{key} 格式不对")
    return value


def _parse_proxy(raw, owner_id):
    where = "owner_auth"
    unknown = sorted(set(raw) - _PROXY_KEYS)
    if unknown:
        raise OwnerAuthConfigError(f"{where} 有不认识的字段：{', '.join(unknown)}")
    header = _str(raw, "header", "X-Owner-Assertion", HEADER_RE, where)
    if not header:
        raise OwnerAuthConfigError(f"{where}.header 不能为空")
    key_file = raw.get("key_file", "")
    if not isinstance(key_file, str):
        raise OwnerAuthConfigError(f"{where}.key_file 必须是字符串（密钥文件路径）")
    key_file_env = _str(raw, "key_file_env", "", ENV_RE, where)
    key_env = _str(raw, "key_env", "", ENV_RE, where)
    if sum(bool(v) for v in (key_file, key_file_env, key_env)) != 1:
        raise OwnerAuthConfigError(
            f"{where} 的密钥来源 key_file / key_file_env / key_env 必须恰好配一个（密钥本身不能写进 config.json）")
    subject = raw.get("subject", owner_id)
    audience = raw.get("audience", owner_assertion.DEFAULT_AUDIENCE)
    role = raw.get("role", owner_assertion.DEFAULT_ROLE)
    for key, value in (("subject", subject), ("audience", audience), ("role", role)):
        if not isinstance(value, str) or not value or len(value) > 128:
            raise OwnerAuthConfigError(f"{where}.{key} 必须是 1–128 位的字符串")
    ttl = raw.get("ttl", owner_assertion.DEFAULT_TTL)
    if type(ttl) is not int or not 10 <= ttl <= 600:
        raise OwnerAuthConfigError(f"{where}.ttl 必须是 10–600 之间的整数秒")
    reject_replay = raw.get("reject_replay", True)
    if not isinstance(reject_replay, bool):
        raise OwnerAuthConfigError(f"{where}.reject_replay 必须是 true/false")
    csrf_cookie = _str(raw, "csrf_cookie", "", COOKIE_RE, where)
    csrf_header = _str(raw, "csrf_header", "", HEADER_RE, where)
    if bool(csrf_cookie) != bool(csrf_header):
        raise OwnerAuthConfigError(f"{where}.csrf_cookie 与 csrf_header 要么都配、要么都不配")
    verifier = owner_assertion.AssertionVerifier(
        header=header, subject=subject, audience=audience, role=role, ttl=ttl,
        key_file=key_file, key_file_env=key_file_env, key_env=key_env, reject_replay=reject_replay)
    try:
        verifier.load_key()
    except (OSError, ValueError, PermissionError) as exc:
        # 报错只说哪一类问题，不带路径以外的任何密钥信息
        raise OwnerAuthConfigError(
            f"{where} 的断言密钥读不到或不合格（{type(exc).__name__}：文件须存在、权限 0600、至少 "
            f"{owner_assertion.MIN_KEY_BYTES} 字节）") from None
    return OwnerAuth("proxy_assertion", verifier, csrf_cookie, csrf_header)


def parse(raw, *, owner_id, passcode, public_access, host):
    """config.json 的 owner_auth 段 + 口令/公开/监听地址 → OwnerAuth；不安全或不合法抛错。"""
    if raw is None:
        raw = {"mode": "passcode"}
    if not isinstance(raw, dict):
        raise OwnerAuthConfigError("owner_auth 必须是对象")
    mode = raw.get("mode", "passcode")
    if mode not in MODES:
        raise OwnerAuthConfigError(f"owner_auth.mode 只能是 {' / '.join(MODES)}")
    loopback = is_loopback_host(host)
    if mode == "proxy_assertion":
        return _parse_proxy(raw, owner_id)

    unknown = sorted(set(raw) - _PASSCODE_KEYS)
    if unknown:
        raise OwnerAuthConfigError(f"owner_auth 有不认识的字段：{', '.join(unknown)}")
    if not public_access and (not passcode or passcode == "0000"):
        # 与旧版同口径：本机部署只拦空口令和已知默认值 0000（少于 8 位由 app.py 另行警告）
        raise OwnerAuthConfigError("口令缺失或是已知默认值 0000。请在 config.json 设置高熵口令")
    if not loopback and (len(passcode) < MIN_REMOTE_PASSCODE or passcode in WEAK_PASSCODES):
        raise OwnerAuthConfigError(
            f"host={host} 不是回环地址，外部可以直连，必须先配置真实认证："
            f"口令至少 {MIN_REMOTE_PASSCODE} 位（public_access=true 也一样），"
            "或启用 owner_auth.mode=proxy_assertion；只想本机/反代访问请把 host 设为 127.0.0.1")
    return OwnerAuth("passcode")
