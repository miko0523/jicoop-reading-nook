"""主人已读状态。

"给主人的新内容"只有一种：主人写的批注收到了 AI 成员的回复（annotation_replied 事件）。
未读 = 主人的批注上的回复事件集合 − 已读集合，每次读时现算，不另存未读表。
已读记录写 DATA_DIR/reader_seen.json，只追加；重复标同一条幂等不重复落盘。
本模块不发通知、不改 9/27 通知合同与事件文件格式；返回体绝不含批注/回复正文。
"""
import os
import time

import annotation_events

import app

SEEN_FILE = None  # 由 app.py 启动时按 DATA_DIR 赋值；测试可直接重绑
BOOKMARK_ACTORS = 3  # 书签人上限：最近回复的最多 3 个 actor，按最近时间排序


def seen_file():
    return SEEN_FILE or os.path.join(app.DATA_DIR, "reader_seen.json")


def _book_exists(slug):
    """book_dir 只校验 slug 合法性不查存在；本票按"真在架上"判。"""
    d = app.book_dir(slug)
    return bool(d and os.path.isdir(d))


def _seen_set():
    raw = app.load_json(seen_file(), [])
    if not isinstance(raw, list):
        return set()
    return {
        (r.get("book"), r.get("annotation_id"), r.get("actor"))
        for r in raw if isinstance(r, dict)
    }


def _is_her_annotation(slug, idx, annotation_id, cache):
    """判定"主人写的"：批注条目由网页写入口落盘（who="user" 或历史缺省），
    机器入口只有回复权，产不出批注条目。批注已被删除时回复随之失效，
    不再算给主人的未读（事件文件不动）。cache 由调用方按次提供。"""
    key = (slug, idx)
    if key not in cache:
        ap = os.path.join(app.BOOKS_DIR, slug, "annotations", f"{idx:03d}.json")
        items = app.load_json(ap, []) if os.path.exists(ap) else []
        cache[key] = {
            i.get("id") for i in items
            if isinstance(i, dict) and i.get("who", "user") == "user"
        } if isinstance(items, list) else set()
    return annotation_id in cache[key]


def _unread_keys(book=None):
    """此刻仍是未读的 (book, annotation_id, actor) 键集：回复事件 − 已读，
    且批注此刻仍是主人的批注（未删除）。unread() 展示与 mark_seen 校验共用
    同一份判据，保证"能标的一定在 GET 里看得见，看不见的标不了"。"""
    seen = _seen_set()
    cache = {}
    keys = set()
    for ev in annotation_events.read_events()["events"]:
        if ev.get("kind") != "annotation_replied":
            continue
        slug, actor = ev.get("book"), ev.get("actor")
        key = (slug, ev.get("annotation_id"), actor)
        if key in seen or actor not in app.WRITER_NAMES:
            continue
        if book is not None and slug != book:
            continue
        if not _is_her_annotation(slug, ev.get("chapter"), ev.get("annotation_id"), cache):
            continue
        keys.add(key)
    return keys


def unread(book=None):
    """全站（或指定一本）给主人的未读，按书分组。

    每组给：未读条数、书签人（最近回复的最多 BOOKMARK_ACTORS 个 actor，最近的在前）、
    未读条目列表（annotation_id、chapter、chapter_title、actor、at，按回复先后）。
    绝不返回批注正文和回复正文。指定 book 且 slug 不存在 → LookupError。
    """
    if book is not None and not _book_exists(book):
        raise LookupError("book not found")
    live = _unread_keys(book)
    events = annotation_events.read_events()["events"]
    groups = {}
    for ev in events:
        slug, actor = ev.get("book"), ev.get("actor")
        key = (slug, ev.get("annotation_id"), actor)
        if key not in live:
            continue
        group = groups.setdefault(slug, {"book": slug, "count": 0,
                                         "bookmark_actors": [], "items": []})
        group["count"] += 1
        if actor in group["bookmark_actors"]:
            group["bookmark_actors"].remove(actor)
        group["bookmark_actors"].insert(0, actor)
        del group["bookmark_actors"][BOOKMARK_ACTORS:]
        group["items"].append({
            "annotation_id": ev.get("annotation_id"),
            "chapter": ev.get("chapter"),
            "chapter_title": ev.get("chapter_title"),
            "actor": actor,
            "at": ev.get("at"),
        })
    return {"books": sorted(groups.values(), key=lambda g: g["book"])}


def mark_seen(book, items):
    """标记已读，只标记传入的条目。

    幂等：已落盘的 (book, annotation_id, actor) 直接成功不重复追加。
    校验复用当前未读判据（_unread_keys）：此刻不在未读集合里的键——包括
    从未有过回复事件、或回复事件仍在但批注已删除——一律 LookupError
    （路由层 400，不静默吞掉），唯一例外是已落 seen 的幂等重试。
    """
    if not _book_exists(book):
        raise LookupError("book not found")
    if not isinstance(items, list) or len(items) > 500:
        raise ValueError("bad items")
    live = _unread_keys(book)
    path = seen_file()
    with app.lock_for(path):
        seen = _seen_set()
        records = app.load_json(path, [])
        if not isinstance(records, list):
            records = []
        appended = 0
        for item in items:
            if not isinstance(item, dict):
                raise ValueError("bad item")
            annotation_id, actor = item.get("annotation_id"), item.get("actor")
            key = (book, annotation_id, actor)
            if key in seen:
                continue  # 幂等：已读过，不重复落盘
            if key not in live:
                raise LookupError("not an unread")
            records.append({
                "book": book,
                "annotation_id": annotation_id,
                "actor": actor,
                "seen_at": time.strftime("%Y-%m-%d %H:%M"),
            })
            seen.add(key)
            appended += 1
        if appended:
            app.save_json(path, records)
    return {"ok": True, "marked": appended}
