#!/usr/bin/env python3
"""公开发布前的敏感信息扫描（只报位置和类别，不打印命中的值）。

用法（仓库根目录）：
    python3 tools/scan_private.py [根目录] [--terms-file 私有词表]

扫整个工作树（跳过 .git、缓存目录和二进制文件；在 git 仓库里时只扫会进仓库的文件——已跟踪的加上
未被 .gitignore 忽略的新文件，本机 config.json、数据目录这类被忽略的文件不扫），按类别找：
  secret       看起来像密钥/令牌/口令的字符串（常见厂商前缀、私钥块、JWT、高熵的赋值）
  key-path     SSH 私钥路径
  ip           IPv4 地址
  domain       域名（URL 里的主机名、邮箱以外的裸域名）
  email        邮箱地址
  abs-path     绝对路径（/Users/…、/home/…、/opt/…、/var/…、/root/…）
  term         私有词表里的词（人名、内部系统名等；词表不进仓库，见下）

私有词表：人名、家里系统名这类词本身就不该出现在公开仓库里，所以不写进本脚本。
用 --terms-file 或环境变量 SCAN_PRIVATE_TERMS 指向仓库外的一个文本文件（一行一个词，# 开头是注释，
匹配不分大小写）。没给词表时 term 类别不检查，其余类别照常。

白名单见下面的 ALLOW_* 表，每一项都写了理由。发现问题退出码 1，干净退出码 0。
输出只有「文件:行  类别」和白名单之外的命中计数，绝不回显命中的原文。
"""
import argparse
import ipaddress
import math
import os
import re
import subprocess
import sys

SKIP_DIRS = {".git", "__pycache__", ".pytest_cache", ".ruff_cache", "node_modules", ".venv"}
MAX_BYTES = 8 * 1024 * 1024

# ---------- 白名单（每项写理由） ----------
ALLOW_HOSTS = {
    "localhost": "本机回环",
    "127.0.0.1": "本机回环",
    "0.0.0.0": "监听地址的说明文字",
    "example.com": "RFC 2606 保留的示例域名",
    "example.org": "RFC 2606 保留的示例域名",
    "example.net": "RFC 2606 保留的示例域名",
    "www.w3.org": "SVG/XML 命名空间标识（xmlns），不是网络访问",
    "api.deepseek.com": "可选 DeepSeek 功能的官方 API 地址（deepseek_enabled=false 时不访问）",
    "www.idpf.org": "EPUB 规范的 XML 命名空间标识（测试造最小 epub 用）",
    "purl.org": "Dublin Core 元数据的 XML 命名空间标识（epub）",
    "www.daisy.org": "NCX 目录的 XML 命名空间标识（epub）",
    "img.shields.io": "上游 README 里的徽章图片",
    "github.com": "只允许上游与致谢对象的仓库路径，见 ALLOW_URL_PREFIXES",
}
ALLOW_HOST_SUFFIXES = (
    (".example.com", "RFC 2606 示例域名的子域"),
    (".example", "RFC 2606 保留顶级域 .example（测试里的假地址）"),
    (".invalid", "RFC 2606 保留顶级域 .invalid（测试里的反例地址）"),
    (".test", "RFC 2606 保留顶级域 .test"),
)
# github.com 只放行这些前缀；其余 github 地址照样报
ALLOW_URL_PREFIXES = (
    ("github.com/zzyyksl/reading-nook", "上游项目出处（MIT，需署名）"),
    ("github.com/meowmana/coread", "纸纹与透印设计想法的致谢出处（MIT，见 NOTICE）"),
)
ALLOW_IP_NETS = (
    ("127.0.0.0/8", "本机回环"),
    ("0.0.0.0/32", "监听地址的说明文字"),
    ("192.0.2.0/24", "RFC 5737 文档专用地址（测试里的假客户端）"),
    ("198.51.100.0/24", "RFC 5737 文档专用地址"),
    ("203.0.113.0/24", "RFC 5737 文档专用地址"),
)
ALLOW_EMAIL_DOMAINS = {
    "example.com": "RFC 2606 示例域名",
    "users.noreply.github.com": "GitHub 提供的匿名提交邮箱格式",
}
ALLOW_ABS_PATH_PREFIXES = (
    ("/opt/reading-nook", "deploy/ 里 systemd 示例的代码目录占位路径"),
    ("/var/lib/reading-nook", "deploy/ 里示例的数据目录占位路径"),
    ("/var/backups/reading-nook", "deploy/ 里备份脚本示例的备份目录"),
    ("/var/tmp/reading-nook-restore-check", "deploy/ 里备份脚本恢复演练用的临时目录"),
)
ALLOW_ABS_PATHS_EXACT = {
    "/var/lib": "deploy/ 里备份脚本 tar -C 的父目录",
}
# 整个文件放行的类别（文件里写的是规则本身，不是数据）；secret 与 term 永不放行
ALLOW_FILE_KINDS = {
    "tools/scan_private.py": ({"domain", "abs-path", "key-path", "ip", "email"}, "扫描器自身的规则与白名单表"),
}
# 测试里的合成凭据都带这些词之一，高熵赋值检查遇到就放行
SYNTHETIC_MARKERS = ("test", "synthetic", "fixture", "example", "dummy", "fake", "marker", "sample", "placeholder")

# ---------- 规则 ----------
SECRET_PATTERNS = (
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"\bsk-(?:ant-|proj-)?[A-Za-z0-9_-]{20,}"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{30,}"),
    re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b"),
    re.compile(r"\b\d{8,10}:AA[0-9A-Za-z_-]{30,}\b"),  # 聊天机器人 token 形状
    re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}"),
)
ASSIGN_RE = re.compile(
    r"(?i)(?:api[_-]?key|secret|token|passcode|password|passwd|private[_-]?key)[\"']?\s*[:=]\s*[\"']([^\"'\s]{16,})[\"']")
KEY_PATH_RE = re.compile(r"(?:\.ssh/|\bid_(?:rsa|ed25519|ecdsa|dsa)\b)")
IPV4_RE = re.compile(r"(?<![\w.])(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})(?![\w.])")
URL_RE = re.compile(r"\b[a-zA-Z][a-zA-Z0-9+.-]*://([^/\s\"'`<>)\]}]+)([^\s\"'`<>)\]}]*)")
EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@([A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,})\b")
BARE_DOMAIN_RE = re.compile(
    r"(?<![\w./@-])((?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+(?:com|net|org|xyz|io|cn|ai|dev|cloud))(?![\w-])",
    re.IGNORECASE)
ABS_PATH_RE = re.compile(r"(?<![\w.~-])/(?:Users|home|opt|var|root)/[^\s\"'`<>)\]},;]*")


def entropy(value):
    counts = {}
    for ch in value:
        counts[ch] = counts.get(ch, 0) + 1
    return -sum(c / len(value) * math.log2(c / len(value)) for c in counts.values())


def ip_allowed(text):
    try:
        ip = ipaddress.ip_address(text)
    except ValueError:
        return False
    return any(ip in ipaddress.ip_network(net) for net, _why in ALLOW_IP_NETS)


def host_allowed(host):
    host = host.lower().rsplit("@", 1)[-1].split(":", 1)[0].strip("[]")
    if "." not in host or not re.search(r"[a-z0-9]", host):
        return True  # 单段名字（如 ftp://x/）或占位的 https://... 不是真域名
    if ip_allowed(host):
        return True
    if host in ALLOW_HOSTS and host != "github.com":
        return True
    return any(host.endswith(suffix) for suffix, _why in ALLOW_HOST_SUFFIXES)


def prefix_allowed(host_and_path):
    """不带协议的「主机/路径」是否落在 ALLOW_URL_PREFIXES 里（前缀后面不能紧跟名字字符，如 -fork）。"""
    for prefix, _why in ALLOW_URL_PREFIXES:
        nxt = host_and_path[len(prefix):len(prefix) + 1]
        if host_and_path.lower().startswith(prefix) and not re.fullmatch(r"[A-Za-z0-9_-]", nxt):
            return True
    return False


def url_allowed(host, rest, full):
    if host_allowed(host):
        return True
    return prefix_allowed(full.split("://", 1)[1])


def load_terms(path):
    if not path:
        return []
    terms = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line and not line.startswith("#"):
                terms.append(line.lower())
    return terms


def scan_line(line, terms):
    """一行文字 → 命中的类别列表（同一类别一行只记一次）。"""
    found = []
    if any(p.search(line) for p in SECRET_PATTERNS):
        found.append("secret")
    else:
        for m in ASSIGN_RE.finditer(line):
            value = m.group(1)
            if any(word in value.lower() for word in SYNTHETIC_MARKERS):
                continue
            if len(value) >= 20 and entropy(value) >= 3.5:
                found.append("secret")
                break
    if KEY_PATH_RE.search(line):
        found.append("key-path")
    for m in IPV4_RE.finditer(line):
        octets = [int(x) for x in m.groups()]
        if all(o <= 255 for o in octets) and not ip_allowed(m.group(0)):
            found.append("ip")
            break
    url_hosts = set()
    for m in URL_RE.finditer(line):
        host = m.group(1).rsplit("@", 1)[-1].split(":", 1)[0].lower()
        url_hosts.add(host)
        if not url_allowed(host, m.group(2), m.group(0)):
            found.append("domain")
            break
    email_domains = set()
    for m in EMAIL_RE.finditer(line):
        domain = m.group(1).lower()
        email_domains.add(domain)
        if domain not in ALLOW_EMAIL_DOMAINS:
            found.append("email")
            break
    if "domain" not in found:
        for m in BARE_DOMAIN_RE.finditer(line):
            host = m.group(1).lower()
            if host in url_hosts or host in email_domains or host_allowed(host):
                continue
            if prefix_allowed(line[m.start(1):]):
                continue
            found.append("domain")
            break
    for m in ABS_PATH_RE.finditer(line):
        if m.group(0) in ALLOW_ABS_PATHS_EXACT:
            continue
        if not any(m.group(0).startswith(prefix) for prefix, _why in ALLOW_ABS_PATH_PREFIXES):
            found.append("abs-path")
            break
    low = line.lower()
    if any(term in low for term in terms):
        found.append("term")
    return found


def git_files(root):
    """在 git 工作树里：已跟踪 + 未忽略的新文件（相对路径）；不是 git 仓库或没装 git 返回 None。"""
    try:
        run = subprocess.run(["git", "-C", root, "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
                             capture_output=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return None
    if run.returncode != 0:
        return None
    return sorted({p for p in run.stdout.decode("utf-8", "replace").split("\0") if p})


def iter_files(root):
    listed = git_files(root)
    if listed is not None:
        for rel in listed:
            path = os.path.join(root, rel)
            if os.path.isfile(path) and not any(part in SKIP_DIRS for part in rel.split("/")):
                yield path
        return
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
        for name in sorted(filenames):
            yield os.path.join(dirpath, name)


def read_text(path):
    try:
        if os.path.getsize(path) > MAX_BYTES:
            return None
        with open(path, "rb") as f:
            raw = f.read()
    except OSError:
        return None
    if b"\x00" in raw:
        return None  # 二进制（图片等）不扫
    return raw.decode("utf-8", errors="replace")


def scan(root, terms):
    """→ [(相对路径, 行号, 类别)]"""
    hits = []
    for path in iter_files(root):
        rel = os.path.relpath(path, root).replace(os.sep, "/")
        text = read_text(path)
        if text is None:
            continue
        allowed = ALLOW_FILE_KINDS.get(rel, (set(), ""))[0]
        for lineno, line in enumerate(text.splitlines(), 1):
            for kind in scan_line(line, terms):
                if kind not in allowed:
                    hits.append((rel, lineno, kind))
    return hits


def main(argv=None):
    parser = argparse.ArgumentParser(description="公开发布前的敏感信息扫描（只报位置与类别，不打印值）")
    parser.add_argument("root", nargs="?", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
    parser.add_argument("--terms-file", default=os.environ.get("SCAN_PRIVATE_TERMS", ""),
                        help="仓库外的私有词表（一行一个词）；也可用环境变量 SCAN_PRIVATE_TERMS")
    args = parser.parse_args(argv)
    terms = load_terms(args.terms_file)
    hits = scan(os.path.abspath(args.root), terms)
    for rel, lineno, kind in hits:
        print(f"{rel}:{lineno}  {kind}")
    counts = {}
    for _rel, _lineno, kind in hits:
        counts[kind] = counts.get(kind, 0) + 1
    summary = "、".join(f"{k} {v} 处" for k, v in sorted(counts.items())) or "无"
    note = f"（私有词表 {len(terms)} 个词）" if terms else "（未提供私有词表，term 类别未检查）"
    print(f"扫描完成：{summary}{note}", file=sys.stderr)
    return 1 if hits else 0


if __name__ == "__main__":
    sys.exit(main())
