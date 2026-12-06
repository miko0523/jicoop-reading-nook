#!/usr/bin/env python3
"""
读书角 —— 和 AI 一起读书的网页
纯标准库实现，无第三方依赖。

阅读器：翻页 + 进度记忆 + 批注开关（批注合并为阅读内开关，默认开；
划线/写想法=主人配色气泡，AI 成员回应各自配色气泡）。

数据结构：
  <data_dir>/books/<slug>/
      meta.json          {title, chapters:[...], created}
      chapters/NNN.txt   单章正文
      annotations/NNN.json  [{id, anchor, note, who, ts, replies:[{who,text,ts}]}]
  <data_dir>/progress.json  {slug: {ch, page, mode, ts}}
  <data_dir>/topics/<id>.json  主人发起的写作选题与认领状态
  <data_dir>/drafts/<id>.json  尚未上架的单章草稿
  <data_dir>/writing_events.json  选题/上架事件队列（供通知通道拉取）
"""
import hashlib
import hmac
import json
import os
import re
import shutil
import sys
import threading
import time
import urllib.request
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import unquote, urlparse

# 脚本形态（python3 app.py）启动时入口模块名是 __main__；子模块里的
# `import app` 会把本文件再加载成名为 app 的第二份实例，锁注册表随之分裂
# （9/27 终验 A 项）。提前把 __main__ 注册为 app，全程只许一份共享状态。
sys.modules.setdefault("app", sys.modules["__main__"])

import annotation_events  # noqa: E402 必须在 sys.modules 别名之后，防脚本形态双实例
import annotation_targets  # noqa: E402 同上
import annotations  # noqa: E402 同上
import book_notes  # noqa: E402 同上
import chapter_dates  # noqa: E402 每章上架日/讲于日（只认 meta 里的证据）
import chapter_media  # noqa: E402 同上（章节插图/语音上架）
import chapter_revision  # noqa: E402 同上
import insert_gate  # noqa: E402 同上（插章：请求读写门、章号换算、启动恢复）
import member_registry  # noqa: E402 成员登记册：id 不重分配、显示名历史、回填先于改名/移除
import members  # noqa: E402 成员表（公开字段）与 writer_tokens 校验
import owner_annotations  # noqa: E402 主人批注的改/删（只认主人 id）
import owner_auth  # noqa: E402 主人鉴权：口令会话（缺省）/ 反向代理断言（可选）
import progress_state  # noqa: E402 同上（进度拆 furthest/resume）
import reader_state  # noqa: E402 同上
import site_config  # noqa: E402 站名与顶栏返回链接（可选）
import web_static  # noqa: E402 新前端静态路由（/v2/ → web/），只读文件不碰数据
import writer_api  # noqa: E402 同上（/api/writer/* 与 /api/agent/* 的路由分发）

ROOT = os.path.dirname(os.path.abspath(__file__))
# 所有个人化配置都在 config.json（见 config.example.json）
# P0 修复（2026-08-25 审计）：配置缺失/损坏不再静默回退到默认口令，直接拒绝启动
try:
    with open(os.path.join(ROOT, "config.json"), encoding="utf-8") as _f:
        CFG = json.load(_f)
except (OSError, json.JSONDecodeError) as _e:
    print(f"config.json 缺失或损坏，拒绝启动（{type(_e).__name__}）。", file=sys.stderr)
    sys.exit(1)
PASSCODE = str(CFG.get("passcode", ""))
PUBLIC_ACCESS = CFG.get("public_access", False)
if not isinstance(PUBLIC_ACCESS, bool):
    print("config.json 的 public_access 必须是 true/false，拒绝启动。", file=sys.stderr)
    sys.exit(1)
PORT = int(CFG.get("port", 8000))
HOST = str(CFG.get("host", "127.0.0.1"))  # P0：默认只绑回环；公网暴露必须走 HTTPS 反代
# P1 修复（8/26 三轮复核）：布尔配置必须是真实 JSON boolean，写错类型直接拒绝启动
def _cfg_bool(key):
    v = CFG.get(key, False)
    if not isinstance(v, bool):
        print(f"config.json 的 {key} 必须是 true/false（当前是 {type(v).__name__}），拒绝启动。",
              file=sys.stderr)
        sys.exit(1)
    return v


SECURE_COOKIES = _cfg_bool("secure_cookies")  # 反代终止 TLS 后设 true
DEEPSEEK_ENABLED = _cfg_bool("deepseek_enabled")  # P1：书稿外发外部 API 的总开关
PRODUCTION = _cfg_bool("production")
# P1 修复：production 模式下强制回环绑定 + Secure cookie，配错拒绝启动
if PRODUCTION and (HOST != "127.0.0.1" or not SECURE_COOKIES):
    print("production 模式要求 host=127.0.0.1 且 secure_cookies=true（TLS 由反代终止），拒绝启动。",
          file=sys.stderr)
    sys.exit(1)
DATA_DIR = str(CFG.get("data_dir") or ROOT)  # P2：数据目录可与代码目录分离
# 每章上架日按哪个时区换算成日历日：IANA 时区名，不配用服务器本机时区
try:
    chapter_dates.TIMEZONE = chapter_dates.parse_timezone(CFG.get("timezone"))
except ValueError as _e:
    print(f"config.json 配置错误：{_e}，拒绝启动。", file=sys.stderr)
    sys.exit(1)
SUBTITLE = CFG.get("subtitle", "two readers, one book")
LOGIN_HINT = CFG.get("login_hint", "四位数密码")
AI_NAME = CFG.get("ai_name", "AI")

# 成员表（公开）与 writer_tokens（密钥）分开配置：成员表决定有哪些 AI 成员、叫什么、什么颜色，
# writer_tokens 只放各成员的 bearer token，键必须是成员表里的 id。任何一处不合法都拒绝启动。
try:
    MEMBERS = members.parse(CFG.get("members"), legacy_owner_name=CFG.get("user_name"))
    WRITER_TOKENS = members.check_writer_tokens(CFG.get("writer_tokens", {}), MEMBERS)
except members.MembersConfigError as _e:
    print(f"config.json 配置错误：{_e}，拒绝启动。", file=sys.stderr)
    sys.exit(1)
# 站名与可选的顶栏返回链接（公开信息，经 /api/members 下发；新前端首页的站名由 web_static 替换占位符）
try:
    SITE = site_config.parse(CFG)
except site_config.SiteConfigError as _e:
    print(f"config.json 配置错误：{_e}，拒绝启动。", file=sys.stderr)
    sys.exit(1)
USER_NAME = MEMBERS.owner["name"]  # 主人显示名：members.owner.name，缺省回落旧键 user_name

# 主人鉴权（可插拔，见 owner_auth.py）：缺省口令会话；可选反向代理断言。
# 同时做暴露面闸门：host 不是回环地址时必须有真实认证，否则拒绝启动。
try:
    OWNER_AUTH = owner_auth.parse(CFG.get("owner_auth"), owner_id=MEMBERS.owner_id, passcode=PASSCODE,
                                  public_access=PUBLIC_ACCESS, host=HOST)
except owner_auth.OwnerAuthConfigError as _e:
    print(f"config.json 配置错误：{_e}，拒绝启动。", file=sys.stderr)
    sys.exit(1)
if OWNER_AUTH.login_enabled and not PUBLIC_ACCESS and len(PASSCODE) < 8:
    print("⚠️ 口令少于 8 位，仅适合内网/家用；公网部署前请换高熵口令。", file=sys.stderr)
NOTIFIER_TOKEN = CFG.get("notifier_token", "")
if not isinstance(NOTIFIER_TOKEN, str):
    print("config.json 的 notifier_token 必须是字符串，拒绝启动。", file=sys.stderr)
    sys.exit(1)
if NOTIFIER_TOKEN and NOTIFIER_TOKEN in WRITER_TOKENS.values():
    print("config.json 的 notifier_token 不能和某位成员的 writer token 相同，拒绝启动。", file=sys.stderr)
    sys.exit(1)

BOOKS_DIR = os.path.join(DATA_DIR, "books")
PROGRESS_FILE = os.path.join(DATA_DIR, "progress.json")
LIBRARY_FILE = os.path.join(DATA_DIR, "library.json")
TOPICS_DIR = os.path.join(DATA_DIR, "topics")
DRAFTS_DIR = os.path.join(DATA_DIR, "drafts")
WRITING_EVENTS_FILE = os.path.join(DATA_DIR, "writing_events.json")

# 共读通知（2026-09-27）：批注事件与默认对象各存一份，与 writing_events 分开
annotation_events.EVENTS_FILE = os.path.join(DATA_DIR, "annotation_events.json")
annotation_targets.PREFS_FILE = os.path.join(DATA_DIR, "annotation_prefs.json")
web_static.SITE_NAME = SITE.name
web_static.MEDIA_DIR = os.path.join(DATA_DIR, "media")  # 章节媒体写数据目录，代码目录线上只读
reader_state.SEEN_FILE = os.path.join(DATA_DIR, "reader_seen.json")  # 主人已读，只追加

os.makedirs(BOOKS_DIR, exist_ok=True)
os.makedirs(TOPICS_DIR, exist_ok=True)
os.makedirs(DRAFTS_DIR, exist_ok=True)

# 成员登记册（见 member_registry.py）：按配置对账。所有配置校验都在上面做完了，这里再做
# 「id 不重分配」「回填先于改名/移除」两道检查；任何一道不过都拒绝启动，登记册一个字节不写。
# 对账结果先只放内存，等 __main__ 里服务成功监听后才原子提交（import 本模块的测试不会写它）。
REGISTRY_PATH = member_registry.path_for(DATA_DIR)
try:
    _REGISTRY_OLD = member_registry.load(REGISTRY_PATH)
    REGISTRY, REGISTRY_CHANGES = member_registry.plan(_REGISTRY_OLD, MEMBERS)
    _blocking = member_registry.blocking_books(_REGISTRY_OLD, REGISTRY_CHANGES, BOOKS_DIR)
    if _blocking:
        _what = "、".join([f"改名 {i}（{a}→{b}）" for i, a, b in REGISTRY_CHANGES["renamed"]]
                         + [f"移除 {i}" for i in REGISTRY_CHANGES["removed"]])
        _tool = os.path.normpath(os.path.join(ROOT, "..", "tools", "backfill_author_ids.py"))
        if not os.path.isfile(_tool):  # 部署时只拷了 app/：指向仓库里的相对路径
            _tool = "<仓库>/tools/backfill_author_ids.py"
        _cfg = os.path.join(ROOT, "config.json")
        raise member_registry.RegistryError(
            f"这次配置要{_what}，但数据里还有 {len(_blocking)} 本没记录作者 id 的旧书归在这些成员名下"
            f"（例如：{'、'.join(slug for slug, _a, _n in _blocking[:5])}）。改名/移除之后它们的归属会推断不出。"
            f"请先回填：python3 {_tool} --config {_cfg}（先看计划），确认无误后加 --apply 再执行一次；"
            "回填工具读数据目录里的登记册，用现在这份或原来那份配置都可以。回填完再启动")
except member_registry.RegistryError as _e:
    print(f"成员登记册检查不通过，拒绝启动：{_e}", file=sys.stderr)
    sys.exit(1)
NAME_HISTORY = member_registry.agent_name_history(REGISTRY)  # 成员 id → 用过的全部显示名
OWNER_NAME_HISTORY = member_registry.owner_name_history(REGISTRY)
INIT_NAMES = member_registry.init_agent_names(REGISTRY)  # 只有登记册建立时就在的身份及当时的名字能推断旧书作者
OWNER_INIT_NAMES = member_registry.owner_init_names(REGISTRY)

# ---------------- 数据层 ----------------

# P1 修复（2026-08-25 审计）：slug 白名单 + realpath 容器校验，堵目录穿越
SLUG_RE = re.compile(r"^[\w一-鿿-]{1,80}$")
TOPIC_ID_RE = re.compile(r"^[a-f0-9]{12}$")
WRITER_NAMES = MEMBERS.names  # 成员 id → 展示名（配置顺序）；actor 白名单就是它的键
CADENCES = {"daily", "alternate", "free"}
FORMER_MEMBER_LABEL = "已不在成员表"  # 作者已移出成员表、盘上又没存名字时的中性显示
LIBRARY_STATUSES = {"unread", "reading", "finished"}


def book_dir(slug):
    """合法 slug → 书的绝对路径；非法/逃逸 → None。"""
    if not slug or not SLUG_RE.match(slug):
        return None
    base = os.path.realpath(BOOKS_DIR)
    d = os.path.realpath(os.path.join(base, slug))
    if os.path.commonpath([base, d]) != base:
        return None
    return d


def book_author(meta):
    """书的作者成员 id（或 None）及依据：author_id 优先；没有 id 的旧书只按登记册 init 时的名字唯一推断，
    当前名字与历史名字只用来判歧义（见 members.resolve_author 的归属不变量）。"""
    return members.resolve_author(meta, WRITER_NAMES, USER_NAME,
                                  history=NAME_HISTORY, owner_history=OWNER_NAME_HISTORY,
                                  init_names=INIT_NAMES, owner_init_names=OWNER_INIT_NAMES)


def forbidden_body(exc):
    """PermissionError → 403 响应体：作者归属推断不出时给出明确原因，其余统一 forbidden。"""
    if isinstance(exc, members.AuthorUnresolved):
        return {"error": "author_unresolved", "message": members.AuthorUnresolved.MESSAGE}
    return {"error": "forbidden"}


# P1 修复：JSON 读改写按文件加锁（ThreadingHTTPServer 下防丢更新）
_path_locks = {}
_path_locks_guard = threading.Lock()


def lock_for(path):
    with _path_locks_guard:
        return _path_locks.setdefault(path, threading.Lock())


def load_json(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, json.JSONDecodeError):
        return default


def save_json(path, data):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def list_books():
    books = []
    for slug in sorted(os.listdir(BOOKS_DIR)):
        meta_path = os.path.join(BOOKS_DIR, slug, "meta.json")
        meta = load_json(meta_path, None)
        if meta and meta.get("status") != "draft" and meta.get("chapters"):
            meta = chapter_dates.shelf_metadata(meta, slug)
            books.append(_display_author(meta))
    return books


def _display_author(meta):
    """书架上显示的作者名（只改返回值，不改盘上的 meta）：

    - author_id 是当前成员 → 当前成员表里的名字（改名立即生效）；
    - author_id 已不在成员表 → 盘上存的名字；连名字也没有 → 中性回落「已不在成员表」；
    - 没有 author_id 的旧书 → 原样显示存的名字。
    """
    author_id = meta.get("author_id")
    if not isinstance(author_id, str):
        return meta
    if author_id in WRITER_NAMES:
        return {**meta, "author": WRITER_NAMES[author_id]}
    if not meta.get("author"):
        return {**meta, "author": FORMER_MEMBER_LABEL}
    return meta


def library_statuses():
    raw = load_json(LIBRARY_FILE, {})
    if not isinstance(raw, dict):
        return {}
    return {
        slug: status for slug, status in raw.items()
        if SLUG_RE.fullmatch(str(slug)) and status in LIBRARY_STATUSES
    }


def set_library_status(slug, status):
    if status not in LIBRARY_STATUSES:
        raise ValueError("bad status")
    bdir = book_dir(slug)
    meta = load_json(os.path.join(bdir, "meta.json"), None) if bdir else None
    if not meta or meta.get("status") == "draft" or not meta.get("chapters"):
        raise LookupError("book not found")
    with lock_for(LIBRARY_FILE):
        current = library_statuses()
        current[slug] = status
        save_json(LIBRARY_FILE, current)
    return {"slug": slug, "status": status}


def _contained_path(base, name):
    root = os.path.realpath(base)
    path = os.path.realpath(os.path.join(root, name))
    if os.path.commonpath([root, path]) != root:
        return None
    return path


def topic_path(topic_id):
    if not TOPIC_ID_RE.fullmatch(str(topic_id or "")):
        return None
    return _contained_path(TOPICS_DIR, f"{topic_id}.json")


def draft_path(topic_id, actor):
    if not TOPIC_ID_RE.fullmatch(str(topic_id or "")) or actor not in WRITER_NAMES:
        return None
    return _contained_path(DRAFTS_DIR, f"{topic_id}-{actor}.json")


def _clean_text(value, limit, required=False):
    if not isinstance(value, str):
        raise ValueError("bad text")
    value = value.strip()
    if required and not value:
        raise ValueError("empty text")
    if len(value) > limit:
        raise ValueError("text too long")
    return value


def _book_slug(title, topic_id, actor):
    # 书名截多长要给后缀「-六位编号-成员id」留位置：成员 id 最长 32 位，整个 slug 不能超过 80
    room = min(60, 80 - len(actor) - 8)
    base = re.sub(r"[^\w一-鿿-]+", "-", title).strip("-")[:room] or "story"
    slug = f"{base}-{topic_id[:6]}-{actor}"
    if not SLUG_RE.fullmatch(slug):
        raise ValueError("bad slug")
    return slug


def _claim_actor_ok(actor):
    """认领记录的键：只要是合法成员 id 就保留——成员移出配置后，他的旧认领原样留着，
    不随成员表过滤（否则任何一次重写选题文件都会把它永久抹掉）。"""
    return isinstance(actor, str) and bool(members.ID_RE.fullmatch(actor))


def _topic_status(claims, empty="open"):
    """选题总状态，只看当前在任成员的认领：

    - 在任成员都认领了且都完结 → fulfilled；
    - 有在任成员的认领但还没全完 → active；
    - 在任成员一个都没认领（哪怕已移出成员认领过）→ empty（缺省 open，可认领）。
    已移出成员的认领（完结与否）原样留在数据里，作为历史认领展示，但不参与计算：
    既不会让其余成员写完后永远卡在写作中，也不会让原本 fulfilled 的选题回退。
    """
    active = {actor: claim for actor, claim in claims.items() if actor in WRITER_NAMES}
    if not active:
        return empty
    if set(WRITER_NAMES) <= set(active) and all(
            item.get("status") == "completed" for item in active.values()):
        return "fulfilled"
    return "active"


def _normalize_topic(topic):
    claims = topic.get("claims")
    if isinstance(claims, dict):
        topic["claims"] = {
            actor: claim for actor, claim in claims.items()
            if _claim_actor_ok(actor) and isinstance(claim, dict)
        }
        return topic
    claims = {}
    actor = topic.get("claimed_by")
    if _claim_actor_ok(actor):
        claims[actor] = {
            "actor": actor,
            "title": topic.get("title"),
            "genre": topic.get("genre") or "",
            "cadence": topic.get("cadence") or "free",
            "serial": bool(topic.get("serial")),
            "private": bool(topic.get("private")),
            "status": topic.get("status") or "writing",
            "book_slug": topic.get("book_slug"),
            "published_count": int(topic.get("published_count") or 0),
            "updated_at": topic.get("updated_at"),
            "last_publish_key": topic.get("last_publish_key"),
        }
    topic["claims"] = claims
    return topic


def list_topics():
    topics = []
    if not os.path.isdir(TOPICS_DIR):
        return topics
    for fn in sorted(os.listdir(TOPICS_DIR), reverse=True):
        if not re.fullmatch(r"[a-f0-9]{12}\.json", fn):
            continue
        topic = load_json(os.path.join(TOPICS_DIR, fn), None)
        if isinstance(topic, dict):
            topics.append(_normalize_topic(topic))
    return sorted(topics, key=lambda x: x.get("created_at", ""), reverse=True)


def get_topic(topic_id):
    path = topic_path(topic_id)
    topic = load_json(path, None) if path else None
    return _normalize_topic(topic) if isinstance(topic, dict) else None


def public_topics():
    out = []
    for topic in list_topics():
        # 机器自主开书使用内部创作项承接续写状态，不冒充主人投递的话题。
        if topic.get("origin") == "writer":
            continue
        claims = {}
        for actor, claim in topic.get("claims", {}).items():
            published = int(claim.get("published_count") or 0)
            claims[actor] = {
                "actor": actor,
                "status": claim.get("status"),
                "published_count": published,
                "title": claim.get("title") if published else None,
                "former": actor not in WRITER_NAMES,  # 已移出成员表的历史认领：只读展示，不算进状态
            }
        out.append({
            "id": topic["id"],
            "prompt": topic.get("prompt") or topic.get("direction") or "",
            "status": _topic_status(topic.get("claims", {})),  # 读时按在任成员现算，不回写文件
            "claims": claims,
            "created_at": topic.get("created_at"),
            "updated_at": topic.get("updated_at"),
        })
    return out


def writer_topics(actor):
    out = []
    for topic in list_topics():
        if topic.get("origin") == "writer" and topic.get("created_by") != actor:
            continue
        claim = topic.get("claims", {}).get(actor)
        if claim and claim.get("status") == "completed":
            continue
        out.append({
            "id": topic["id"],
            "prompt": topic.get("prompt") or topic.get("direction") or "",
            "my_claim": claim,
            "created_at": topic.get("created_at"),
            "updated_at": topic.get("updated_at"),
        })
    return out


def writer_status(actor):
    out = []
    for topic in list_topics():
        if topic.get("origin") == "writer" and topic.get("created_by") != actor:
            continue
        claim = topic.get("claims", {}).get(actor)
        if claim:
            out.append({
                "id": topic["id"],
                "prompt": topic.get("prompt") or topic.get("direction") or "",
                "my_claim": claim,
                "created_at": topic.get("created_at"),
                "updated_at": topic.get("updated_at"),
            })
    return out


def agent_summary(actor, now=None):
    if actor not in WRITER_NAMES:
        raise ValueError("bad actor")
    moment = int(time.time() if now is None else now)
    topics = [
        topic for topic in list_topics()
        if topic.get("origin") != "writer" or topic.get("created_by") == actor
    ]
    own = [topic["claims"][actor] for topic in topics if actor in topic.get("claims", {})]
    available = sum(
        1 for topic in topics
        if topic.get("origin") != "writer" and actor not in topic.get("claims", {})
    )
    drafts = sum(
        1 for topic in topics
        if (path := draft_path(topic["id"], actor)) and os.path.isfile(path)
    )
    cadence_hours = {"daily": 24, "alternate": 48}
    due_serials = 0
    for claim in own:
        if claim.get("status") != "writing" or not claim.get("serial"):
            continue
        hours = cadence_hours.get(claim.get("cadence"))
        updated = claim.get("updated_epoch")
        if hours and isinstance(updated, int) and moment - updated >= hours * 3600:
            due_serials += 1
    return {
        "available_topics": available,
        "own_active": sum(1 for claim in own if claim.get("status") == "writing"),
        "own_serials_due": due_serials,
        "own_drafts": drafts,
        "pending_annotations": len(annotations.pending_annotations(actor)),
        "generated_at": moment,
    }


def due_reminders(now=None):
    """给通知链的连载到期提醒：只看成员表里 due_reminders=true 的成员。

    每条提醒带 actor；同一次认领更新只产出同一个 id（id 由 选题+actor+更新时间 派生），
    通知链据此去重。没有成员开启时返回空列表。
    """
    moment = int(time.time() if now is None else now)
    cadence_hours = {"daily": 24, "alternate": 48}
    reminders = []
    for topic in list_topics():
        for actor in MEMBERS.reminder_ids:
            claim = topic.get("claims", {}).get(actor)
            if not claim or claim.get("status") != "writing":
                continue
            hours = cadence_hours.get(claim.get("cadence"))
            updated = claim.get("updated_epoch")
            if not hours or not isinstance(updated, int) or moment - updated < hours * 3600:
                continue
            reminder_id = hashlib.sha256(
                f"{topic['id']}:{actor}:{updated}".encode()
            ).hexdigest()[:12]
            reminders.append({
                "id": reminder_id,
                "actor": actor,
                "topic_id": topic["id"],
                "title": claim.get("title"),
                "cadence": claim.get("cadence"),
                "published_count": int(claim.get("published_count") or 0),
                "source_updated_epoch": updated,
            })
    return reminders


def _writing_event(kind, topic, **extra):
    event = {
        "id": uuid.uuid4().hex[:12],
        "kind": kind,
        "topic_id": topic["id"],
        "title": topic.get("title") or "",
        "prompt": topic.get("prompt") or topic.get("direction") or "",
        "at": time.strftime("%Y-%m-%d %H:%M"),
        **extra,
    }
    with lock_for(WRITING_EVENTS_FILE):
        events = load_json(WRITING_EVENTS_FILE, [])
        if not isinstance(events, list):
            events = []
        events.append(event)
        save_json(WRITING_EVENTS_FILE, events[-500:])
    return event


def create_topic(data):
    prompt = _clean_text(data.get("prompt"), 4000, required=True)
    topic_id = uuid.uuid4().hex[:12]
    now = time.strftime("%Y-%m-%d %H:%M")
    topic = {
        "id": topic_id,
        "prompt": prompt,
        "title": None,
        "genre": None,
        "cadence": None,
        "serial": None,
        "private": None,
        "status": "open",
        "claimed_by": None,
        "claims": {},
        "book_slug": None,
        "published_count": 0,
        "created_at": now,
        "updated_at": now,
    }
    path = topic_path(topic_id)
    with lock_for(path):
        save_json(path, topic)
    _writing_event("topic_created", topic)
    return topic


def create_writer_topic(actor, data):
    """机器不依赖人类选题，自主开一本只属于自己的书。

    start_key 生成稳定 topic id，网络重试不会多开一本；内部创作项不进入人类选题页，
    但继续复用现有 draft/publish 与连载状态，避免另造第二套写书系统。
    """
    if actor not in WRITER_NAMES:
        raise ValueError("bad actor")
    start_key = _clean_text(data.get("start_key"), 80, required=True)
    if not re.fullmatch(r"[A-Za-z0-9._:-]{8,80}", start_key):
        raise ValueError("bad start key")
    topic_id = hashlib.sha256(f"writer-start:{actor}:{start_key}".encode("utf-8")).hexdigest()[:12]
    prompt = _clean_text(data.get("prompt") or "", 4000)
    plan_source = {
        key: data.get(key) for key in ("title", "genre", "cadence", "serial", "private")
        if key in data
    }
    claim = _apply_writer_plan(
        {"actor": actor, "status": "writing", "published_count": 0},
        plan_source, topic_id, actor, required=True,
    )
    fingerprint_payload = {
        "actor": actor,
        "prompt": prompt,
        "title": claim["title"],
        "genre": claim.get("genre") or "",
        "cadence": claim.get("cadence") or "free",
        "serial": bool(claim.get("serial")),
        "private": bool(claim.get("private")),
    }
    fingerprint = hashlib.sha256(
        json.dumps(fingerprint_payload, ensure_ascii=False, sort_keys=True,
                   separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    path = topic_path(topic_id)
    now = time.strftime("%Y-%m-%d %H:%M")
    with lock_for(path):
        existing = load_json(path, None)
        if existing:
            existing = _normalize_topic(existing)
            if (existing.get("origin") != "writer"
                    or existing.get("created_by") != actor
                    or existing.get("start_fingerprint") != fingerprint):
                raise PermissionError("idempotency conflict")
            return {"topic": existing, "claim": existing["claims"].get(actor),
                    "replayed": True}
        topic = {
            "id": topic_id,
            "prompt": prompt,
            "origin": "writer",
            "created_by": actor,
            "start_fingerprint": fingerprint,
            "claims": {actor: claim},
            "status": "active",
            "created_at": now,
            "updated_at": now,
        }
        save_json(path, topic)
    _writing_event("writer_topic_created", topic, actor=actor, title=claim["title"])
    return {"topic": topic, "claim": claim, "replayed": False}


def _apply_writer_plan(claim, data, topic_id, actor, required=False):
    title_value = data.get("title")
    if required or title_value is not None:
        title = _clean_text(title_value, 80, required=True)
        if claim.get("book_slug") and title != claim.get("title"):
            raise ValueError("title already fixed")
        claim["title"] = title
        claim["book_slug"] = claim.get("book_slug") or _book_slug(title, topic_id, actor)
    genre_value = data.get("genre")
    if required or genre_value is not None:
        claim["genre"] = _clean_text(genre_value or "", 80)
    cadence = data.get("cadence", "free" if required else None)
    if cadence is not None:
        if cadence not in CADENCES:
            raise ValueError("bad cadence")
        claim["cadence"] = cadence
    serial = data.get("serial", False if required else None)
    private = data.get("private", False if required else None)
    if serial is not None:
        if not isinstance(serial, bool):
            raise ValueError("bad serial")
        claim["serial"] = serial
    if private is not None:
        if not isinstance(private, bool):
            raise ValueError("bad private")
        claim["private"] = private
    if not claim.get("title") or not claim.get("book_slug"):
        raise ValueError("missing writer plan")
    return claim


def claim_topic(topic_id, actor, data=None):
    if actor not in WRITER_NAMES:
        raise ValueError("bad actor")
    data = data or {}
    path = topic_path(topic_id)
    if not path:
        raise ValueError("bad topic")
    with lock_for(path):
        topic = load_json(path, None)
        if not topic:
            raise LookupError("not found")
        topic = _normalize_topic(topic)
        if topic.get("origin") == "writer" and topic.get("created_by") != actor:
            raise PermissionError("private writer topic")
        claim = topic["claims"].get(actor)
        if claim and claim.get("status") == "completed":
            raise PermissionError("completed")
        if not claim:
            claim = {"actor": actor, "status": "writing", "published_count": 0}
        claim = _apply_writer_plan(claim, data, topic_id, actor, required=actor not in topic["claims"])
        claim["status"] = "writing"
        claim["updated_at"] = time.strftime("%Y-%m-%d %H:%M")
        claim["updated_epoch"] = int(time.time())
        topic["claims"][actor] = claim
        topic["status"] = "active"
        topic["updated_at"] = time.strftime("%Y-%m-%d %H:%M")
        save_json(path, topic)
    return {"topic": topic, "claim": claim}


def load_draft(topic_id, actor=None):
    path = draft_path(topic_id, actor)
    draft = load_json(path, None) if path else None
    if draft and actor and draft.get("actor") != actor:
        return None
    return draft


def save_topic_draft(topic_id, actor, data):
    result = claim_topic(topic_id, actor, data)
    title = _clean_text(data.get("chapter_title"), 120, required=True)
    text = _clean_text(data.get("text"), 200000, required=True)
    draft = {
        "topic_id": topic_id,
        "actor": actor,
        "chapter_title": title,
        "text": text,
        "updated_at": time.strftime("%Y-%m-%d %H:%M"),
    }
    path = draft_path(topic_id, actor)
    if not path:
        raise ValueError("unsafe draft target")
    with lock_for(path):
        save_json(path, draft)
    return draft


def publish_topic_chapter(topic_id, actor, data):
    if actor not in WRITER_NAMES:
        raise ValueError("bad actor")
    publish_key = _clean_text(data.get("publish_key"), 80, required=True)
    if not re.fullmatch(r"[A-Za-z0-9._:-]{8,80}", publish_key):
        raise ValueError("bad publish key")
    chapter_title = _clean_text(data.get("chapter_title"), 120, required=True)
    chapter_text = _clean_text(data.get("text"), 200000, required=True)
    tpath = topic_path(topic_id)
    if not tpath:
        raise ValueError("bad topic")
    with lock_for(tpath):
        topic = load_json(tpath, None)
        if not topic:
            raise LookupError("not found")
        topic = _normalize_topic(topic)
        if topic.get("origin") == "writer" and topic.get("created_by") != actor:
            raise PermissionError("private writer topic")
        claim = topic["claims"].get(actor)
        if claim and claim.get("status") == "completed" and claim.get("last_publish_key") != publish_key:
            raise PermissionError("completed")
        if claim and claim.get("last_publish_key") == publish_key:
            meta = load_json(os.path.join(book_dir(claim["book_slug"]), "meta.json"), {})
            return {"topic": topic, "claim": claim, "book": meta,
                    "chapter": claim.get("published_count", 0), "replayed": True}
        if not claim:
            claim = {"actor": actor, "status": "writing", "published_count": 0}
        claim = _apply_writer_plan(claim, data, topic_id, actor,
                                   required=actor not in topic["claims"])
        claim["status"] = "writing"
        draft = {
            "topic_id": topic_id,
            "actor": actor,
            "chapter_title": chapter_title,
            "text": chapter_text,
            "updated_at": time.strftime("%Y-%m-%d %H:%M"),
        }
        dpath = draft_path(topic_id, actor)
        if not dpath:
            raise ValueError("unsafe draft target")
        with lock_for(dpath):
            save_json(dpath, draft)
        bdir = book_dir(claim["book_slug"])
        if not bdir:
            raise ValueError("bad book")
        with lock_for(bdir):
            raw_dir = os.path.join(BOOKS_DIR, claim["book_slug"])
            if os.path.islink(raw_dir):
                raise ValueError("unsafe target")
            os.makedirs(os.path.join(bdir, "chapters"), exist_ok=True)
            os.makedirs(os.path.join(bdir, "annotations"), exist_ok=True)
            meta_path = os.path.join(bdir, "meta.json")
            if os.path.exists(meta_path):
                # 往已有的书里续章：书必须归这位成员（author_id；旧书按显示名唯一推断，推断不出拒绝）
                author, _how = book_author(load_json(meta_path, None))
                if author is None:
                    raise members.AuthorUnresolved(members.AuthorUnresolved.MESSAGE)
                if author != actor:
                    raise PermissionError("not your book")
            meta = load_json(meta_path, {
                "title": claim["title"],
                "chapters": [],
                "created": topic["created_at"],
                "author": WRITER_NAMES[actor],
                "author_id": actor,  # 稳定归属：成员 id，改显示名不影响
                "private": claim["private"],
                "source": "writing_nook",
                "topic_id": topic_id,
            })
            idx = chapter_dates.prepare(meta, claim["book_slug"], publish_key)
            with open(os.path.join(bdir, "chapters", f"{idx:03d}.txt"), "w", encoding="utf-8") as f:
                f.write(draft["text"])
            meta.setdefault("chapters", []).append(draft["chapter_title"])
            meta["author"] = WRITER_NAMES[actor]
            meta["author_id"] = actor  # 旧书在本人续章时顺带补上 id（上面已确认归属）
            meta["status"] = "published"
            meta["updated"] = time.strftime("%Y-%m-%d %H:%M")
            meta["latest_chapter"] = idx + 1
            save_json(meta_path, meta)
        claim["published_count"] = idx + 1
        claim["status"] = "writing" if claim.get("serial") else "completed"
        claim["updated_at"] = meta["updated"]
        claim["updated_epoch"] = int(time.time())
        claim["last_publish_key"] = publish_key
        topic["claims"][actor] = claim
        topic["status"] = _topic_status(topic["claims"], empty="active")
        topic["updated_at"] = meta["updated"]
        save_json(tpath, topic)
    dpath = draft_path(topic_id, actor)
    if dpath:
        try:
            os.remove(dpath)
        except FileNotFoundError:
            pass
    _writing_event("chapter_published", topic, actor=actor, title=claim["title"], chapter=idx + 1)
    return {"topic": topic, "claim": claim, "book": meta, "chapter": idx + 1}


def delete_book(slug):
    """Owner 删除一本书，并清理书架索引与对应写作引用。

    书目录是唯一正文载体；先移除它，再清理可安全重建/忽略的索引。机器 writer token
    没有这条入口，只有网页 owner 会话能调用。
    """
    bdir = book_dir(slug)
    raw_dir = os.path.join(BOOKS_DIR, str(slug or ""))
    if (not bdir or os.path.islink(raw_dir) or not os.path.isdir(bdir)):
        raise LookupError("book not found")
    meta = load_json(os.path.join(bdir, "meta.json"), None)
    if not isinstance(meta, dict):
        raise LookupError("book not found")

    with lock_for(bdir):
        if os.path.islink(raw_dir) or not os.path.isdir(bdir):
            raise LookupError("book not found")
        shutil.rmtree(bdir)

    for path in (PROGRESS_FILE, LIBRARY_FILE):
        with lock_for(path):
            current = load_json(path, {})
            if isinstance(current, dict) and slug in current:
                current.pop(slug, None)
                save_json(path, current)

    removed_claims = set()
    deleted_topics = set()
    for topic in list_topics():
        matches = [
            actor for actor, claim in topic.get("claims", {}).items()
            if claim.get("book_slug") == slug
        ]
        if not matches:
            continue
        tpath = topic_path(topic["id"])
        with lock_for(tpath):
            current = load_json(tpath, None)
            if not isinstance(current, dict):
                continue
            current = _normalize_topic(current)
            for actor in matches:
                current["claims"].pop(actor, None)
                removed_claims.add((current["id"], actor))
                dpath = draft_path(current["id"], actor)
                if dpath and os.path.lexists(dpath):
                    os.unlink(dpath)
            if current.get("origin") == "writer" and not current["claims"]:
                os.remove(tpath)
                deleted_topics.add(current["id"])
            else:
                current["status"] = _topic_status(current["claims"])
                current["updated_at"] = time.strftime("%Y-%m-%d %H:%M")
                save_json(tpath, current)

    with lock_for(WRITING_EVENTS_FILE):
        events = load_json(WRITING_EVENTS_FILE, [])
        if isinstance(events, list):
            cleaned = []
            for event in events:
                if not isinstance(event, dict):
                    continue
                topic_id = event.get("topic_id")
                if topic_id in deleted_topics:
                    continue
                if (topic_id, event.get("actor")) in removed_claims:
                    continue
                cleaned.append(event)
            if cleaned != events:
                save_json(WRITING_EVENTS_FILE, cleaned)

    return {
        "ok": True,
        "slug": slug,
        "title": meta.get("title") or slug,
        "removed_claims": len(removed_claims),
        "removed_topics": len(deleted_topics),
    }


def decode_text(raw: bytes) -> str:
    for enc in ("utf-8-sig", "utf-16", "gb18030", "big5"):
        try:
            text = raw.decode(enc)
            # utf-16 误判保护：解出来全是乱码时中文占比会极低
            if enc != "utf-8-sig":
                sample = text[:2000]
                cjk = sum(1 for c in sample if "一" <= c <= "鿿")
                if len(sample) > 100 and cjk < 5:
                    continue
            return text
        except (UnicodeDecodeError, UnicodeError):
            continue
    return raw.decode("utf-8", errors="replace")


# 多种常见章节标记，按命中数取最优
CHAPTER_PATTERNS = [
    # 第X章 / 第X回 …，以及 序章/楔子/番外 等
    r"^\s*((?:第\s*[0-9一二三四五六七八九十百千两〇零]+\s*[章节回卷部集])[^\n]{0,40}"
    r"|(?:序章|序幕|楔子|引子|尾声|终章|后记|番外)[^\n]{0,40}"
    r"|(?:Chapter|CHAPTER)\s+\d+[^\n]{0,40})\s*$",
    # 0001 01 标题 / 0087 终章 …（连载编号式）
    r"^\s*(\d{3,4}\s+[^\n]{1,40}?)\s*$",
    # 01 标题 / 1、标题 / 1.标题
    r"^\s*(\d{1,4}\s*[、.．·:：\s][^\n]{1,35}?)\s*$",
    # 一、标题
    r"^\s*([一二三四五六七八九十百]+\s*[、.．·:：][^\n]{1,35}?)\s*$",
]


def _split_by_matches(text, matches):
    chapters = []
    head = text[: matches[0].start()].strip()
    if len(head) > 200:
        chapters.append(("开篇", head))
    for i, m in enumerate(matches):
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        body = text[m.end(): end].strip()
        title = m.group(1).strip()
        if body:
            chapters.append((title, body))
    return chapters


def _size_split(text):
    paras = [p for p in text.split("\n") if p.strip()]
    chapters, buf, size = [], [], 0
    for p in paras:
        buf.append(p)
        size += len(p)
        if size >= 8000:
            chapters.append((f"第{len(chapters)+1}部分", "\n".join(buf)))
            buf, size = [], 0
    if buf:
        chapters.append((f"第{len(chapters)+1}部分", "\n".join(buf)))
    return chapters


def ai_split(text: str):
    """DeepSeek 辅助拆章：把候选标题行发给API，让它挑出真正的章节标题行号。"""
    cfg = load_json(os.path.join(ROOT, "config.json"), {})
    key = cfg.get("deepseek_api_key", "")
    if not key:
        return None
    lines = text.split("\n")
    cands = [(i, s.strip()) for i, s in enumerate(lines)
             if s.strip() and len(s.strip()) <= 40
             and re.search(r"\d|第.{1,8}[章节回卷]|序章|楔子|尾声|番外|终章", s)]
    if not cands or len(cands) > 2000:
        return None
    listing = "\n".join(f"{i}|{s}" for i, s in cands)
    prompt = (
        "下面是一本小说里可能是章节标题的行，格式为 行号|内容。"
        "请判断哪些行是真正的章节标题（成体系、编号连续的那种），"
        "只返回JSON，格式 {\"headings\": [行号, ...]}，不要任何其他文字。\n\n" + listing)
    try:
        content = ds_chat("你是小说章节结构分析助手。", prompt,
                          task="拆章判断", detail=f"{len(cands)}个候选标题行",
                          json_mode=True, max_tokens=2000)
        nums = json.loads(content)["headings"]
        nums = sorted({int(n) for n in nums if 0 <= int(n) < len(lines)})
    except Exception:
        return None
    if len(nums) < 3:
        return None
    chapters = []
    head = "\n".join(lines[: nums[0]]).strip()
    if len(head) > 200:
        chapters.append(("开篇", head))
    for j, n in enumerate(nums):
        end = nums[j + 1] if j + 1 < len(nums) else len(lines)
        body = "\n".join(lines[n + 1: end]).strip()
        if body:
            chapters.append((lines[n].strip(), body))
    return chapters if len(chapters) >= 3 else None


def split_chapters(text: str):
    """返回 [(title, body), ...]。本地多模式优先，DeepSeek兜底，最后按字数切。"""
    best = None
    for pat in CHAPTER_PATTERNS:
        matches = list(re.finditer(pat, text, re.MULTILINE))
        # 模式按精确度排序，靠后的宽松模式要多命中15%以上才能取代
        if len(matches) >= 3 and (best is None or len(matches) > len(best) * 1.15):
            best = matches
    if best:
        chapters = _split_by_matches(text, best)
        # 平均章节太小说明误匹配（比如把对话行当标题），弃用
        if chapters and sum(len(b) for _, b in chapters) / len(chapters) > 500:
            return chapters
    chapters = ai_split(text)
    if chapters:
        return chapters
    return _size_split(text)


def save_book(filename: str, raw: bytes):
    title = re.sub(r"\.(txt|text)$", "", filename, flags=re.I).strip() or "未命名"
    slug = re.sub(r"[^\w一-鿿-]+", "-", title).strip("-") or f"book-{int(time.time())}"
    text = decode_text(raw)
    chapters = split_chapters(text)
    if not chapters:
        raise ValueError("empty book")
    # P1 修复（8/26 复核）：写入也走 containment——slug 过白名单、
    # 已存在的 symlink/逃逸路径直接拒绝；同 slug 加锁防并发覆盖出半本书
    # P2 修复（8/26 三轮）：symlink 检查收进同一把锁内，消除 TOCTOU 窗口
    raw_dir = os.path.join(BOOKS_DIR, slug)
    bdir = book_dir(slug)
    if not bdir:
        raise ValueError("bad slug")
    with lock_for(bdir):
        if os.path.islink(raw_dir):
            raise ValueError("unsafe target")
        os.makedirs(os.path.join(bdir, "chapters"), exist_ok=True)
        os.makedirs(os.path.join(bdir, "annotations"), exist_ok=True)
        for i, (_t, body) in enumerate(chapters):
            with open(os.path.join(bdir, "chapters", f"{i:03d}.txt"), "w", encoding="utf-8") as f:
                f.write(body)
        meta = {
            "title": title,
            "chapters": [t for t, _ in chapters],
            "created": time.strftime("%Y-%m-%d %H:%M"),
            "source": book_notes.IMPORTED,
        }
        save_json(os.path.join(bdir, "meta.json"), meta)
    return slug, meta


def get_chapter(slug, idx):
    bdir = book_dir(slug)
    if not bdir:
        return None
    meta = load_json(os.path.join(bdir, "meta.json"), None)
    if not meta or not 0 <= idx < len(meta["chapters"]):
        return None
    path = os.path.join(bdir, "chapters", f"{idx:03d}.txt")
    try:
        with open(path, encoding="utf-8") as f:
            text = f.read()
    except OSError:
        return None
    return {
        "title": meta["chapters"][idx],
        "book": meta["title"],
        "index": idx,
        "total": len(meta["chapters"]),
        "chapters": meta["chapters"],
        "text": text,
    }


def note_path(slug, idx):
    d = book_dir(slug)
    return os.path.join(d, "notes", f"{idx:03d}.md") if d else None


DS_LOG = os.path.join(DATA_DIR, "ds_log.json")
_ds_log_lock = threading.Lock()


def ds_log_add(entry):
    with _ds_log_lock:
        log = load_json(DS_LOG, [])
        entry["ts"] = time.strftime("%Y-%m-%d %H:%M")
        log.append(entry)
        save_json(DS_LOG, log[-500:])


def ds_chat(system, user, task="", detail="", json_mode=False, max_tokens=600):
    # P1 修复（2026-08-25 审计）：书稿外发外部 API 需显式总开关（默认关）
    if not DEEPSEEK_ENABLED:
        return None
    key = load_json(os.path.join(ROOT, "config.json"), {}).get("deepseek_api_key", "")
    if not key:
        return None
    payload = {
        "model": "deepseek-chat",
        "messages": [{"role": "system", "content": system},
                     {"role": "user", "content": user}],
        "temperature": 0.3 if not json_mode else 0,
        "max_tokens": max_tokens,
    }
    if json_mode:
        payload["response_format"] = {"type": "json_object"}
    req = urllib.request.Request(
        "https://api.deepseek.com/chat/completions",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json",
                 "Authorization": f"Bearer {key}"})
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            resp = json.load(r)
    except Exception as e:
        ds_log_add({"task": task or "调用", "detail": detail,
                    "ok": False, "error": str(e)[:100]})
        raise
    usage = resp.get("usage", {})
    ds_log_add({"task": task or "调用", "detail": detail, "ok": True,
                "tokens_in": usage.get("prompt_tokens"),
                "tokens_out": usage.get("completion_tokens"),
                "secs": round(time.time() - t0, 1)})
    return resp["choices"][0]["message"]["content"].strip()


# ---------------- 主题 ----------------
# 每个主题 = day全量变量 + night差量覆盖。结构类风格（黏土/新拟物/玻璃）靠
# --radius/--shadow/--cbd/--sblur/--btnsh 等结构变量实现，页面CSS统一消费。
THEMES = {
    "puppy": {"label": "🍪 奶油小狗", "sticker": "🐶",
     "deco": "<svg xmlns='http://www.w3.org/2000/svg' width='170' height='170'><text x='16' y='36' font-size='15' opacity='.2' fill='#c08a4f'>✦</text><text x='108' y='64' font-size='16' opacity='.13'>🐾</text><text x='56' y='120' font-size='12' opacity='.2' fill='#e8a0ac'>♡</text><text x='132' y='152' font-size='11' opacity='.22' fill='#93bce0'>✦</text></svg>",
     "decoN": "<svg xmlns='http://www.w3.org/2000/svg' width='170' height='170'><text x='16' y='36' font-size='15' opacity='.12' fill='#aab8d8'>✦</text><text x='108' y='64' font-size='16' opacity='.08'>🐾</text><text x='56' y='120' font-size='12' opacity='.1' fill='#c8909e'>♡</text><text x='132' y='152' font-size='11' opacity='.12' fill='#93bce0'>✦</text></svg>", "day": {
        "--bg": "#fbf2de", "--card": "#fffdf6", "--ink": "#4a4038", "--sub": "#a5977f",
        "--accent": "#c94f4f", "--pink": "#ffe9ed", "--pink-line": "#f0a8b8",
        "--blue": "#e3f0fb", "--blue-line": "#93bce0", "--mark": "#fdeac2",
        "--pink-ink": "#c25e70", "--blue-ink": "#4a78a8", "--line": "#f0e4cd",
        "--radius": "18px", "--cbd": "1.5px solid #d8e6f4",
        "--shadow": "0 2px 8px rgba(147,188,224,.25)"},
     "night": {
        "--bg": "#20242e", "--card": "#2a2f3b", "--ink": "#e6e1d4", "--sub": "#8b91a0",
        "--accent": "#e08a8a", "--pink": "#3d2f37", "--pink-line": "#b87f92",
        "--blue": "#2a3a4d", "--blue-line": "#7fa8d0", "--mark": "#4a3e26",
        "--pink-ink": "#e3a3b0", "--blue-ink": "#9cc0e8", "--line": "#3a4150",
        "--cbd": "1.5px solid #39445a", "--shadow": "0 2px 10px rgba(0,0,0,.4)"}},
    "matcha": {"label": "🍵 抹茶老铺", "sticker": "🍵",
     "deco": "<svg xmlns='http://www.w3.org/2000/svg' width='180' height='180'><text x='20' y='44' font-size='16' opacity='.3'>🍃</text><text x='120' y='90' font-size='14' opacity='.4' fill='#5a7a4c'>❋</text><text x='60' y='150' font-size='11' opacity='.35' fill='#c9a578'>◦</text><text x='150' y='160' font-size='12' opacity='.35' fill='#5a7a4c'>❋</text></svg>",
     "decoN": "<svg xmlns='http://www.w3.org/2000/svg' width='180' height='180'><text x='20' y='44' font-size='16' opacity='.14'>🍃</text><text x='120' y='90' font-size='14' opacity='.2' fill='#a3c088'>❋</text><text x='150' y='160' font-size='12' opacity='.18' fill='#a3c088'>❋</text></svg>", "day": {
        "--bg": "#e9ecd9", "--card": "#f8f9ec", "--ink": "#333f2b", "--sub": "#87927a",
        "--accent": "#5a7a4c", "--pink": "#f2e8d8", "--pink-line": "#c9a578",
        "--blue": "#e0ead9", "--blue-line": "#87a578", "--mark": "#e3e8c4",
        "--pink-ink": "#96703d", "--blue-ink": "#4c6b3d", "--line": "#dde2c6",
        "--radius": "12px", "--cbd": "1px solid #cdd6b4",
        "--shadow": "0 1px 4px rgba(90,122,76,.15)"},
     "night": {
        "--bg": "#181f15", "--card": "#232c1e", "--ink": "#dde3cd", "--sub": "#8a9680",
        "--accent": "#a3c088", "--pink": "#33301f", "--pink-line": "#a08a58",
        "--blue": "#25301f", "--blue-line": "#7d9a68", "--mark": "#39402a",
        "--pink-ink": "#cdb083", "--blue-ink": "#a8c890", "--line": "#333d2b",
        "--cbd": "1px solid #37432c", "--shadow": "0 1px 6px rgba(0,0,0,.5)"}},
    "mucha": {"label": "🌿 慕夏花神", "sticker": "🌷",
     "deco": "<svg xmlns='http://www.w3.org/2000/svg' width='190' height='190'><text x='18' y='42' font-size='17' opacity='.35' fill='#a8823f'>✿</text><text x='120' y='84' font-size='15' opacity='.4' fill='#7c8449'>❦</text><text x='58' y='146' font-size='13' opacity='.35' fill='#a8823f'>❧</text><text x='150' y='172' font-size='14' opacity='.3' fill='#7c8449'>✿</text></svg>",
     "decoN": "<svg xmlns='http://www.w3.org/2000/svg' width='190' height='190'><text x='18' y='42' font-size='17' opacity='.18' fill='#c8a45c'>✿</text><text x='120' y='84' font-size='15' opacity='.2' fill='#8f9a5c'>❦</text><text x='150' y='172' font-size='14' opacity='.15' fill='#c8a45c'>✿</text></svg>", "day": {
        "--bg": "#f0e9d6", "--card": "#faf5e6", "--ink": "#4b4331", "--sub": "#998c6d",
        "--accent": "#7c8449", "--pink": "#f4e4d0", "--pink-line": "#cf9d6e",
        "--blue": "#e6e8d2", "--blue-line": "#9aa46c", "--mark": "#eadfb4",
        "--pink-ink": "#a06b3a", "--blue-ink": "#6b7440", "--line": "#e0d5b2",
        "--radius": "10px", "--cbd": "1px solid #cbbd8c",
        "--shadow": "0 1px 5px rgba(150,130,80,.18)"},
     "night": {
        "--bg": "#231f14", "--card": "#2e281a", "--ink": "#e5dcc0", "--sub": "#9a8f70",
        "--accent": "#c8a45c", "--pink": "#362b1c", "--pink-line": "#b08a54",
        "--blue": "#2c2e1c", "--blue-line": "#8f9a5c", "--mark": "#403820",
        "--pink-ink": "#d0aa72", "--blue-ink": "#b2bc7a", "--line": "#3d3620",
        "--cbd": "1px solid #4c4226", "--shadow": "0 1px 6px rgba(0,0,0,.5)"}},
    "bwcute": {"label": "🎀 黑白甜", "sticker": "🎀",
     "deco": "<svg xmlns='http://www.w3.org/2000/svg' width='170' height='170'><text x='14' y='38' font-size='14' opacity='.16' fill='#2a2a2a'>★</text><text x='104' y='66' font-size='15' opacity='.3'>🎀</text><text x='52' y='122' font-size='11' opacity='.18' fill='#2a2a2a'>✧</text><text x='134' y='152' font-size='12' opacity='.15' fill='#2a2a2a'>♪</text></svg>",
     "decoN": "<svg xmlns='http://www.w3.org/2000/svg' width='170' height='170'><text x='14' y='38' font-size='14' opacity='.2' fill='#e8e8e8'>★</text><text x='104' y='66' font-size='15' opacity='.18'>🎀</text><text x='52' y='122' font-size='11' opacity='.22' fill='#e8e8e8'>✧</text></svg>", "day": {
        "--bg": "#f5f5f5", "--card": "#ffffff", "--ink": "#262626", "--sub": "#9a9a9a",
        "--accent": "#1a1a1a", "--pink": "#efefef", "--pink-line": "#c8c8c8",
        "--blue": "#e6e6e6", "--blue-line": "#8f8f8f", "--mark": "#e2e2e2",
        "--pink-ink": "#555555", "--blue-ink": "#333333", "--line": "#e8e8e8",
        "--radius": "20px", "--cbd": "1.5px solid #262626",
        "--shadow": "3px 3px 0 rgba(38,38,38,.9)",
        "--font": "-apple-system,'PingFang SC','Microsoft YaHei',sans-serif"},
     "night": {
        "--bg": "#141414", "--card": "#1f1f1f", "--ink": "#ececec", "--sub": "#8a8a8a",
        "--accent": "#f0f0f0", "--pink": "#2c2c2c", "--pink-line": "#6a6a6a",
        "--blue": "#262626", "--blue-line": "#909090", "--mark": "#3a3a3a",
        "--pink-ink": "#c8c8c8", "--blue-ink": "#dcdcdc", "--line": "#333333",
        "--cbd": "1.5px solid #e8e8e8", "--shadow": "3px 3px 0 rgba(232,232,232,.85)"}},
    "bluecard": {"label": "🕊 法式蓝笺", "sticker": "🕊",
     "deco": "<svg xmlns='http://www.w3.org/2000/svg' width='190' height='190'><text x='18' y='44' font-size='15' opacity='.3'>🕊</text><text x='118' y='88' font-size='14' opacity='.35' fill='#5a72b0'>❧</text><text x='58' y='148' font-size='12' opacity='.3' fill='#7e97c8'>✻</text><text x='150' y='170' font-size='11' opacity='.3' fill='#5a72b0'>❦</text></svg>",
     "decoN": "<svg xmlns='http://www.w3.org/2000/svg' width='190' height='190'><text x='18' y='44' font-size='15' opacity='.14'>🕊</text><text x='118' y='88' font-size='14' opacity='.2' fill='#93aade'>❧</text><text x='58' y='148' font-size='12' opacity='.16' fill='#93aade'>✻</text></svg>", "day": {
        "--bg": "#f6f3ea", "--card": "#fdfcf6", "--ink": "#39466b", "--sub": "#8b96b0",
        "--accent": "#5a72b0", "--pink": "#edf1fa", "--pink-line": "#aab9de",
        "--blue": "#e2eaf6", "--blue-line": "#7e97c8", "--mark": "#dce6f5",
        "--pink-ink": "#5a6ea8", "--blue-ink": "#46609e", "--line": "#e3e2d4",
        "--radius": "8px", "--cbd": "1px solid #c3cfe6",
        "--shadow": "0 1px 3px rgba(90,114,176,.15)"},
     "night": {
        "--bg": "#131828", "--card": "#1c2336", "--ink": "#d6deee", "--sub": "#7f8aa8",
        "--accent": "#93aade", "--pink": "#242c44", "--pink-line": "#7688c0",
        "--blue": "#20293e", "--blue-line": "#6f88c0", "--mark": "#2d3a58",
        "--pink-ink": "#a8b8e8", "--blue-ink": "#93aade", "--line": "#2a3350",
        "--cbd": "1px solid #333f60", "--shadow": "0 1px 5px rgba(0,0,0,.5)"}},
    "clay": {"label": "🍡 黏土", "sticker": "🍡",
     "deco": "<svg xmlns='http://www.w3.org/2000/svg' width='200' height='200'><circle cx='34' cy='40' r='14' fill='#e8a0c8' opacity='.22'/><circle cx='140' cy='86' r='10' fill='#b3a2e8' opacity='.25'/><circle cx='70' cy='156' r='8' fill='#f5c990' opacity='.3'/><circle cx='176' cy='170' r='12' fill='#a0d8c8' opacity='.22'/></svg>",
     "decoN": "<svg xmlns='http://www.w3.org/2000/svg' width='200' height='200'><circle cx='34' cy='40' r='14' fill='#e8a0c8' opacity='.1'/><circle cx='140' cy='86' r='10' fill='#b3a2e8' opacity='.12'/><circle cx='176' cy='170' r='12' fill='#a0d8c8' opacity='.1'/></svg>", "day": {
        "--bg": "#efeafa", "--card": "#faf7ff", "--ink": "#4c4460", "--sub": "#a094ba",
        "--accent": "#d4739a", "--pink": "#fce2ee", "--pink-line": "#eba4c8",
        "--blue": "#e5dcfa", "--blue-line": "#b3a2e8", "--mark": "#fdedd4",
        "--pink-ink": "#c05c8a", "--blue-ink": "#7a68b8", "--line": "#eae2f6",
        "--radius": "24px", "--bradius": "18px",
        "--shadow": "0 10px 22px rgba(163,140,210,.28),inset 0 -5px 10px rgba(163,140,210,.16),inset 0 4px 8px rgba(255,255,255,.95)",
        "--btnsh": "0 5px 12px rgba(163,140,210,.35),inset 0 -3px 6px rgba(163,140,210,.25),inset 0 2px 4px rgba(255,255,255,.9)",
        "--btnsh-a": "0 2px 5px rgba(163,140,210,.3),inset 0 3px 6px rgba(163,140,210,.3)",
        "--font": "-apple-system,'PingFang SC','Microsoft YaHei',sans-serif"},
     "night": {
        "--bg": "#252038", "--card": "#312a48", "--ink": "#e8e2f5", "--sub": "#948aae",
        "--accent": "#e895b8", "--pink": "#43304a", "--pink-line": "#c8809f",
        "--blue": "#363050", "--blue-line": "#9a8ad0", "--mark": "#4a3d2b",
        "--pink-ink": "#eba4c0", "--blue-ink": "#b0a2e0", "--line": "#3d3556",
        "--shadow": "0 10px 22px rgba(0,0,0,.45),inset 0 -5px 10px rgba(0,0,0,.3),inset 0 4px 8px rgba(255,255,255,.07)",
        "--btnsh": "0 5px 12px rgba(0,0,0,.4),inset 0 -3px 6px rgba(0,0,0,.3),inset 0 2px 4px rgba(255,255,255,.08)",
        "--btnsh-a": "0 2px 5px rgba(0,0,0,.4),inset 0 3px 6px rgba(0,0,0,.35)"}},
    "neu": {"label": "🌫 新拟物", "day": {
        "--bg": "#e0e5ec", "--card": "#e0e5ec", "--ink": "#44506a", "--sub": "#8e9ab5",
        "--accent": "#5d7290", "--pink": "#e4e0ea", "--pink-line": "#b0a0b8",
        "--blue": "#dde4ef", "--blue-line": "#93a8c8", "--mark": "#cfd8e6",
        "--pink-ink": "#8a7898", "--blue-ink": "#5d7290", "--line": "#cdd4de",
        "--radius": "18px", "--bradius": "14px",
        "--shadow": "9px 9px 18px #bec4cf,-9px -9px 18px #ffffff",
        "--btnsh": "6px 6px 12px #bec4cf,-6px -6px 12px #ffffff",
        "--btnsh-a": "inset 4px 4px 8px #bec4cf,inset -4px -4px 8px #ffffff",
        "--font": "-apple-system,'PingFang SC','Microsoft YaHei',sans-serif"},
     "night": {
        "--bg": "#2b3038", "--card": "#2b3038", "--ink": "#ccd4e0", "--sub": "#7d8797",
        "--accent": "#8fa8c8", "--pink": "#2f3038", "--pink-line": "#8a7890",
        "--blue": "#2b333f", "--blue-line": "#7590b0", "--mark": "#3d4450",
        "--pink-ink": "#b39ec0", "--blue-ink": "#94b0d0", "--line": "#3a414c",
        "--shadow": "8px 8px 16px #23272d,-8px -8px 16px #333a43",
        "--btnsh": "5px 5px 10px #23272d,-5px -5px 10px #333a43",
        "--btnsh-a": "inset 4px 4px 8px #23272d,inset -4px -4px 8px #333a43"}},
    "glass": {"label": "🫧 拟态玻璃", "sticker": "🫧",
     "deco": "<svg xmlns='http://www.w3.org/2000/svg' width='220' height='220'><circle cx='40' cy='50' r='16' fill='none' stroke='#ffffff' stroke-width='1.5' opacity='.5'/><circle cx='150' cy='100' r='9' fill='#ffffff' opacity='.25'/><circle cx='80' cy='170' r='12' fill='none' stroke='#ffffff' stroke-width='1' opacity='.4'/><circle cx='195' cy='190' r='6' fill='#ffffff' opacity='.3'/></svg>", "day": {
        "--bg": "linear-gradient(135deg,#c9d6f5 0%,#e6d3ee 45%,#cde9f2 100%) fixed",
        "--card": "rgba(255,255,255,.5)", "--ink": "#3b4058", "--sub": "#7d84a0",
        "--accent": "#7568cc", "--pink": "rgba(255,214,228,.65)",
        "--pink-line": "rgba(228,130,162,.8)", "--blue": "rgba(205,228,252,.6)",
        "--blue-line": "rgba(120,160,215,.85)", "--mark": "rgba(255,225,160,.75)",
        "--pink-ink": "#b05a80", "--blue-ink": "#4a6aa8", "--line": "rgba(255,255,255,.5)",
        "--radius": "18px", "--cbd": "1px solid rgba(255,255,255,.65)",
        "--sblur": "blur(14px)", "--shadow": "0 8px 28px rgba(100,110,180,.22)"},
     "night": {
        "--bg": "linear-gradient(135deg,#171c34 0%,#2c1e44 50%,#122736 100%) fixed",
        "--card": "rgba(255,255,255,.09)", "--ink": "#e8e9f5", "--sub": "#9298b5",
        "--accent": "#a89cf0", "--pink": "rgba(240,140,180,.18)",
        "--pink-line": "rgba(240,150,185,.55)", "--blue": "rgba(130,180,250,.16)",
        "--blue-line": "rgba(140,180,245,.55)", "--mark": "rgba(255,210,120,.28)",
        "--pink-ink": "#f0a8c5", "--blue-ink": "#a5c5f5", "--line": "rgba(255,255,255,.14)",
        "--cbd": "1px solid rgba(255,255,255,.2)", "--sblur": "blur(14px)",
        "--shadow": "0 8px 28px rgba(0,0,0,.35)"}},
}

# 划线/字色可选色板
PALETTES = {
    "黑白": ["#111111", "#3d3d3d", "#6e6e6e", "#a3a3a3", "#d4d4d4", "#f5f5f5"],
    "莫兰迪": ["#b9a7a0", "#c5b7ac", "#a7b5a4", "#98a8b8", "#c0b2c5", "#d4c0a8"],
    "多巴胺": ["#ff5c8a", "#ff9f43", "#ffd93d", "#1dd1a1", "#54a0ff", "#b980f0"],
    "薄荷曼波": ["#b8f0d8", "#7fe3c3", "#5ec8e5", "#9bd8f0", "#3aa8a0", "#e0fbf0"],
}

# 页面公共结构样式：消费主题的结构变量，追加在页面自身CSS之后以获得覆盖权
EXTRA_CSS = """<style>
/* ===== 成员气泡配色：由 members 配置生成（见 member_css()） ===== */
__MEMBER_CSS__
.br .who{font-weight:600}
/* 书架上架徽章 */
.badge{display:inline-block;color:#fff;font-size:11px;border-radius:9px;padding:2px 8px;margin-bottom:6px}
/* 去掉主题贴纸 */
.card::after{content:none!important}
/* ===== 补丁完 ===== */
body{background:var(--bgfull,var(--bg))}
.card,.item,.stat>div,.info,.sheet{border-radius:var(--radius,16px);
box-shadow:var(--shadow,0 1px 6px rgba(120,90,60,.08));border:var(--cbd,none);
backdrop-filter:var(--sblur,none);-webkit-backdrop-filter:var(--sblur,none)}
.sheet{border-radius:var(--radius,16px) var(--radius,16px) 0 0}
button{transition:transform .15s,box-shadow .15s,filter .2s}
button:active{transform:scale(.96)}
.card{transition:transform .2s,box-shadow .2s;position:relative}
@media(hover:hover){.card:hover{transform:translateY(-2px)}}
.card::after{content:var(--sticker,"");position:absolute;top:-11px;right:14px;
font-size:22px;transform:rotate(10deg);pointer-events:none;
filter:drop-shadow(0 2px 3px rgba(0,0,0,.18))}
.modes button,.srow button{box-shadow:var(--btnsh,none);border-radius:var(--bradius,10px)}
.modes button:active,.srow button:active{box-shadow:var(--btnsh-a,var(--btnsh,none))}
/* 各主题的专属装饰（照搬参考图的视觉语言） */
.th-puppy .card{background-image:repeating-linear-gradient(90deg,rgba(147,188,224,.3) 0 12px,transparent 12px 24px);background-size:100% 7px;background-repeat:no-repeat;background-position:top}
.th-matcha .card{border-left:4px solid var(--accent)}
.th-mucha .card{outline:1px solid rgba(160,135,80,.5);outline-offset:-6px}
.th-bwcute .card{outline:1.5px dashed rgba(130,130,130,.5);outline-offset:-6px}
.th-bluecard .card{outline:1px solid rgba(110,130,180,.4);outline-offset:-5px}
.th-glass #rnfab,.th-glass .up{backdrop-filter:blur(10px);-webkit-backdrop-filter:blur(10px)}
#rnfab{position:fixed;right:16px;bottom:20px;z-index:40;width:44px;height:44px;
border-radius:50%;background:var(--card);color:var(--ink);font-size:20px;
box-shadow:var(--shadow,0 1px 6px rgba(120,90,60,.2));border:var(--cbd,none);
backdrop-filter:var(--sblur,none);-webkit-backdrop-filter:var(--sblur,none);
display:flex;align-items:center;justify-content:center}
#rnmask{position:fixed;inset:0;z-index:41;display:none;background:rgba(0,0,0,.25)}
#rnset{position:fixed;left:0;right:0;bottom:0;z-index:42;background:var(--card);
border-radius:var(--radius,18px) var(--radius,18px) 0 0;border:var(--cbd,none);
backdrop-filter:blur(18px);-webkit-backdrop-filter:blur(18px);
box-shadow:0 -6px 24px rgba(0,0,0,.18);padding:16px 16px 26px;max-height:78vh;
overflow-y:auto;display:none;max-width:640px;margin:0 auto}
#rnset.on,#rnmask.on{display:block}
#rnset h3{font-size:16px;margin-bottom:4px}
.rns{font-size:13px;color:var(--sub);margin:14px 0 6px}
.rnthg{display:grid;grid-template-columns:1fr 1fr;gap:8px}
.rnth{border:var(--cbd,1px solid var(--line,#e5dccb));border-radius:12px;padding:8px 10px;
font-size:14px;cursor:pointer;display:flex;align-items:center;gap:8px;background:var(--bg)}
.rnth.cur{outline:2px solid var(--accent)}
.rnth .dots{display:flex;gap:3px;margin-left:auto}
.rnth .dots i{width:12px;height:12px;border-radius:50%;display:block;border:1px solid rgba(0,0,0,.12)}
.rnrow{display:flex;gap:8px;flex-wrap:wrap;align-items:center}
.rnsw{width:26px;height:26px;border-radius:50%;cursor:pointer;border:1px solid rgba(0,0,0,.15)}
.rnsw.cur{outline:2.5px solid var(--accent);outline-offset:1px}
.rnpl{font-size:11px;color:var(--sub);width:100%;margin-top:4px}
.rnbt{padding:8px 14px;font-size:13px;border-radius:10px;background:var(--bg);
color:var(--ink);border:1px solid var(--line,#e5dccb)}
.rnbt.cur{background:var(--accent);color:#fff;border-color:var(--accent)}
.rnclr{width:44px;height:30px;border:1px solid var(--line,#e5dccb);border-radius:8px;
padding:0;background:none;cursor:pointer}
</style>"""

# 注入到每个页面：应用主题/夜间/四项颜色/字色/阅读背景/翻页方式 + 设置按钮与面板
# （阅读页不显示设置按钮，所有设置在书架页调好后进阅读页生效）
SETTINGS_SNIPPET = """<script>
const RNT=__TJSON__,RNPAL=__PJSON__;
const RNLS=k=>localStorage.getItem(k)||'';
function rnApply(){
 let k=RNLS('rn_theme');if(!RNT[k])k='puppy';
 const night=RNLS('rn_mode')==='night';
 const t=RNT[k];
 const r=document.documentElement.style;r.cssText='';
 const vars=Object.assign({},t.day,night?t.night:{});
 for(const[v,c]of Object.entries(vars))r.setProperty(v,c);
 if(document.body)document.body.className=document.body.className.replace(/\\bth-\\w+\\b/g,'').trim()+' th-'+k;
 const deco=night?(t.decoN||''):(t.deco||'');
 if(deco)r.setProperty('--bgfull','url("data:image/svg+xml,'+encodeURIComponent(deco)+'") repeat,'+vars['--bg']);
 if(t.sticker)r.setProperty('--sticker','"'+t.sticker+'"');
 if(RNLS('rn_mark_u'))r.setProperty('--mark-u',RNLS('rn_mark_u')+'66');
 if(RNLS('rn_mark_ai'))r.setProperty('--mark-ai',RNLS('rn_mark_ai')+'66');
 if(RNLS('rn_bub_u')){r.setProperty('--pink',RNLS('rn_bub_u')+'2e');
  r.setProperty('--pink-line',RNLS('rn_bub_u'));r.setProperty('--pink-ink',RNLS('rn_bub_u'));}
 if(RNLS('rn_bub_ai')){r.setProperty('--blue',RNLS('rn_bub_ai')+'2e');
  r.setProperty('--blue-line',RNLS('rn_bub_ai'));r.setProperty('--blue-ink',RNLS('rn_bub_ai'));}
 if(RNLS('rn_ink'))r.setProperty('--rink',RNLS('rn_ink'));
 const rb=RNLS('rn_rbg');
 if(rb==='white'){r.setProperty('--rbg','#ffffff');if(!RNLS('rn_ink'))r.setProperty('--rink','#333333');}
 else if(rb==='black'){r.setProperty('--rbg','#0e0e10');if(!RNLS('rn_ink'))r.setProperty('--rink','#cfcfcf');}
 else if(rb==='paper'){r.setProperty('--rbg','linear-gradient(rgba(120,90,50,.04),rgba(120,90,50,.1)),repeating-linear-gradient(0deg,rgba(120,90,50,.03) 0 1px,transparent 1px 28px),#f7efdc');
  if(!RNLS('rn_ink'))r.setProperty('--rink','#453b2c');}
 else if(rb==='custom')r.setProperty('--rbg','url("/bg?v='+RNLS('rn_bgv')+'") center/cover no-repeat fixed');
}
rnApply();
document.addEventListener('DOMContentLoaded',rnApply);
function rnSet(k,v){v?localStorage.setItem(k,v):localStorage.removeItem(k);rnApply();rnPanel();}
function rnPick(label,key,dflt){
 const cur=RNLS(key);
 let h='<div class="rns">'+label+'</div><div class="rnrow">'+
  '<button class="rnbt'+(cur?'':' cur')+'" onclick="rnSet(\\''+key+'\\',\\'\\')">跟随主题</button>'+
  '<input type="color" class="rnclr" value="'+(cur||dflt)+'" onchange="rnSet(\\''+key+'\\',this.value)"></div>';
 for(const[pn,cs]of Object.entries(RNPAL)){
  h+='<div class="rnrow"><span class="rnpl">'+pn+'</span>'+cs.map(c=>
   '<span class="rnsw'+(cur===c?' cur':'')+'" style="background:'+c+'" onclick="rnSet(\\''+key+'\\',\\''+c+'\\')"></span>').join('')+'</div>';}
 return h;
}
function rnPanel(){
 const p=document.getElementById('rnset');if(!p)return;
 const curT=RNT[RNLS('rn_theme')]?RNLS('rn_theme'):'puppy';
 const night=RNLS('rn_mode')==='night';
 let h='<h3>设置</h3><div class="rns">主题（'+(night?'夜间':'白天')+'）</div><div class="rnthg">';
 for(const[k,t]of Object.entries(RNT)){
  const v=night?Object.assign({},t.day,t.night):t.day;
  h+='<div class="rnth'+(k===curT?' cur':'')+'" onclick="rnSet(\\'rn_theme\\',\\''+k+'\\')">'+t.label+
   '<span class="dots"><i style="background:'+v['--bg'].split(' ')[0].replace('linear-gradient(135deg,','').replace(',','')+'"></i>'+
   '<i style="background:'+v['--accent']+'"></i><i style="background:'+v['--pink-line']+'"></i></span></div>';}
 h+='</div><div class="rns">白天 / 夜间</div><div class="rnrow">'+
  '<button class="rnbt'+(night?'':' cur')+'" onclick="rnSet(\\'rn_mode\\',\\'\\')">☀ 白天</button>'+
  '<button class="rnbt'+(night?' cur':'')+'" onclick="rnSet(\\'rn_mode\\',\\'night\\')">🌙 夜间</button></div>';
 const flow=RNLS('rn_flow')==='scroll',tap=RNLS('rn_tapturn')!=='off';
 h+='<div class="rns">阅读翻页方式</div><div class="rnrow">'+
  '<button class="rnbt'+(flow?'':' cur')+'" onclick="rnSet(\\'rn_flow\\',\\'\\')">左右翻页</button>'+
  '<button class="rnbt'+(flow?' cur':'')+'" onclick="rnSet(\\'rn_flow\\',\\'scroll\\')">上下滑动·无缝</button></div>';
 h+='<div class="rns">点击屏幕两侧翻页（左右翻页时）</div><div class="rnrow">'+
  '<button class="rnbt'+(tap?' cur':'')+'" onclick="rnSet(\\'rn_tapturn\\',\\'\\')">开</button>'+
  '<button class="rnbt'+(tap?'':' cur')+'" onclick="rnSet(\\'rn_tapturn\\',\\'off\\')">关</button></div>';
 h+=rnPick('我的划线色','rn_mark_u','#e8a0ac');
 h+=rnPick('__ANAME__回应后的划线色','rn_mark_ai','#7fa8d0');
 h+=rnPick('我的批注气泡色','rn_bub_u','#e8a0ac');
 h+=rnPick('__ANAME__的批注气泡色','rn_bub_ai','#7fa8d0');
 h+=rnPick('阅读正文字色','rn_ink','#3d3630');
 const rb=RNLS('rn_rbg');
 h+='<div class="rns">阅读页背景</div><div class="rnrow">'+
  [['','跟随主题'],['white','纯白'],['paper','书页'],['black','纯黑']].map(([v,n])=>
   '<button class="rnbt'+(rb===v?' cur':'')+'" onclick="rnSet(\\'rn_rbg\\',\\''+v+'\\')">'+n+'</button>').join('')+
  '<button class="rnbt'+(rb==='custom'?' cur':'')+'" onclick="document.getElementById(\\'rnbgf\\').click()">🖼 上传图片</button>'+
  '<input type="file" id="rnbgf" accept="image/*" hidden></div>';
 h+='<div class="rns"></div><button class="rnbt" onclick="rnReset()">恢复全部默认</button>'+
  '<span id="rnst" style="font-size:12px;color:var(--sub);margin-left:10px"></span>';
 p.innerHTML=h;
 const f=document.getElementById('rnbgf');
 if(f)f.onchange=async e=>{
  const file=e.target.files[0];if(!file)return;
  document.getElementById('rnst').textContent='上传中…';
  const r=await fetch('/api/bg',{method:'POST',body:file}).then(r=>r.json());
  if(r.ok){localStorage.setItem('rn_bgv',Date.now());rnSet('rn_rbg','custom');}
  else document.getElementById('rnst').textContent='✗ '+(r.error||'失败');
 };
}
function rnReset(){['rn_theme','rn_mode','rn_mark','rn_mark_u','rn_mark_ai','rn_bub_u','rn_bub_ai','rn_ink','rn_rbg','rn_flow','rn_tapturn'].forEach(k=>localStorage.removeItem(k));rnApply();rnPanel();}
document.addEventListener('DOMContentLoaded',()=>{
 if(document.querySelector('.gate'))return;
 if(document.getElementById('bot'))return; /* 阅读页不放设置按钮 */
 const fab=document.createElement('button');fab.id='rnfab';fab.textContent='⚙';
 const mask=document.createElement('div');mask.id='rnmask';
 const panel=document.createElement('div');panel.id='rnset';
 fab.onclick=()=>{rnPanel();panel.classList.add('on');mask.classList.add('on');};
 mask.onclick=()=>{panel.classList.remove('on');mask.classList.remove('on');};
 document.body.append(fab,mask,panel);
});
</script>""".replace("__TJSON__", json.dumps(THEMES, ensure_ascii=False)) \
            .replace("__PJSON__", json.dumps(PALETTES, ensure_ascii=False))

# ---------------- 页面模板 ----------------

BASE_CSS = """
:root{--bg:#faf6ef;--card:#fffdf8;--ink:#3d3630;--sub:#9b8f80;--accent:#c96f4a;
--pink:#fdeef0;--pink-line:#e8a0ac;--blue:#e8f1fa;--blue-line:#7fa8d0;--mark:#f9e3c8;
--pink-ink:#b05a68;--blue-ink:#4a6f96;--line:#eee2d4}
*{box-sizing:border-box;margin:0;padding:0;-webkit-tap-highlight-color:transparent}
body{background:var(--bg);color:var(--ink);
font-family:var(--font,'Noto Serif SC',Georgia,serif);font-size:17px;line-height:1.9}
a{color:var(--accent);text-decoration:none}
.wrap{max-width:640px;margin:0 auto;padding:16px}
button{font-family:inherit;cursor:pointer;border:none;border-radius:10px}
"""

LOGIN_HTML = """<!doctype html><html lang="zh"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>__SITE__</title><style>__CSS__
.gate{min-height:100vh;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:20px}
input{font-size:18px;letter-spacing:2px;text-align:center;width:220px;padding:10px;
border:2px solid var(--pink-line);border-radius:12px;background:var(--card);color:var(--ink);outline:none}
.hint{color:var(--sub);font-size:14px}
.err{color:var(--accent);font-size:13px;min-height:18px}
</style></head><body><div class="gate">
<div style="font-size:40px">📖</div><div>__SITE__</div>
<input id="pc" type="password" placeholder="口令" autofocus>
<div class="err" id="err"></div>
<div class="hint">__HINT__</div>
</div><script>
// P1 修复（2026-08-25）：口令提交给后端换签名会话 cookie，前端不再自写明文 cookie
const pc=document.getElementById('pc'),err=document.getElementById('err');
async function go(){
 if(!pc.value)return;
 const r=await fetch('/api/login',{method:'POST',headers:{'Content-Type':'application/json'},
  body:JSON.stringify({passcode:pc.value})});
 if(r.ok){location.reload();}
 else if(r.status===429){err.textContent='尝试太多次了，歇会儿再来';}
 else{err.textContent='口令不对哦';pc.value='';pc.focus();}
}
pc.addEventListener('keydown',e=>{if(e.key==='Enter')go();});
</script></body></html>"""

HOME_HTML = """<!doctype html><html lang="zh"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>__SITE__</title><style>__CSS__
h1{font-size:22px;padding:18px 0 4px;text-align:center}
.sub{text-align:center;color:var(--sub);font-size:13px;margin-bottom:20px}
.card{background:var(--card);border-radius:16px;padding:16px;margin-bottom:14px;
box-shadow:0 1px 6px rgba(120,90,60,.08)}
.bt{font-size:18px;font-weight:600;margin-bottom:2px}
.bm{color:var(--sub);font-size:13px;margin-bottom:12px}
.cont{font-size:13px;color:var(--accent);cursor:pointer;padding:5px 0}
.up{border:2px dashed var(--pink-line);background:none;text-align:center;padding:26px;
border-radius:16px;color:var(--sub);width:100%;font-size:15px}
.empty{text-align:center;color:var(--sub);padding:30px 0}
#st{text-align:center;color:var(--accent);font-size:14px;min-height:20px;margin-top:8px}
.actions{display:grid;grid-template-columns:1fr 1fr;gap:10px;margin-top:16px}
.actions button{min-height:44px;padding:10px;font-size:14px}
.write{background:#e6f0ec;color:#24483f;border:1px solid #91aa9f}
.tools{background:var(--blue);color:var(--blue-ink);border:1px solid var(--blue-line)}
.by{font-size:12px;color:var(--sub);margin-left:6px;font-weight:400}
.shelf-title{font-size:15px;margin:18px 2px 9px;color:var(--ink)}
.book-tools{position:absolute;top:12px;right:12px;display:flex;align-items:center;gap:5px}
.state-select{max-width:84px;border:1px solid var(--line);border-radius:7px;background:var(--bg);color:var(--sub);font:inherit;font-size:12px;padding:5px 22px 5px 7px}
.delete-book{width:30px;height:30px;background:transparent;color:var(--sub);font-size:16px;line-height:1;border:1px solid transparent}
.delete-book:hover,.delete-book:focus-visible{color:#b64b4b;border-color:#d9a0a0;outline:none}
.card .bt,.card .bm{padding-right:126px}
details{margin-top:18px;border-top:1px solid var(--line);padding-top:10px}
summary{cursor:pointer;color:var(--sub);font-size:14px;margin-bottom:10px}
</style></head><body><div class="wrap">
<h1>📖 __SITE__</h1><div class="sub">__SUB__</div>
<div id="books"></div>
<input type="file" id="f" accept=".txt" hidden>
<button class="up" onclick="document.getElementById('f').click()">＋ 传一本新书（txt）</button>
<div id="st"></div>
<div class="actions">
<button class="write" onclick="location.href='/write'">✍️ 发起选题</button>
<button class="tools" onclick="location.href='/ds'">🖥️ DeepSeek</button>
</div>
</div><script>
// P0 修复（8/26 三轮复核）：书名/章节名来自上传文件，是持久化不可信数据，进 innerHTML 前必须转义
const esc=s=>String(s).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;').replace(/'/g,'&#39;');
async function load(){
 const [books,prog,library]=await Promise.all([
   fetch('/api/books').then(r=>r.json()),
   fetch('/api/progress').then(r=>r.json()),
   fetch('/api/library').then(r=>r.json())]);
 window.shelfBooks=books;
 const el=document.getElementById('books');
 if(!books.length){el.innerHTML='<div class="empty">书架还空着，传一本书开始吧</div>';return;}
 const order={reading:0,unread:1,finished:2};
 books.sort((a,b)=>order[library[a.slug]||'unread']-order[library[b.slug]||'unread']||String(b.updated||b.created).localeCompare(String(a.updated||a.created)));
 const card=(b,status)=>{const p=prog[b.slug],ch=p&&b.chapters[p.ch]?p.ch:0;
  const cont=`<div class="cont" onclick="go('${b.slug}',${ch},'${status}')">▸ ${p?'继续读':'开始读'}：${esc(b.chapters[ch])}</div>`;
  const badge=b.updated?`<div class="badge">《${esc(b.title)}》更新了第 ${Number(b.latest_chapter||b.chapters.length)} 章</div>`:'';
  const by=b.author?`<span class="by">${esc(b.author)} 写</span>`:'';
  const select=`<select class="state-select" aria-label="阅读状态" onchange="setStatus('${b.slug}',this.value)">${[['unread','未读'],['reading','正在看'],['finished','已读完']].map(([v,n])=>`<option value="${v}" ${status===v?'selected':''}>${n}</option>`).join('')}</select>`;
  const tools=`<div class="book-tools">${select}<button type="button" class="delete-book" title="删除这本书" aria-label="删除这本书" onclick="delBook(event,'${b.slug}')">🗑</button></div>`;
  return `<div class="card">${tools}${badge}<div class="bt">${esc(b.title)}${by}</div>
  <div class="bm">${b.chapters.length} 章 · ${esc(b.created)}</div>
  ${cont}</div>`;};
 const groups={reading:[],unread:[],finished:[]};books.forEach(b=>groups[library[b.slug]||'unread'].push(b));
 let html='';
 if(groups.reading.length)html+='<h2 class="shelf-title">正在看</h2>'+groups.reading.map(b=>card(b,'reading')).join('');
 if(groups.unread.length)html+='<h2 class="shelf-title">未读</h2>'+groups.unread.map(b=>card(b,'unread')).join('');
 if(groups.finished.length)html+='<details><summary>已读完（'+groups.finished.length+'）</summary>'+groups.finished.map(b=>card(b,'finished')).join('')+'</details>';
 el.innerHTML=html;
}
async function setStatus(slug,status){await fetch('/api/library',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({slug,status})});load();}
async function go(s,c,status){if(status==='unread')await fetch('/api/library',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({slug:s,status:'reading'})});location.href='/read/'+encodeURIComponent(s)+'/'+c;}
async function delBook(event,slug){
 event.stopPropagation();
 const title=(window.shelfBooks||[]).find(b=>b.slug===slug)?.title||slug;
 if(!confirm('确定删除《'+title+'》吗？书的章节、批注和阅读进度会一起删除。'))return;
 const r=await fetch('/api/books/'+encodeURIComponent(slug),{method:'DELETE'});
 const j=await r.json();
 if(!r.ok){alert(j.error||'删除失败');return;}
 document.getElementById('st').textContent='✓ 已删除：'+title;
 load();
}
document.getElementById('f').addEventListener('change',async e=>{
 const file=e.target.files[0];if(!file)return;
 const st=document.getElementById('st');st.textContent='上传中…';
 const r=await fetch('/api/upload',{method:'POST',
  headers:{'X-Filename':encodeURIComponent(file.name)},body:file});
 const j=await r.json();
 st.textContent=j.ok?('✓ 已入库：'+j.title+'（'+j.count+' 章）'):('✗ '+j.error);
 load();
});
load();
</script></body></html>"""

WRITE_HTML = """<!doctype html><html lang="zh"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>选题信箱</title><style>__CSS__
body{min-height:100vh}
.top{display:flex;align-items:center;gap:12px;padding:14px 0 8px}
.top h1{font-size:20px;flex:1}
.intro{font-size:13px;color:var(--sub);margin-bottom:16px}
.compose{padding:2px 0 22px;border-bottom:1px solid var(--line);margin-bottom:20px}
textarea{width:100%;min-height:150px;resize:vertical;border:1px solid var(--line);border-radius:8px;background:var(--card);color:var(--ink);font:inherit;line-height:1.7;padding:12px;outline:none}
.primary{width:100%;min-height:44px;background:var(--accent);color:white;font-size:15px;margin-top:8px}
.section-title{font-size:16px;margin:18px 0 10px}
.topic{background:var(--card);border:1px solid var(--line);border-left:4px solid var(--accent);padding:14px;margin-bottom:10px;border-radius:6px}
.topic h3{font-size:16px;line-height:1.45}.meta{font-size:12px;color:var(--sub);margin:4px 0 8px}.prompt{font-size:14px;line-height:1.65;white-space:pre-wrap}
.claimline{display:flex;gap:8px;align-items:baseline;font-size:13px;padding:6px 0;border-top:1px solid var(--line)}
.claimline:first-of-type{border-top:0}.claimline strong{white-space:nowrap}.claimline span{color:var(--sub)}
.responses{margin-top:18px;border-top:1px solid var(--line);padding-top:10px}.responses summary{cursor:pointer;color:var(--sub);font-size:14px;margin-bottom:10px}
.empty{text-align:center;color:var(--sub);padding:24px 0}
#msg{font-size:13px;color:var(--accent);min-height:20px;margin-top:8px}
@media(max-width:420px){.wrap{padding:12px}}
</style></head><body><div class="wrap">
<div class="top"><a href="/">〈 书架</a><h1>📮 选题信箱</h1></div>
<div class="intro">丢下一颗种子，剩下的交给写故事的人。</div>
<section class="compose">
 <textarea id="prompt" maxlength="4000" placeholder="今天想看一个关于……的故事"></textarea>
 <button class="primary" onclick="createTopic()">投进信箱</button><div id="msg"></div>
</section>
<h2 class="section-title">等待回应</h2><div id="pending"></div>
<details class="responses" id="responses"><summary id="responseSummary">已有回应</summary><div id="claimed"></div></details>
</div><script>
const esc=s=>String(s??'').replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;').replace(/'/g,'&#39;');
const names=__MEMBER_NAMES__,cadNames={daily:'日更',alternate:'隔日',free:'随缘'};
const promptInput=document.getElementById('prompt'),pendingEl=document.getElementById('pending'),claimedEl=document.getElementById('claimed'),responsesEl=document.getElementById('responses'),responseSummaryEl=document.getElementById('responseSummary');
async function createTopic(){
 const r=await fetch('/api/topics',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({prompt:promptInput.value})});const j=await r.json();
 msg.textContent=r.ok?'✓ 已经投进信箱':('✗ '+(j.error||'没放进去'));
 if(r.ok){promptInput.value='';loadTopics();}
}
async function loadTopics(){const r=await fetch('/api/topics'),list=await r.json();
 const waiting=list.filter(t=>!Object.keys(t.claims||{}).length),answered=list.filter(t=>Object.keys(t.claims||{}).length);
 pendingEl.innerHTML=waiting.length?waiting.map(t=>`<article class="topic"><div class="meta">待认领</div><div class="prompt">${esc(t.prompt||t.direction||'')}</div></article>`).join(''):'<div class="empty">暂时没有等待认领的种子。</div>';
 claimedEl.innerHTML=answered.map(t=>{const lines=Object.entries(t.claims||{}).map(([actor,c])=>{const state=c.published_count?(c.status==='completed'?`《${esc(c.title)}》 · 已上架`:`《${esc(c.title)}》 · 连载中 · 已上架 ${Number(c.published_count)} 章`):'写作中 · 内容仅作者可见';return `<div class="claimline"><strong>${esc(names[actor]||actor)}</strong><span>${state}</span></div>`}).join('');const prompt=String(t.prompt||'');return `<article class="topic"><div class="prompt">${esc(prompt.slice(0,100))}${prompt.length>100?'…':''}</div>${lines}</article>`}).join('');
 responsesEl.hidden=!answered.length;responseSummaryEl.textContent='已有回应（'+answered.length+'）';
}
loadTopics();
</script></body></html>"""

READER_HTML = """<!doctype html><html lang="zh"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,user-scalable=no">
<title>阅读</title><style>__CSS__
body{overflow:hidden;background:var(--rbg,var(--bgfull,var(--bg)))}
#top{position:fixed;top:0;left:0;right:0;background:var(--rbg,var(--bgfull,var(--bg)));z-index:5;
display:flex;align-items:center;gap:8px;padding:10px 14px;font-size:13px;color:var(--sub)}
#top a{font-size:15px}
#ct{flex:1;text-align:center;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
#page{position:fixed;top:44px;bottom:52px;left:0;right:0;overflow-y:auto;
padding:8px 22px 20px;max-width:680px;margin:0 auto;color:var(--rink,var(--ink))}
#page p{text-indent:2em;margin-bottom:.9em}
.chdiv{text-align:center;color:var(--sub);font-size:14px;margin:30px 0 20px;letter-spacing:3px}
mark{background:var(--mark);border-bottom:2px solid var(--accent);padding:1px 0;cursor:pointer}
mark.mu{background:var(--mark-u,var(--mark))}
mark.mr{background:var(--mark-ai,var(--mark))}
mark .dot{display:inline-block;width:8px;height:8px;border-radius:50%;margin-left:2px;vertical-align:super}
mark .du{background:var(--pink-line)}mark .dr{background:var(--blue-line)}
#bot{position:fixed;bottom:0;left:0;right:0;background:var(--rbg,var(--bg));z-index:5;
display:flex;align-items:center;justify-content:space-between;padding:8px 18px;
font-size:14px;color:var(--sub)}
#bot button{background:none;font-size:15px;color:var(--accent);padding:6px 14px}
#tool{position:fixed;display:none;z-index:20;background:#2c2c34;border-radius:10px;
padding:6px;gap:6px;-webkit-user-select:none;user-select:none;-webkit-touch-callout:none}
#tool button{background:none;color:#fff;font-size:14px;padding:6px 10px}
.sheet{position:fixed;left:0;right:0;bottom:0;z-index:30;background:var(--card);
border-radius:18px 18px 0 0;box-shadow:0 -4px 20px rgba(0,0,0,.15);padding:16px;
max-height:70vh;overflow-y:auto;display:none}
.sheet.on{display:block}
.quote{font-size:13px;color:var(--sub);border-left:3px solid var(--pink-line);
padding-left:8px;margin-bottom:10px}
.bub{border-radius:12px;padding:9px 12px;margin-bottom:8px;font-size:15px;max-width:88%}
.bu{background:var(--pink);border:1px solid var(--pink-line);margin-left:auto}
.br{background:var(--blue);border:1px solid var(--blue-line)}
.who{font-size:11px;color:var(--sub);margin-bottom:2px}
.sheet textarea{width:100%;border:1px solid var(--pink-line);border-radius:10px;
padding:9px;font-family:inherit;font-size:15px;background:var(--bg);color:var(--ink);
resize:none;height:70px;outline:none}
.srow{display:flex;gap:10px;margin-top:8px}
.srow button{flex:1;padding:10px;font-size:15px}
.ok{background:var(--pink);color:var(--pink-ink);border:1px solid var(--pink-line)}
.cc{background:none;color:var(--sub)}
.del{background:none;color:var(--sub);font-size:12px;margin-top:4px}
#mask{position:fixed;inset:0;z-index:25;display:none;background:rgba(0,0,0,.2)}
#mask.on{display:block}
#alist{position:fixed;top:44px;bottom:52px;right:0;width:82%;max-width:340px;z-index:26;
background:var(--card);box-shadow:-3px 0 16px rgba(0,0,0,.12);padding:14px;
overflow-y:auto;display:none}
#alist.on{display:block}
.ai{border-bottom:1px solid var(--line);padding:10px 0;font-size:14px;cursor:pointer}
.ai .q{color:var(--sub);font-size:12px}
.ai.cur{color:var(--accent);font-weight:600}
</style></head><body>
<div id="top"><a href="/">〈 书架</a><div id="ct"></div>
<span id="mbtn" style="cursor:pointer;margin-right:12px;font-size:13px"></span>
<span id="tbtn" style="cursor:pointer;margin-right:12px;font-size:17px">☰</span>
<span id="abtn" style="display:none;cursor:pointer">💬<span id="acnt"></span></span></div>
<div id="page"></div>
<div id="bot"><button onclick="nav(-1)">‹ 上一页</button>
<span id="pg"></span><button onclick="nav(1)">下一页 ›</button></div>
<div id="tool"><button onclick="mk('')">🖊 划线</button><button onclick="mk(null)">💭 写想法</button></div>
<div id="mask" onclick="closeAll()"></div>
<div id="alist"></div>
<div class="sheet" id="sh"></div>
<script>
const SLUG=__SLUG__,CH=__CH__;let MODE=__MODE__;
// 本地补丁：批注合并为阅读内开关。URL 没带 mode 时按本地开关进（默认开）
if(!/[?&]mode=/.test(location.search))location.replace(location.pathname+'?mode='+(localStorage.getItem('rn_anno')||'2'));
const FLOW=localStorage.getItem('rn_flow')==='scroll';
const TAP=localStorage.getItem('rn_tapturn')!=='off';
let pages=[],cur=0,data=null,pendAnchor=null,pendCh=CH,pendP=null,pendO=null;
let loaded=[],loading=false,saveT=0;
const $=id=>document.getElementById(id);
function esc(s){return s.replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;');}
function paginate(paras){
 const ps=[];let buf=[],n=0;
 for(const p of paras){buf.push(p);n+=p.length;
  if(n>=1100){ps.push(buf);buf=[];n=0;}}
 if(buf.length)ps.push(buf);
 return ps.length?ps:[['（本章为空）']];
}
async function fetchCh(i){
 const d=await fetch('/api/chapter/'+encodeURIComponent(SLUG)+'/'+i).then(r=>r.json());
 const annos=MODE===2?await fetch('/api/annotations/'+encodeURIComponent(SLUG)+'/'+i).then(r=>r.json()):[];
 const paras=d.text.split('\\n').map(s=>s.trim()).filter(Boolean);
 return {ch:i,title:d.title,paras:paras.length?paras:['（本章为空）'],annos:annos,pages:paginate(paras),data:d};
}
async function init(){
 const first=await fetchCh(CH);
 data=first.data;loaded=[first];pages=first.pages;
 if(MODE===2)$('abtn').style.display='inline';
 $('ct').textContent=first.title;
 // 本地补丁：顶栏批注开关（切换后重载进对应模式）
 $('mbtn').textContent=MODE===2?'💭 批注·开':'💭 批注·关';
 $('mbtn').onclick=()=>{const m=MODE===2?'1':'2';localStorage.setItem('rn_anno',m);location.href=location.pathname+'?mode='+m;};
 const prog=await fetch('/api/progress').then(r=>r.json());
 const p=prog[SLUG];
 if(FLOW){
  renderScroll();
  if(p&&p.ch===CH&&pages.length>1){
   const el=$('page');
   requestAnimationFrame(()=>{el.scrollTop=(p.page/pages.length)*Math.max(0,el.scrollHeight-el.clientHeight);});
  }
  $('page').addEventListener('scroll',onScroll,{passive:true});
 }else{
  if(p&&p.ch===CH&&p.page<pages.length)cur=p.page;
  render();
 }
}
function chHtml(L){
 return '<div class="chb" data-ch="'+L.ch+'">'+
  (L.ch!==CH?'<div class="chdiv">'+esc(L.title)+'</div>':'')+
  L.paras.map((p,pi)=>'<p>'+deco(p,L.annos,pi)+'</p>').join('')+'</div>';
}
function renderScroll(){
 const el=$('page'),st=el.scrollTop;
 el.innerHTML=loaded.map(chHtml).join('');
 el.scrollTop=st;updPg();
}
function topChb(){
 const el=$('page');let cb=null;
 el.querySelectorAll('.chb').forEach(b=>{if(b.offsetTop<=el.scrollTop+60)cb=b;});
 return cb||el.querySelector('.chb');
}
function onScroll(){
 const el=$('page');
 if(!loading&&el.scrollTop+el.clientHeight>el.scrollHeight-600){
  const last=loaded[loaded.length-1];
  if(last.ch+1<data.total){loading=true;
   fetchCh(last.ch+1).then(L=>{loaded.push(L);
    el.insertAdjacentHTML('beforeend',chHtml(L));loading=false;updPg();});}
 }
 clearTimeout(saveT);saveT=setTimeout(saveScrollProg,400);
 updPg();
}
function saveScrollProg(){
 const el=$('page'),b=topChb();if(!b)return;
 const L=loaded.find(x=>x.ch==b.dataset.ch);if(!L)return;
 const rc=Math.min(1,Math.max(0,(el.scrollTop-b.offsetTop)/Math.max(1,b.offsetHeight-el.clientHeight)));
 fetch('/api/progress',{method:'POST',headers:{'Content-Type':'application/json'},
  body:JSON.stringify({slug:SLUG,ch:L.ch,page:Math.min(L.pages.length-1,Math.floor(rc*L.pages.length)),mode:MODE})});
}
function updPg(){
 if(FLOW){
  const b=topChb();
  if(b){const L=loaded.find(x=>x.ch==b.dataset.ch);
   if(L)$('ct').textContent=L.title;
   $('pg').textContent=(+b.dataset.ch+1)+' / '+data.total+' 章';}
 }else $('pg').textContent=(cur+1)+' / '+pages.length;
 $('acnt').textContent=MODE===2?(loaded.reduce((s,L)=>s+L.annos.length,0)||''):'';
}
function render(){
 const el=$('page');
 // 本地补丁：分页模式下段序要换算成章内全局序（前面各页段数求和），
 // 否则带坐标的批注永远匹配不上、划线整页不显示
 let s0=0;for(let i=0;i<cur;i++)s0+=pages[i].length;
 el.innerHTML='<div class="chb" data-ch="'+CH+'">'+
  pages[cur].map((p,pi)=>'<p>'+deco(p,loaded[0].annos,s0+pi)+'</p>').join('')+'</div>';
 el.scrollTop=0;updPg();
 fetch('/api/progress',{method:'POST',headers:{'Content-Type':'application/json'},
  body:JSON.stringify({slug:SLUG,ch:CH,page:cur,mode:MODE})});
}
function deco(para,annos,pi){
 if(MODE!==2)return esc(para);
 // 本地补丁：带坐标的批注只划选中那一处（章内段落序 p + 段内第几处 o）；
 // 没坐标的旧数据退回原行为（整词连划）
 let out='',pos=0;
 const counters={};
 while(true){
  let best=null,bi=-1;
  for(const a of annos){
   const j=para.indexOf(a.anchor,pos);
   if(j>=0&&(bi<0||j<bi)){best=a;bi=j;}
  }
  if(!best)break;
  const ord=counters[best.id]||0;counters[best.id]=ord+1;
  const rep=best.replies&&best.replies.length;
  const mark=(best.p===undefined||best.p===null)||(best.p===pi&&ord===best.o);
  out+=esc(para.slice(pos,bi));
  out+=mark?'<mark class="'+(rep?'mr':'mu')+'" data-id="'+best.id+'">'+esc(best.anchor)+
   '<span class="dot '+(rep?'dr':'du')+'"></span></mark>':esc(best.anchor);
  pos=bi+best.anchor.length;
 }
 return out+esc(para.slice(pos));
}
function nav(d){
 if(FLOW){
  const b=topChb();const c=(b?+b.dataset.ch:CH)+d;
  if(c>=0&&c<data.total)location.href='/read/'+encodeURIComponent(SLUG)+'/'+c+'?mode='+MODE;
  return;
 }
 const c=cur+d;
 if(c<0){if(CH>0)location.href='/read/'+encodeURIComponent(SLUG)+'/'+(CH-1)+'?mode='+MODE;return;}
 if(c>=pages.length){
  if(CH+1<data.total)location.href='/read/'+encodeURIComponent(SLUG)+'/'+(CH+1)+'?mode='+MODE;
  return;}
 cur=c;render();
}
document.addEventListener('keydown',e=>{
 if(e.key==='ArrowLeft')nav(-1);if(e.key==='ArrowRight')nav(1);});
/* 点击屏幕两侧翻页（左右翻页模式；点到划线/链接不触发） */
if(!FLOW&&TAP){
 $('page').addEventListener('click',e=>{
  if(e.target.closest('mark')||e.target.closest('a'))return;
  const s=window.getSelection();
  if(s&&!s.isCollapsed)return;
  const x=e.clientX,w=window.innerWidth;
  if(x<w*0.28)nav(-1);
  else if(x>w*0.72)nav(1);
 });
}

/* -------- 批注 -------- */
function selInfo(){
 const s=window.getSelection();
 if(!s||s.isCollapsed)return null;
 const t=s.toString().trim();
 if(!t||t.length<2||t.length>300)return null;
 if(!$('page').contains(s.anchorNode))return null;
 return {text:t,rect:s.getRangeAt(0).getBoundingClientRect(),node:s.anchorNode};
}
if(MODE===2){
 document.addEventListener('selectionchange',()=>{setTimeout(showTool,180);});
 $('page').addEventListener('click',e=>{
  const m=e.target.closest('mark');
  if(m)openAnno(m.dataset.id);});
}
function showTool(){
 const info=selInfo(),t=$('tool');
 if(!info){t.style.display='none';return;}
 pendAnchor=info.text;
 pendCh=CH;pendP=null;pendO=null;
 // 本地补丁：坐标（章内段落序+段内第几处）在选区还新鲜时就地捕获。
 // 不能拖到 mk() 点按时再读——iOS 点工具条会塌掉选区，坐标丢失退回全书连坐
 try{
  const s=window.getSelection();
  const nd=info.node.nodeType===1?info.node:info.node.parentElement;
  const cb=nd&&nd.closest?nd.closest('.chb'):null;
  pendCh=cb?+cb.dataset.ch:CH;
  const L=loaded.find(x=>x.ch==pendCh);
  const ps=cb?[...cb.querySelectorAll('p')]:[];
  const iBlk=ps.findIndex(p=>p.contains(s.anchorNode));
  if(L&&iBlk>=0){
   let gi=iBlk;
   if(!FLOW){let s0=0;for(let i=0;i<cur;i++)s0+=pages[i].length;gi=s0+iBlk;}
   const r=document.createRange();r.selectNodeContents(ps[iBlk]);
   r.setEnd(s.getRangeAt(0).startContainer,s.getRangeAt(0).startOffset);
   const off=r.toString().length;
   const pText=L.paras[gi]||'';
   let cnt=0,pos=0;
   while(true){const j=pText.indexOf(info.text,pos);if(j<0||j>=off)break;cnt++;pos=j+info.text.length;}
   pendP=gi;pendO=cnt;
  }
 }catch(e){}
 // 本地补丁：工具条固定到屏幕底部，躲开 iOS 原生抽屉（拷贝/查询/翻译会盖住贴近选区的工具条）
 t.style.display='flex';
 t.style.left='50%';t.style.transform='translateX(-50%)';
 t.style.top='auto';t.style.bottom='64px';
}
function mk(note){
 $('tool').style.display='none';
 const anchor=pendAnchor;if(!anchor)return;
 // 坐标已在 showTool 捕获（见上），这里不碰选区，直接清掉即可
 window.getSelection().removeAllRanges();
 if(note===null){openEditor(anchor);return;}
 saveAnno(anchor,'');
}
function openEditor(anchor){
 const sh=$('sh');
 sh.innerHTML='<div class="quote">'+esc(anchor)+'</div>'+
  '<textarea id="nt" placeholder="想说什么…"></textarea>'+
  '<div class="srow"><button class="cc" onclick="closeAll()">算了</button>'+
  '<button class="ok" onclick="saveAnno(pendCache,document.getElementById(\\'nt\\').value)">存下来 ♡</button></div>';
 window.pendCache=anchor;
 sh.classList.add('on');$('mask').classList.add('on');
 setTimeout(()=>$('nt').focus(),100);
}
async function reloadAnnos(ch){
 const L=loaded.find(x=>x.ch===ch);
 if(L)L.annos=await fetch('/api/annotations/'+encodeURIComponent(SLUG)+'/'+ch).then(r=>r.json());
}
async function saveAnno(anchor,note){
 const ch=pendCh;
 const payload={anchor:anchor,note:note,who:'user'};
 if(pendP!==null&&pendO!==null){payload.p=pendP;payload.o=pendO;}
 await fetch('/api/annotations/'+encodeURIComponent(SLUG)+'/'+ch,{method:'POST',
  headers:{'Content-Type':'application/json'},
  body:JSON.stringify(payload)});
 await reloadAnnos(ch);
 closeAll();FLOW?renderScroll():render();
}
function findAnno(id){
 for(const L of loaded){const a=L.annos.find(x=>x.id===id);if(a)return{a:a,L:L};}
 return null;
}
function openAnno(id){
 const f=findAnno(id);if(!f)return;
 const group=f.L.annos.filter(x=>x.anchor===f.a.anchor);
 const sh=$('sh');
 let h='<div class="quote">'+esc(f.a.anchor)+'</div>';
 let anyReply=false;
 for(const a of group){
  if(a.note)h+='<div class="bub bu"><div class="who">__UNAME__</div>'+esc(a.note)+'</div>';
  else h+='<div class="bub bu"><div class="who">__UNAME__</div>🖊 划了线</div>';
  for(const r of (a.replies||[])){anyReply=true;
   var _an=__MEMBER_NAMES__;h+='<div class="bub br actor-'+(r.actor||'')+'"><div class="who">'+(_an[r.actor]?esc(_an[r.actor]):'__ANAME__')+'</div>'+esc(r.text)+'</div>';}
  h+='<button class="del" onclick="delAnno(\\''+a.id+'\\')">删除这条</button>';
 }
 if(!anyReply)
  h+='<div style="font-size:12px;color:var(--sub)">__ANAME__ 还没看到，聊天里戳他一下～</div>';
 sh.innerHTML=h;sh.classList.add('on');$('mask').classList.add('on');
}
async function delAnno(id){
 const f=findAnno(id);if(!f)return;
 await fetch('/api/annotations/'+encodeURIComponent(SLUG)+'/'+f.L.ch+'?id='+id,{method:'DELETE'});
 await reloadAnnos(f.L.ch);
 closeAll();FLOW?renderScroll():render();
}
$('tbtn').onclick=()=>{
 const el=$('alist');
 el.innerHTML='<div style="font-weight:600;margin-bottom:6px">目录</div>'+
  data.chapters.map((t,i)=>'<div class="ai toc'+(i===CH?' cur':'')+'" data-i="'+i+'">'+esc(t)+'</div>').join('');
 el.querySelectorAll('.toc').forEach(d=>{d.onclick=()=>{
  location.href='/read/'+encodeURIComponent(SLUG)+'/'+d.dataset.i+'?mode='+MODE;};});
 el.classList.add('on');$('mask').classList.add('on');
 const c=el.querySelector('.cur');if(c)c.scrollIntoView({block:'center'});
};
$('abtn').onclick=()=>{
 const el=$('alist');
 const all=[];
 for(const L of loaded)for(const a of L.annos)all.push(a);
 el.innerHTML=all.length?all.map(a=>
  '<div class="ai" onclick="closeAll();openAnno(\\''+a.id+'\\')">'+
  '<div class="q">'+esc(a.anchor.slice(0,40))+'</div>'+
  esc(a.note||'🖊 划线')+(a.replies&&a.replies.length?' <span style="color:var(--blue-line)">· __ANAME__回了</span>':'')+
  '</div>').join(''):'<div style="color:var(--sub);text-align:center;padding:20px">这一章还没有批注</div>';
 el.classList.add('on');$('mask').classList.add('on');
};
function closeAll(){
 $('sh').classList.remove('on');$('alist').classList.remove('on');
 $('mask').classList.remove('on');$('tool').style.display='none';
}
init();
</script></body></html>"""


DS_HTML = """<!doctype html><html lang="zh"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>DeepSeek工作台</title><style>__CSS__
h1{font-size:20px;padding:14px 0;text-align:center}
.stat{display:flex;gap:10px;margin-bottom:14px}
.stat div{flex:1;background:var(--card);border-radius:12px;padding:10px;text-align:center}
.stat b{display:block;font-size:20px;color:var(--accent)}
.stat span{font-size:12px;color:var(--sub)}
.item{background:var(--card);border-radius:12px;padding:10px 12px;margin-bottom:8px;font-size:14px}
.item .t{display:flex;justify-content:space-between;color:var(--sub);font-size:12px}
.tag{display:inline-block;padding:1px 8px;border-radius:8px;font-size:12px;margin-right:6px}
.tg1{background:var(--mark)}.tg2{background:var(--pink);color:var(--pink-ink)}
.tg3{background:var(--blue);color:var(--blue-ink)}.tgx{background:#f3d6d6;color:#a04040}
.sec{font-size:15px;font-weight:600;margin:18px 0 8px;color:var(--sub)}
.note-item{cursor:pointer}
#nview{background:var(--card);border-radius:12px;padding:14px;font-size:14px;
white-space:pre-wrap;display:none;margin-bottom:10px;border:1px solid var(--blue-line)}
a.back{display:block;padding:12px 0}
</style></head><body><div class="wrap">
<a class="back" href="/">〈 书架</a>
<h1>DeepSeek 工作台</h1>
<div class="stat" id="stat"></div>
<div class="sec">📖 剧情笔记（点章节查看）</div>
<div id="notes"></div>
<div id="nview"></div>
<div class="sec">📋 调用日志（最近在前）</div>
<div id="log"></div>
</div><script>
const tagCls={'拆章判断':'tg1','剧情笔记':'tg2','调用':'tg3'};
// P0 修复（8/26 三轮复核）：日志 detail/error、书名均不可信，进 innerHTML 前必须转义
const esc=s=>String(s).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;').replace(/'/g,'&#39;');
async function load(){
 const [log,books]=await Promise.all([
  fetch('/api/dslog').then(r=>r.json()),
  fetch('/api/books').then(r=>r.json())]);
 const ok=log.filter(e=>e.ok);
 const tin=ok.reduce((s,e)=>s+(e.tokens_in||0),0), tout=ok.reduce((s,e)=>s+(e.tokens_out||0),0);
 const cost=(tin/1e6*2+tout/1e6*8).toFixed(3);
 document.getElementById('stat').innerHTML=
  `<div><b>${log.length}</b><span>总调用</span></div>
   <div><b>${((tin+tout)/1000).toFixed(1)}k</b><span>总tokens</span></div>
   <div><b>¥${cost}</b><span>估算花费</span></div>`;
 let nh='';
 for(const b of books){
  const st=await fetch('/api/noteslist/'+encodeURIComponent(b.slug)).then(r=>r.json());
  nh+=`<div class="item"><b>${esc(b.title)}</b> <span style="color:var(--sub);font-size:12px">笔记 ${st.have}/${b.chapters.length} 章</span>
   <div style="margin-top:6px">`+
   b.chapters.map((t,i)=>st.list.includes(i)?
    `<span class="tag tg2 note-item" onclick="showNote('${b.slug}',${i})">${i}</span>`:'').join(' ')+
   `</div></div>`;
 }
 document.getElementById('notes').innerHTML=nh||'<div class="item">还没有笔记</div>';
 document.getElementById('log').innerHTML=log.slice().reverse().map(e=>
  `<div class="item"><span class="tag ${e.ok?(tagCls[e.task]||'tg3'):'tgx'}">${esc(e.task)}${e.ok?'':' ✗'}</span>${esc(e.detail||'')}
   <div class="t"><span>${e.ok?((e.tokens_in||0)+'+'+(e.tokens_out||0)+' tok · '+(e.secs||'?')+'s'):esc(e.error||'失败')}</span><span>${esc(e.ts)}</span></div></div>`
 ).join('')||'<div class="item">暂无记录</div>';
}
async function showNote(slug,i){
 const d=await fetch('/api/note/'+encodeURIComponent(slug)+'/'+i).then(r=>r.json());
 const v=document.getElementById('nview');
 v.textContent=d.note||'（无）';v.style.display='block';
 v.scrollIntoView({behavior:'smooth'});
}
load();
</script></body></html>"""


def _esc_html(s):
    return (str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            .replace('"', "&quot;").replace("'", "&#39;"))


def _esc_js_text(s):
    """用于「JS 字符串字面量里、最终进 innerHTML 当文本」的配置文案：
    先 HTML 转义（产出不含 < > ' " &），再兜底反斜杠（JS 字符串上下文）。"""
    return _esc_html(s).replace("\\", "\\\\")


def _mix_hex(color, target, ratio):
    """#RGB/#RRGGBB 与 target(r,g,b) 按 ratio 混色（ratio=目标色占比），返回 #rrggbb。"""
    raw = color[1:]
    if len(raw) == 3:
        raw = "".join(ch * 2 for ch in raw)
    rgb = [int(raw[i:i + 2], 16) for i in (0, 2, 4)]
    mixed = [round(c * (1 - ratio) + t * ratio) for c, t in zip(rgb, target)]
    return "#" + "".join(f"{c:02x}" for c in mixed)


def member_css():
    """旧版页面的人色样式：主人气泡 .bu / 徽章 .badge，各成员 .br.actor-<id> 与 .topic.actor-<id>。
    颜色与 id 都经 members 模块白名单校验（hex 色、[a-z0-9_-]），可直接拼进 CSS。"""
    white, black = (255, 255, 255), (0, 0, 0)
    owner = MEMBERS.owner["color"]
    rules = [
        f".bu{{background:{_mix_hex(owner, white, .82)};border-color:{owner};color:{_mix_hex(owner, black, .45)}}}",
        f".badge{{background:{owner}}}",
    ]
    for agent in MEMBERS.agents:
        color, aid = agent["color"], agent["id"]
        rules.append(f".br.actor-{aid}{{background:{_mix_hex(color, white, .88)};"
                     f"border-color:{color};color:{_mix_hex(color, black, .3)}}}")
        rules.append(f".topic.actor-{aid}{{border-left-color:{color}}}")
    return "\n".join(rules)


def member_names_js():
    """成员 id → 展示名，序列化成可直接放进 <script> 的 JS 对象字面量（转义 < > & 与行分隔符）。"""
    text = json.dumps(WRITER_NAMES, ensure_ascii=False)
    for ch, esc in (("<", "\\u003c"), (">", "\\u003e"), ("&", "\\u0026"),
                    ("\u2028", "\\u2028"), ("\u2029", "\\u2029")):
        text = text.replace(ch, esc)
    return text


def render(tpl, **kw):
    html = tpl.replace("__CSS__", BASE_CSS)
    # 结构样式追加在页面CSS之后（获得覆盖权），设置脚本注入body开头
    html = html.replace("</head>", EXTRA_CSS + "</head>", 1)
    html = html.replace("<body>", "<body>" + SETTINGS_SNIPPET, 1)
    # 全局个人化占位符（来自 config.json）——P0 修复（8/26 三轮复核）：按上下文转义
    # __SUB__/__HINT__ 在 HTML 文本位；__UNAME__/__ANAME__ 在 JS 字符串里、最终进 innerHTML
    html = (html.replace("__SITE__", _esc_html(SITE.name)).replace("__SUB__", _esc_html(SUBTITLE)).replace("__HINT__", _esc_html(LOGIN_HINT))
                .replace("__UNAME__", _esc_js_text(USER_NAME)).replace("__ANAME__", _esc_js_text(AI_NAME))
                .replace("__MEMBER_CSS__", member_css()).replace("__MEMBER_NAMES__", member_names_js()))
    for k, v in kw.items():
        html = html.replace(f"__{k}__", v)
    return html


# ---------------- HTTP ----------------

# 密码尝试限速：同IP 10分钟内错5次 → 封30分钟（4位数密码必须防暴力枚举）
_fails = {}
_fails_lock = threading.Lock()


class PayloadTooLarge(Exception):
    pass


class BadRequest(Exception):
    pass


def _client_blocked(ip):
    with _fails_lock:
        rec = _fails.get(ip)
        if not rec:
            return False
        tries, until = rec
        if until and time.time() < until:
            return True
        if until and time.time() >= until:
            del _fails[ip]
        return False


def _record_fail(ip):
    with _fails_lock:
        tries, until = _fails.get(ip, (0, 0))
        tries += 1
        if tries >= 5:
            _fails[ip] = (0, time.time() + 1800)
        else:
            _fails[ip] = (tries, 0)


class Handler(insert_gate.GateMixin, BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    # 10/1：闲置 keep-alive 连接 30s 后放掉线程，否则一刷书架就顶满 TasksMax（can't start new thread）
    timeout = 30

    def log_message(self, fmt, *args):
        pass

    # -- helpers --
    def _security_headers(self):
        # P1 修复（2026-08-25 审计）：统一安全响应头；HSTS 由反代层负责
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; img-src 'self' data:; "
                         "style-src 'unsafe-inline'; script-src 'unsafe-inline'")
        self.send_header("Cache-Control", "no-store")

    def send_html(self, html, code=200):
        body = html.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self._security_headers()
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def send_json(self, obj, code=200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self._security_headers()
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _client_ip(self):
        # 只有对端是本机（本机反代）时才信 X-Forwarded-For；host 绑到非回环地址时，
        # 外部直连者自带的 XFF 一律不信，否则能伪造 127.0.0.1 绕过口令限流
        peer = self.client_address[0]
        xff = self.headers.get("X-Forwarded-For")
        if xff and owner_auth.is_loopback_host(peer):
            return xff.split(",")[0].strip()
        return peer

    @staticmethod
    def _sign(payload):
        return hmac.new(PASSCODE.encode(), payload.encode(), hashlib.sha256).hexdigest()

    def _make_session(self):
        exp = str(int(time.time()) + 7 * 86400)
        return f"{exp}.{self._sign('rk:' + exp)}"

    def _valid_session(self):
        # P1 修复：严格解析 cookie + HMAC 签名会话（不再是明文口令子串匹配）
        cookies = self.headers.get("Cookie", "")
        m = re.search(r"(?:^|;\s*)rk=([^;\s]+)", cookies)
        if not m:
            return False
        try:
            exp, sig = m.group(1).split(".", 1)
        except ValueError:
            return False
        if not exp.isdigit() or int(exp) < time.time():
            return False
        return hmac.compare_digest(sig, self._sign("rk:" + exp))

    def _passcode_owner(self):
        """口令模式：有效签名会话即主人（含同 IP 失败限流）。"""
        if not PASSCODE:
            return False  # 没配口令（只在 public_access 下允许）= 没有人能以主人身份写
        ip = self._client_ip()
        if ip != "127.0.0.1" and _client_blocked(ip):
            return False
        if self._valid_session():
            return True
        # 带了 rk cookie 但没验过才算一次失败尝试（无 cookie 的新访客不算）
        if re.search(r"(?:^|;\s*)rk=", self.headers.get("Cookie", "")):
            if ip != "127.0.0.1":
                _record_fail(ip)
        return False

    def is_owner(self):
        """这个请求是不是主人：按 owner_auth.mode 选验证器。每个请求只验一次并缓存
        （断言验证器开着防重放，同一断言第二次验会被当成重放）。"""
        cached = getattr(self, "_owner_cache", None)
        if cached is not None and cached[0] is self.headers:
            return cached[1]
        if OWNER_AUTH.mode == "proxy_assertion":
            ok = OWNER_AUTH.assertion_ok(self.headers)
        else:
            ok = self._passcode_owner()
        self._owner_cache = (self.headers, ok)
        return ok

    def authed(self):
        """能不能读：public_access 下人人可读，否则只有主人。"""
        if PUBLIC_ACCESS:
            return True
        return self.is_owner()

    def manage_authed(self):
        """能不能写（任何修改数据的人类入口）：不论是否 public_access，都只有主人。"""
        return self.is_owner()

    def _writer_actor(self):
        """机器写作接口使用独立 bearer；不借用主人的网页口令。"""
        value = self.headers.get("Authorization", "")
        if not value.startswith("Bearer "):
            return None
        supplied = value[7:]
        for actor, token in WRITER_TOKENS.items():
            if hmac.compare_digest(supplied, token):
                return actor
        return None

    def _notifier_authed(self):
        value = self.headers.get("Authorization", "")
        return bool(NOTIFIER_TOKEN and value.startswith("Bearer ") and hmac.compare_digest(value[7:], NOTIFIER_TOKEN))

    def _csrf_ok(self):
        # P1 修复：写请求校验 Origin（配合 SameSite=Strict cookie）
        origin = self.headers.get("Origin")
        if not origin:
            return True  # 非浏览器客户端不带 Origin；浏览器跨站 POST 必带
        return urlparse(origin).netloc == self.headers.get("Host")

    def body(self, limit=1 * 1024 * 1024):
        # P1 修复：读取前按声明长度设上限，拒绝超限再读
        # P1 修复（8/26 三轮复核）：负数和非法值也算坏请求，不得进 rfile.read
        try:
            n = int(self.headers.get("Content-Length", 0) or 0)
        except ValueError:
            raise BadRequest()
        if n < 0:
            raise BadRequest()
        if n > limit:
            raise PayloadTooLarge()
        return self.rfile.read(n) if n else b""

    # -- routes --
    def do_GET(self):
        u = urlparse(self.path)
        path = unquote(u.path)
        qs = dict(p.split("=", 1) for p in u.query.split("&") if "=" in p)
        # 机器读口（/api/agent/*、/api/writer/*）分发在 writer_api，命中即返回
        if writer_api.dispatch_get(self, path, qs):
            return

        if not self.authed():
            if path.startswith("/api/"):
                return self.send_json({"error": "unauthorized"}, 401)
            return self.send_html(render(LOGIN_HTML))

        if path in ("/", "/index.html"):
            return self.send_html(render(HOME_HTML))
        if web_static.serve(self, path):  # /v2/ 新前端，与旧 / 同一道登录/公网闸
            return

        if path == "/ds":
            return self.send_html(render(DS_HTML))

        if path == "/write":
            return self.send_html(render(WRITE_HTML))

        if path == "/api/dslog":
            return self.send_json(load_json(DS_LOG, []))

        m = re.match(r"^/api/noteslist/([^/]+)$", path)
        if m:
            bdir = book_dir(m.group(1))
            if not bdir:
                return self.send_json({"error": "bad slug"}, 400)
            ndir = os.path.join(bdir, "notes")
            lst = sorted(int(f[:3]) for f in os.listdir(ndir)
                         if f.endswith(".md")) if os.path.isdir(ndir) else []
            return self.send_json({"have": len(lst), "list": lst})

        m = re.match(r"^/read/([^/]+)/(\d+)$", path)
        if m:
            slug, idx = m.group(1), int(m.group(2))
            mode = 2 if qs.get("mode") == "2" else 1
            if not book_dir(slug):
                return self.send_html("<h3>没找到这一章</h3>", 404)
            if not get_chapter(slug, idx):
                return self.send_html("<h3>没找到这一章</h3>", 404)
            return self.send_html(render(
                READER_HTML,
                SLUG=json.dumps(slug, ensure_ascii=False),
                CH=str(idx), MODE=str(mode)))

        if path == "/api/books":
            return self.send_json(list_books())
        if path == "/api/members":
            # 成员表只读口：只有公开字段（id/name/short/color），token 与内部开关一律不出；
            # viewer.can_manage 告诉前端当前访问者是不是主人（决定编辑/删除按钮），auth 只有模式与 CSRF 名
            return self.send_json({**MEMBERS.public_dict(),
                                   "site": SITE.public_dict(),
                                   "viewer": {"can_manage": self.manage_authed()},
                                   "auth": OWNER_AUTH.public_dict()})

        if path == "/api/topics":
            return self.send_json(public_topics())
        if path == "/api/progress":
            # 读取口过 normalize，老记录补出 furthest/resume（不回写文件）
            return self.send_json(progress_state.load_progress())

        if path == "/api/library":
            return self.send_json(library_statuses())
        m = re.match(r"^/api/chapter/([^/]+)/(\d+)$", path)
        if m:
            ch = get_chapter(m.group(1), int(m.group(2)))
            return self.send_json(ch) if ch else self.send_json({"error": "not found"}, 404)

        # 共读通知：每本书的默认通知对象（不含正文，公网匿名可读）
        m = re.match(r"^/api/annotations/([^/]+)/prefs$", path)
        if m:
            try:
                return self.send_json(annotation_targets.default_notify(m.group(1)))
            except LookupError:
                return self.send_json({"error": "book_not_found"}, 404)

        # 主人已读状态：给主人的未读按书分组，不含正文，公网匿名可读
        if path == "/api/reader/unread":
            try:
                return self.send_json(reader_state.unread(book=unquote(qs.get("book", "")) or None))
            except LookupError:
                return self.send_json({"error": "book_not_found"}, 404)

        m = re.match(r"^/api/annotations/([^/]+)$", path)  # 全书批注一次拉
        if m:
            got = annotations.book_annotations(m.group(1))
            return self.send_json(got) if got is not None else self.send_json({"error": "bad slug"}, 400)

        m = re.match(r"^/api/annotations/([^/]+)/(\d+)$", path)
        if m:
            ap = annotations.anno_path(m.group(1), int(m.group(2)))
            if not ap:
                return self.send_json({"error": "bad slug"}, 400)
            return self.send_json(load_json(ap, []))

        # 章节剧情笔记（DeepSeek预读生成，供AI伴读快速恢复上下文）
        m = re.match(r"^/api/note/([^/]+)/(\d+)$", path)
        if m:
            np = note_path(m.group(1), int(m.group(2)))
            if np and os.path.exists(np):
                with open(np, encoding="utf-8") as f:
                    return self.send_json({"note": f.read()})
            return self.send_json({"note": None}, 404)

        # 自定义阅读背景图
        if path == "/bg":
            bg = os.path.join(DATA_DIR, "custom_bg.img")
            if not os.path.exists(bg):
                return self.send_json({"error": "not found"}, 404)
            with open(bg, "rb") as f:
                data = f.read()
            ctype = "image/jpeg"
            if data[:8] == b"\x89PNG\r\n\x1a\n":
                ctype = "image/png"
            elif data[:4] == b"GIF8":
                ctype = "image/gif"
            elif data[:4] == b"RIFF" and data[8:12] == b"WEBP":
                ctype = "image/webp"
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            # P1 修复（8/26 复核）：统一安全头，私有内容不走共享缓存
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Cache-Control", "private, max-age=3600")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return

        # Rhys 专用：列出所有还没回应的批注
        if path == "/api/pending":
            out = []
            for b in list_books():
                adir = os.path.join(BOOKS_DIR, b["slug"], "annotations")
                if not os.path.isdir(adir):
                    continue
                for fn in sorted(os.listdir(adir)):
                    for a in load_json(os.path.join(adir, fn), []):
                        if not a.get("replies"):
                            out.append({"book": b["slug"], "chapter": int(fn[:3]), **a})
            return self.send_json(out)

        self.send_json({"error": "not found"}, 404)

    def do_POST(self):
        path = unquote(urlparse(self.path).path)

        # 登录换签名会话（P1 修复：不再由前端自写明文口令 cookie）
        if path == "/api/login":
            # 口令登录只在口令模式且配了口令时开放；断言模式由网关负责登录
            if not OWNER_AUTH.login_enabled or not PASSCODE:
                return self.send_json({"error": "login disabled"}, 404)
            ip = self._client_ip()
            if ip != "127.0.0.1" and _client_blocked(ip):
                return self.send_json({"error": "try later"}, 429)
            try:
                d = json.loads(self.body(4096) or b"{}")
            except (PayloadTooLarge, BadRequest, json.JSONDecodeError):
                return self.send_json({"error": "bad request"}, 400)
            if hmac.compare_digest(str(d.get("passcode", "")), PASSCODE):
                cookie = (f"rk={self._make_session()};path=/;max-age={7 * 86400}"
                          f";HttpOnly;SameSite=Strict" + (";Secure" if SECURE_COOKIES else ""))
                body = json.dumps({"ok": True}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Set-Cookie", cookie)
                self._security_headers()
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            if ip != "127.0.0.1":
                _record_fail(ip)
            return self.send_json({"error": "口令错误"}, 403)

        # 自主开书 / 选题 claim·draft·publish / 机器回复批注 / 插章：分发在 writer_api（原内联同款已删）
        if writer_api.dispatch_post(self, path):
            return

        media_match = re.match(r"^/api/writer/books/([^/]+)/chapters/(\d+)/media$", path)
        if media_match:
            # 作者给自己书的章节传横幅/语音；逻辑在 chapter_media，这里只做转发
            actor = self._writer_actor()
            if not actor:
                return self.send_json({"error": "unauthorized"}, 401)
            try:
                data = json.loads(self.body(64 * 1024 * 1024) or b"{}")
                return self.send_json(chapter_media.set_chapter_media(
                    media_match.group(1), int(media_match.group(2)), actor, data))
            except PayloadTooLarge:
                return self.send_json({"error": "payload too large"}, 413)
            except (BadRequest, json.JSONDecodeError, ValueError, TypeError):
                return self.send_json({"error": "bad request"}, 400)
            except LookupError:
                return self.send_json({"error": "not found"}, 404)
            except chapter_revision.KeyConflict:
                # 幂等键跨章/跨操作复用：409，不冒充成功
                return self.send_json({"error": "key conflict"}, 409)
            except PermissionError as exc:
                return self.send_json(forbidden_body(exc), 403)

        revise_match = re.match(r"^/api/writer/books/([^/]+)/chapters/(\d+)/revise$", path)
        if revise_match:
            # 作者改自己书的已上架章节；逻辑在 chapter_revision，这里只做转发
            actor = self._writer_actor()
            if not actor:
                return self.send_json({"error": "unauthorized"}, 401)
            try:
                data = json.loads(self.body() or b"{}")
                return self.send_json(chapter_revision.revise_chapter(
                    revise_match.group(1), int(revise_match.group(2)), actor, data))
            except PayloadTooLarge:
                return self.send_json({"error": "payload too large"}, 413)
            except (BadRequest, json.JSONDecodeError, ValueError, TypeError):
                return self.send_json({"error": "bad request"}, 400)
            except LookupError:
                return self.send_json({"error": "not found"}, 404)
            except chapter_revision.KeyConflict:
                return self.send_json({"error": "key conflict"}, 409)
            except PermissionError as exc:
                return self.send_json(forbidden_body(exc), 403)

        if not self.manage_authed():
            return self.send_json({"error": "unauthorized"}, 401)
        if not self._csrf_ok():
            return self.send_json({"error": "bad origin"}, 403)

        try:
            if path == "/api/topics":
                data = json.loads(self.body() or b"{}")
                try:
                    return self.send_json(create_topic(data), 201)
                except ValueError:
                    return self.send_json({"error": "选题信息不完整"}, 400)

            if path == "/api/library":
                data = json.loads(self.body() or b"{}")
                try:
                    return self.send_json(set_library_status(data.get("slug"), data.get("status")))
                except ValueError:
                    return self.send_json({"error": "状态不认识"}, 400)
                except LookupError:
                    return self.send_json({"error": "没找到这本书"}, 404)

            if path == "/api/upload":
                raw = self.body(64 * 1024 * 1024)  # txt 上限 64MB，读取前拦截
                name = unquote(self.headers.get("X-Filename", "book.txt"))
                if not raw:
                    return self.send_json({"ok": False, "error": "空文件"})
                try:
                    slug, meta = save_book(name, raw)
                except Exception as e:
                    # P1 修复：错误详情不外发，只记类型
                    print(f"upload failed: {type(e).__name__}", file=sys.stderr)
                    return self.send_json({"ok": False, "error": "入库失败"})
                book_notes.gen_async(slug)
                return self.send_json({"ok": True, "slug": slug,
                                       "title": meta["title"], "count": len(meta["chapters"])})

            if path == "/api/bg":
                raw = self.body(8 * 1024 * 1024)  # 读取前拦截 8MB
                if not raw:
                    return self.send_json({"ok": False, "error": "空文件"})
                # P1 修复（8/26 复核）：只接受真实图片（魔数校验）
                if not (raw[:8] == b"\x89PNG\r\n\x1a\n" or raw[:4] == b"GIF8"
                        or raw[:3] == b"\xff\xd8\xff"
                        or (raw[:4] == b"RIFF" and raw[8:12] == b"WEBP")):
                    return self.send_json({"ok": False, "error": "只支持 PNG/JPEG/GIF/WebP 图片"})
                with open(os.path.join(DATA_DIR, "custom_bg.img"), "wb") as f:
                    f.write(raw)
                return self.send_json({"ok": True})

            if path == "/api/progress":
                # 合并逻辑在 progress_state（furthest 只往前、resume 跟最后位置）
                d = json.loads(self.body() or b"{}")
                try:
                    return self.send_json(progress_state.record_progress(d))
                except ValueError:
                    return self.send_json({"error": "bad progress"}, 400)

            if path == "/api/reader/seen":
                # 标已读只标记传入条目；未知条目 400 不静默吞
                d = json.loads(self.body() or b"{}")
                try:
                    return self.send_json(reader_state.mark_seen(d.get("book"), d.get("items")))
                except (LookupError, ValueError):
                    return self.send_json({"error": "bad seen"}, 400)

            m = re.match(r"^/api/annotations/([^/]+)/(\d+)$", path)
            if m:
                # 存储层在 annotations.add_annotation：无 notify 键走旧规则，
                # 有 notify 键走共读通知新规则（校验失败 400，不落盘）
                try:
                    d = json.loads(self.body() or b"{}")
                    # 能走到这里的都过了 manage_authed（主人），新批注一律记当前主人 id
                    annotations.add_annotation(m.group(1), int(m.group(2)), d, owner=MEMBERS.owner_id)
                except LookupError:
                    return self.send_json({"error": "bad slug"}, 400)
                except ValueError:
                    return self.send_json({"error": "bad notify"}, 400)
                return self.send_json({"ok": True})
        except PayloadTooLarge:
            return self.send_json({"error": "payload too large"}, 413)
        except (BadRequest, json.JSONDecodeError, KeyError, TypeError):
            # P1 修复：非法 JSON/缺字段统一 400，不让内部异常进响应
            return self.send_json({"error": "bad request"}, 400)

        self.send_json({"error": "not found"}, 404)

    def do_DELETE(self):
        u = urlparse(self.path)
        path = unquote(u.path)
        qs = dict(p.split("=", 1) for p in u.query.split("&") if "=" in p)
        if not self.manage_authed():
            return self.send_json({"error": "unauthorized"}, 401)
        if not self._csrf_ok():
            return self.send_json({"error": "bad origin"}, 403)
        m = re.match(r"^/api/books/([^/]+)$", path)
        if m:
            try:
                return self.send_json(delete_book(m.group(1)))
            except LookupError:
                return self.send_json({"error": "没找到这本书"}, 404)
            except (ValueError, OSError):
                return self.send_json({"error": "删除失败"}, 400)
        m = re.match(r"^/api/annotations/([^/]+)/(\d+)$", path)
        if m:
            slug, idx = m.group(1), int(m.group(2))
            if PUBLIC_ACCESS:
                try:
                    return self.send_json(owner_annotations.delete_annotation(
                        slug, idx, qs.get("id", "")))
                except PermissionError:
                    return self.send_json({"error": "forbidden"}, 403)
                except (LookupError, ValueError):
                    return self.send_json({"error": "not found"}, 404)
            ap = annotations.anno_path(slug, idx)
            if not ap:
                return self.send_json({"error": "bad slug"}, 400)
            with lock_for(ap):
                annos = load_json(ap, [])
                annos = [a for a in annos if a["id"] != qs.get("id")]
                save_json(ap, annos)
            return self.send_json({"ok": True})
        self.send_json({"error": "not found"}, 404)

    def do_PUT(self):
        return owner_annotations.handle_put(self)


class NookServer(ThreadingHTTPServer):
    # socketserver 默认 listen 队列只有 5，十几个并发连接就被内核 reset（测试"丢批注"的真因）
    request_queue_size = 128


if __name__ == "__main__":
    # P0 修复（2026-08-25 审计）：默认只绑回环，公网暴露必须走 HTTPS 反代
    insert_gate.recover_all()  # 没封口的插章先回滚，再对外接流量
    server = NookServer((HOST, PORT), Handler)
    if REGISTRY != _REGISTRY_OLD:
        # 配置与迁移检查都过了、端口也拿到了，才提交登记册（原子写）
        member_registry.save(REGISTRY_PATH, REGISTRY)
    print(f"{SITE.name} running on {HOST}:{PORT}")
    server.serve_forever()
