"""批注存取（2026-09-27 共读通知后端票从 app.py 拆出，给新路由腾位）。

books/<slug>/annotations/NNN.json 的读写、机器待看列表、机器回复入口。
字段兼容：历史条目没有 notify/kind；notify 语义见 annotation_targets。
"""
import os
import re
import time
import uuid

import annotation_events
import annotation_targets

import app


def anno_path(slug, idx):
    d = app.book_dir(slug)
    if not d or not os.path.isdir(d):
        return None
    return os.path.join(d, "annotations", f"{idx:03d}.json")


def book_annotations(slug):
    """全书批注 [{ch, annos}]，只列有批注文件的章（书架原来每章一个请求，一刷几百个）。"""
    d = app.book_dir(slug)
    if not d or not os.path.isdir(d):
        return None
    adir = os.path.join(d, "annotations")
    names = sorted(os.listdir(adir)) if os.path.isdir(adir) else []
    return [
        {"ch": int(n[:3]), "annos": app.load_json(os.path.join(adir, n), [])}
        for n in names
        if re.fullmatch(r"\d{3}\.json", n)
    ]


def add_annotation(slug, idx, data, owner=None):
    """新增一条批注（网页写入入口的存储层）。

    data 里没有 notify 键 → 旧规则落盘：条目不写 notify 字段、不更新 prefs、不产出事件；
    有 notify 键 → 校验展开后落盘，非空产出 annotation_created 事件，
    prefs 只在整条成功（含事件写入）后更新 last。非法 notify 抛 ValueError（路由层 400）。
    """
    ap = anno_path(slug, idx)
    if not ap:
        raise LookupError("bad slug")
    notify = None
    if "notify" in data:
        notify = annotation_targets.expand_notify(data.get("notify"))
    note = data.get("note", "")[:2000]
    item = {
        "id": uuid.uuid4().hex[:8],
        "anchor": data.get("anchor", "")[:300],
        "note": note,
        "who": "user",
        "ts": time.strftime("%Y-%m-%d %H:%M"),
        "replies": [],
        "kind": annotation_targets.annotation_kind(note),  # 服务端判，不接收前端值
    }
    if owner:
        # 写这条批注的人类身份（主人 id，见 members.owner.id）；只有网页写入口会传
        item["owner"] = owner
    if notify is not None:
        item["notify"] = notify
    # 本地补丁：落盘批注坐标（章内段落序 p + 段内第几处 o），
    # 前端按坐标只划选中那一处；缺坐标或类型不对时退回旧行为（整词连划）。
    # 注意 bool 是 int 子类，要严格排掉
    p, o = data.get("p"), data.get("o")
    if (isinstance(p, int) and isinstance(o, int)
            and not isinstance(p, bool) and not isinstance(o, bool)
            and 0 <= p < 100000 and 0 <= o < 10000):
        item["p"], item["o"] = p, o
    with app.lock_for(ap):
        annos = app.load_json(ap, [])
        annos.append(item)
        app.save_json(ap, annos)
    if notify is not None:
        if notify:
            annotation_events.append_created(slug, idx, item["id"], item["kind"], notify)
        annotation_targets.record_last_notify(slug, notify)
    return item


def pending_annotations(actor):
    """某台机器的待看批注（本人回复过后从列表消失）。

    notify 门：条目有 notify 字段时只有 actor in notify 才进列表（[] 谁都不进）；
    历史条目（无 notify 字段）对全部成员可见。返回里历史条目 notify=None，
    新条目返回实际列表（含 []）；kind 对历史条目按 note 推导。
    """
    if actor not in app.WRITER_NAMES:
        raise ValueError("bad actor")
    out = []
    for book in app.list_books():
        adir = os.path.join(app.BOOKS_DIR, book["slug"], "annotations")
        if not os.path.isdir(adir):
            continue
        for fn in sorted(os.listdir(adir)):
            if not re.fullmatch(r"\d{3}\.json", fn):
                continue
            chapter = int(fn[:3])
            for item in app.load_json(os.path.join(adir, fn), []):
                if not isinstance(item, dict):
                    continue
                notify = item.get("notify") if "notify" in item else None
                if notify is not None and actor not in notify:
                    continue
                replies = item.get("replies") if isinstance(item.get("replies"), list) else []
                if any(isinstance(reply, dict) and reply.get("actor") == actor for reply in replies):
                    continue
                out.append({
                    "book": book["slug"],
                    "book_title": book.get("title"),
                    "chapter": chapter,
                    "chapter_title": (
                        book.get("chapters", [])[chapter]
                        if chapter < len(book.get("chapters", [])) else f"第{chapter + 1}章"
                    ),
                    "annotation_id": item.get("id"),
                    "anchor": item.get("anchor", ""),
                    "note": item.get("note", ""),
                    "created_at": item.get("ts"),
                    "kind": item.get("kind")
                            or annotation_targets.annotation_kind(item.get("note")),
                    "notify": notify,
                })
    return out[:200]


def reply_annotation(actor, slug, idx, annotation_id, text):
    """机器入口回复批注。

    条目有 notify 字段时只有 actor in notify 能回（否则 PermissionError，路由层 403，
    文件不变）；历史条目每位成员各回一次。真写入时产出一条 annotation_replied 事件
    （replayed=True 不产出，保证一条回复一个事件）。
    """
    if actor not in app.WRITER_NAMES:
        raise ValueError("bad actor")
    if not re.fullmatch(r"[a-f0-9]{8}", str(annotation_id or "")):
        raise ValueError("bad annotation")
    reply_text = app._clean_text(text, 4000, required=True)
    path = anno_path(slug, idx)
    if not path:
        raise ValueError("bad slug")
    written = None
    with app.lock_for(path):
        items = app.load_json(path, [])
        for item in items:
            if not isinstance(item, dict) or item.get("id") != annotation_id:
                continue
            notify = item.get("notify") if "notify" in item else None
            if notify is not None and actor not in notify:
                raise PermissionError("not in notify")
            replies = item.get("replies") if isinstance(item.get("replies"), list) else []
            for reply in replies:
                if isinstance(reply, dict) and reply.get("actor") == actor:
                    return {"ok": True, "replayed": True, "reply": reply}
            reply = {
                "actor": actor,
                "text": reply_text,
                "ts": time.strftime("%Y-%m-%d %H:%M"),
            }
            replies.append(reply)
            item["replies"] = replies
            app.save_json(path, items)
            written = {"ok": True, "replayed": False, "reply": reply}
    if written is None:
        raise LookupError("annotation not found")
    annotation_events.append_replied(slug, idx, annotation_id, actor)
    return written
