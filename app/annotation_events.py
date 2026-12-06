"""共读通知 · 批注事件队列。

事件只含元数据：绝不写 anchor/note/回复正文（群通知不公开原文，主人 9/26 拍板）。
event_id 稳定派生，追加按 event_id 去重：同一事件重复请求返回既有事件，不追加第二行。
本票不截断事件文件；通知链负责消费，本模块不发任何 TG。
"""
import hashlib
import os
import time

import app

EVENTS_FILE = None  # 由 app.py 启动时按 DATA_DIR 赋值；测试可直接重绑
PAGE_SIZE = 100  # 读取口单页上限
TITLE_LIMIT = 200  # book_title/chapter_title 进事件前的长度上限（通知链按不可信文本转义）


def events_file():
    return EVENTS_FILE or os.path.join(app.DATA_DIR, "annotation_events.json")


def _derive_id(*parts):
    """稳定派生 12hex event_id：同一来源永远得到同一个 id，保证追加幂等。"""
    raw = "|".join(str(p) for p in parts)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:12]


def _titles(slug, idx):
    """书名/章名取自 meta（持久化不可信数据），进事件前截到 TITLE_LIMIT。"""
    bdir = app.book_dir(slug)
    meta = app.load_json(os.path.join(bdir, "meta.json"), {}) if bdir else {}
    if not isinstance(meta, dict):
        meta = {}
    chapters = meta.get("chapters") if isinstance(meta.get("chapters"), list) else []
    book_title = str(meta.get("title") or slug)[:TITLE_LIMIT]
    if 0 <= idx < len(chapters):
        chapter_title = str(chapters[idx])[:TITLE_LIMIT]
    else:
        chapter_title = f"第{idx + 1}章"
    return book_title, chapter_title


def _append(event):
    """按 event_id 去重追加；已存在则返回既有事件，不追加第二行。"""
    path = events_file()
    with app.lock_for(path):
        events = app.load_json(path, [])
        if not isinstance(events, list):
            events = []
        for existing in events:
            if isinstance(existing, dict) and existing.get("event_id") == event["event_id"]:
                return existing
        events.append(event)
        app.save_json(path, events)
    return event


def append_created(slug, idx, annotation_id, kind, notify):
    """annotation_created：只在 notify 非空时由调用方触发；notify 是展开后的 actor 列表，
    绝不出现 family。"""
    book_title, chapter_title = _titles(slug, idx)
    return _append({
        "event_id": _derive_id("annotation_created", slug, idx, annotation_id),
        "kind": "annotation_created",
        "book": slug,
        "book_title": book_title,
        "chapter": idx,
        "chapter_title": chapter_title,
        "annotation_id": annotation_id,
        "annotation_kind": kind,
        "notify": list(notify),
        "at": time.strftime("%Y-%m-%d %H:%M"),
    })


def append_replied(slug, idx, annotation_id, actor):
    """annotation_replied：只在回复真写入时由调用方触发（replayed 不调），一条回复一个事件。"""
    book_title, chapter_title = _titles(slug, idx)
    return _append({
        "event_id": _derive_id("annotation_replied", slug, idx, annotation_id, actor),
        "kind": "annotation_replied",
        "book": slug,
        "book_title": book_title,
        "chapter": idx,
        "chapter_title": chapter_title,
        "annotation_id": annotation_id,
        "actor": actor,
        "at": time.strftime("%Y-%m-%d %H:%M"),
    })


def read_events(after=None):
    """读取口：按写入顺序、单页最多 PAGE_SIZE 条。

    不传 after 从最早一条读起；after 存在 → 只回其后；after 不存在 →
    LookupError（路由层转 409 cursor_not_found，不静默从头或从尾）。
    next_after 是本页最后一条 id；空页原样返回传入的 after（首次空文件为 null）。
    """
    path = events_file()
    with app.lock_for(path):
        raw = app.load_json(path, [])
    events = [e for e in raw if isinstance(e, dict) and e.get("event_id")] \
        if isinstance(raw, list) else []
    start = 0
    if after is not None:
        ids = [e["event_id"] for e in events]
        if after not in ids:
            raise LookupError("cursor not found")
        start = ids.index(after) + 1
    page = events[start:start + PAGE_SIZE]
    return {
        "events": page,
        "next_after": page[-1]["event_id"] if page else after,
        "has_more": start + PAGE_SIZE < len(events),
    }
