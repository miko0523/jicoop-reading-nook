"""阅读进度拆两个值——furthest（只往前走）与 resume（最后停在哪）。

存储记录从 {ch, page, mode, ts} 扩为
{ch, page, mode, ts, furthest:{ch,page}, resume:{ch,page}, seen:[ch,...]}：
- furthest = max(旧 furthest, 新位置)，按 (章, 页) 比，只往前走；
- resume = 这次传的位置，往回翻也更新；
- seen = 这本书打开过的章号（0 基整数，去重升序，最多 5000 个）：每次写入并进本次 ch，
  目录里「读过」只认它（跳章不会把中间没打开的章也算读过）；
- 顶层 ch/page 保持 = resume（最后停在哪），旧前端按原字段读不受冲击。

老数据兼容：旧记录没有 furthest/resume 时，GET/合并都把它当 furthest 读，
resume 缺省=furthest；没有 seen 时按旧口径读成 0..furthest.ch 全部（不回写，
下次写入时并进 seen 才落盘）。
"""
import json
import time

import app

SEEN_LIMIT = 5000  # 一本书最多记多少个打开过的章号（防脏数据撑爆记录）


def _pos(value):
    """{"ch":int,"page":int} 或 None；bool/负值/非数一律 None。"""
    if not isinstance(value, dict):
        return None
    ch, page = value.get("ch"), value.get("page")
    for v in (ch, page):
        if isinstance(v, bool) or not isinstance(v, int) or v < 0:
            return None
    return {"ch": ch, "page": page}


def clean_seen(value):
    """seen 清洗：非 list → None（=没有）；list → 只留非负整数（过滤 bool/浮点/字符串），去重升序，最多 SEEN_LIMIT 个。"""
    if not isinstance(value, list):
        return None
    ints = {v for v in value if isinstance(v, int) and not isinstance(v, bool) and v >= 0}
    return sorted(ints)[:SEEN_LIMIT]


def _ahead(new, old):
    """(ch, page) 比大小：章优先、同章比页；与阅读页 isAhead 同口径。"""
    return new["ch"] > old["ch"] or (new["ch"] == old["ch"] and new["page"] > old["page"])


def normalize(record):
    """任意历史记录 → 含 furthest/resume/seen 的完整记录；脏记录 → None。"""
    if not isinstance(record, dict):
        return None
    base = _pos(record)
    if base is None:
        return None
    furthest = _pos(record.get("furthest")) or dict(base)
    resume = _pos(record.get("resume")) or dict(furthest)
    seen = clean_seen(record.get("seen"))
    if seen is None:  # 老记录：旧口径 = 0..furthest.ch 全部算读过，显示不变
        seen = list(range(min(furthest["ch"] + 1, SEEN_LIMIT)))
    return {
        "ch": resume["ch"],
        "page": resume["page"],
        "mode": record.get("mode"),
        "ts": record.get("ts"),
        "furthest": furthest,
        "resume": resume,
        "seen": seen,
    }


def load_progress():
    """GET /api/progress 的读取口：逐条 normalize，脏条目丢掉，不写回文件。"""
    raw = app.load_json(app.PROGRESS_FILE, {})
    if not isinstance(raw, dict):
        return {}
    out = {}
    for slug, record in raw.items():
        normalized = normalize(record)
        if isinstance(slug, str) and normalized is not None:
            out[slug] = normalized
    return out


def record_progress(data):
    """POST /api/progress：校验、合并 furthest/resume/seen、落盘。非法抛 ValueError。"""
    if not isinstance(data, dict):
        raise ValueError("bad progress")
    slug = data.get("slug")
    if not isinstance(slug, str) or not slug or len(slug) > 200:
        raise ValueError("bad slug")
    position = _pos(data)
    if position is None:
        raise ValueError("bad position")
    mode = data.get("mode")
    if isinstance(mode, bool) or not isinstance(mode, int):
        raise ValueError("bad mode")
    with app.lock_for(app.PROGRESS_FILE):
        raw = app.load_json(app.PROGRESS_FILE, {})
        if not isinstance(raw, dict):
            raw = {}
        old = normalize(raw.get(slug))
        furthest = dict(position)
        if old and not _ahead(position, old["furthest"]):
            furthest = old["furthest"]
        seen = clean_seen([*(old["seen"] if old else []), position["ch"]])
        raw[slug] = {
            "ch": position["ch"],
            "page": position["page"],
            "mode": mode,
            "ts": int(time.time()),
            "furthest": furthest,
            "resume": dict(position),
            "seen": seen,
        }
        app.save_json(app.PROGRESS_FILE, raw)
    return {"ok": True}


def dispatch_get(handler, path):
    """do_GET 的进度读取口分发；命中返回 True，不命中返回 False。"""
    if path != "/api/progress":
        return False
    # 读取口过 normalize，老记录补出 furthest/resume/seen（不回写文件）
    handler.send_json(load_progress())
    return True


def dispatch_post(handler, path):
    """do_POST 的进度写入口分发；命中返回 True，不命中返回 False。"""
    if path != "/api/progress":
        return False
    try:
        data = json.loads(handler.body() or b"{}")
    except app.PayloadTooLarge:
        handler.send_json({"error": "payload too large"}, 413)
        return True
    except (app.BadRequest, json.JSONDecodeError, TypeError):
        handler.send_json({"error": "bad request"}, 400)
        return True
    try:
        handler.send_json(record_progress(data))
    except ValueError:
        handler.send_json({"error": "bad progress"}, 400)
    return True
