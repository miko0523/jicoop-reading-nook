"""共读通知 · 通知对象与默认对象。

职责：notify 校验与展开（family → 成员表里的全部 AI 成员）、kind 判定、
每本书的默认通知对象（prefs，存 DATA_DIR/annotation_prefs.json）。
本模块不读写批注正文；prefs 只记录主人上次提交用过的通知对象列表。
"""
import os
import time

import app

FAMILY = "family"  # 请求里可用，服务端展开成全部成员，绝不落盘

PREFS_FILE = None  # 由 app.py 启动时按 DATA_DIR 赋值；测试可直接重绑


def actor_order():
    """落盘固定顺序 = 成员表里 AI 成员的配置顺序（即 app.WRITER_NAMES 的键）。"""
    return tuple(app.WRITER_NAMES)


def prefs_file():
    return PREFS_FILE or os.path.join(app.DATA_DIR, "annotation_prefs.json")


def expand_notify(value):
    """请求体里的 notify → 落盘列表。

    只接受数组（null/字符串/布尔/对象一律 ValueError，路由层转 400）；
    元素限成员 id 或 family，family 可混用，展开后去重、
    按 actor_order() 固定顺序返回（family 本身不进返回值）。
    """
    if not isinstance(value, list):
        raise ValueError("notify must be a list")
    order = actor_order()
    targets = set()
    for element in value:
        if not isinstance(element, str):
            raise ValueError("bad notify target")
        if element == FAMILY:
            targets.update(order)
        elif element in order:
            targets.add(element)
        else:
            raise ValueError("bad notify target")
    return [actor for actor in order if actor in targets]


def annotation_kind(note):
    """kind 由服务端按 note 推导：strip 后为空为 highlight，否则 thought；不接收前端值。"""
    return "thought" if str(note or "").strip() else "highlight"


def _valid_actor_list(value):
    """只认成员 id 组成的数组；脏值返回 None，绝不递给前端。"""
    order = actor_order()
    if not isinstance(value, list) or len(value) > len(order):
        return None
    if any(not isinstance(v, str) or v not in order for v in value):
        return None
    return [actor for actor in order if actor in value]


def record_last_notify(slug, notify):
    """带 notify 的提交整条成功后调用：记下这本书上次用过的通知对象（可以是 []）。"""
    path = prefs_file()
    with app.lock_for(path):
        prefs = app.load_json(path, {})
        if not isinstance(prefs, dict):
            prefs = {}
        prefs[str(slug)] = {"default_notify": list(notify),
                            "ts": time.strftime("%Y-%m-%d %H:%M")}
        app.save_json(path, prefs)


def _last_notify(slug):
    """这本书上次提交用过的 notify；文件缺失/记录非法 → None（安全回退）。"""
    prefs = app.load_json(prefs_file(), {})
    if not isinstance(prefs, dict):
        return None
    record = prefs.get(str(slug))
    if not isinstance(record, dict):
        return None
    return _valid_actor_list(record.get("default_notify"))


def _author_actor(meta):
    """书的作者 actor：优先 meta.author_id（成员 id）；没有 id 的旧书才按 meta.author 显示名
    在当前成员名 + 登记册历史名里唯一反查（主人显示名也算候选，同名即歧义；见 app.book_author）。
    推断不出（未知、重复、缺失、author_id 畸形）一律 None，不从书名/slug/自由文本猜。"""
    return app.book_author(meta)[0]


def default_notify(slug):
    """GET prefs 的核心，按顺序：上次提交(last) → 我们写的书的作者(author) → 空(none)。
    书不存在抛 LookupError（路由层转 404 book_not_found）。"""
    bdir = app.book_dir(slug)
    meta = app.load_json(os.path.join(bdir, "meta.json"), None) if bdir else None
    if not isinstance(meta, dict) or not meta.get("chapters"):
        raise LookupError("book not found")
    last = _last_notify(slug)
    if last is not None:
        return {"default_notify": last, "source": "last"}
    if meta.get("source") == "writing_nook":
        actor = _author_actor(meta)
        if actor in actor_order():  # 作者已移出成员表：不默认通知谁
            return {"default_notify": [actor], "source": "author"}
    return {"default_notify": [], "source": "none"}
