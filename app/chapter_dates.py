"""每章上架日 / 讲于日：只认书 meta 里的证据，绝不推断日期。

两个可选字段，都是「每章一格」的数组，长度必须等于 chapters：

- chapter_publications：每格 null 或 {"published_at": "YYYY-MM-DDTHH:MM:SSZ", "publish_key": "..."}。
  AI 成员通过写作接口上架新章时，在同一次 meta 原子保存里追加一格（发布时间由服务端取当下，
  请求里不能带日期）；导入书、历史旧章保持 null，不补猜。
- chapter_told_dates：每格 null 或本地日历日 "YYYY-MM-DD"（例如「哪天第一次读给主人听」）。
  服务端只校验、只随插章平移，不自己写日期；有需要的部署可以用自己的工具写进 meta。

书架接口经 shelf_metadata() 把两者归一成 chapter_dates / chapter_told_dates（每章一格日期或 null）
下发前端。上架日按 TIMEZONE 换算成本地日历日：app.py 启动时按 config.json 的 timezone
（IANA 时区名，如 "Asia/Shanghai"）赋值；不配就用服务器本机时区。
"""

from __future__ import annotations

import re
import sys
from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo

FIELD = "chapter_publications"
TOLD_FIELD = "chapter_told_dates"

# 上架日换算用的时区：None = 服务器本机时区；app.py 按配置赋 ZoneInfo 对象
TIMEZONE = None


def parse_timezone(value):
    """config.json 的 timezone → ZoneInfo；空串/缺省 → None（本机时区）；不认识的名字抛 ValueError。"""
    if value in (None, ""):
        return None
    if not isinstance(value, str):
        raise ValueError("timezone 必须是 IANA 时区名字符串")
    try:
        return ZoneInfo(value)
    except (KeyError, ValueError):
        raise ValueError(f"timezone 不认识：{value}") from None


def timestamp(value):
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", value):
        raise ValueError("invalid publication timestamp")
    return datetime.fromisoformat(value[:-1] + "+00:00")


def slot(value):
    if not isinstance(value, dict) or set(value) != {"published_at", "publish_key"}:
        raise ValueError("invalid publication evidence")
    timestamp(value["published_at"])
    key = value["publish_key"]
    if not isinstance(key, str) or not re.fullmatch(r"[A-Za-z0-9._:-]{8,80}", key):
        raise ValueError("invalid publication key")
    return value


def records(meta, count):
    value = meta.get(FIELD)
    if value is None:
        return [None] * count
    if not isinstance(value, list) or len(value) != count:
        raise ValueError("publication slots do not match chapters")
    for item in value:
        if item is not None:
            slot(item)
    return value


def told_day(value):
    """校验一个本地日历日（不做时区换算）。"""
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        raise ValueError("invalid told date")
    try:
        date.fromisoformat(value)
    except ValueError:
        raise ValueError("invalid told date") from None
    return value


def told_records(meta, count):
    value = meta.get(TOLD_FIELD)
    if value is None:
        return [None] * count
    if not isinstance(value, list) or len(value) != count:
        raise ValueError("told date slots do not match chapters")
    for item in value:
        if item is not None:
            told_day(item)
    return value


def chapter_told_dates(meta):
    """每章一格：校验过的讲于日，或 null。"""
    return list(told_records(meta, len(meta.get("chapters", []))))


def prepare(meta, slug, publish_key, *, published_at=None):
    """在书锁内、写章节文件和原子保存 meta 之前调用；返回新章下标。

    同一 publish_key 的重放在调用前就已返回。写作接口开的书（source=writing_nook）每次上架追加
    一格上架证据；已有 chapter_told_dates 的书追加一格 null（讲于日不由服务端猜）。
    历史旧章保持 null，日期不接受请求方传入。slug 参数保留给调用方对齐，不参与判断。
    """
    index = len(meta.get("chapters", []))
    if meta.get("source") == "writing_nook":
        previous = records(meta, index)
        at = published_at or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        entry = slot({"published_at": at, "publish_key": publish_key})
        meta[FIELD] = [*previous, entry]
        if TOLD_FIELD in meta:
            meta[TOLD_FIELD] = [*told_records(meta, index), None]
    return index


def local_day(at):
    """UTC 时刻 → TIMEZONE 下的日历日 YYYY-MM-DD。"""
    return at.astimezone(TIMEZONE).date().isoformat()


def chapter_dates(meta):
    """每章一格：可信的本地上架日，或 null。"""
    slots = records(meta, len(meta.get("chapters", [])))
    return [None if item is None else local_day(timestamp(item["published_at"])) for item in slots]


def insert_meta(meta, position):
    """插章事务里让证据跟着原来那一章走：在插入位置补一格 null。"""
    result = dict(meta)
    if FIELD in meta:
        previous = records(meta, len(meta["chapters"]))
        result[FIELD] = [*previous[:position], None, *previous[position:]]
    if TOLD_FIELD in meta:
        previous_told = told_records(meta, len(meta["chapters"]))
        result[TOLD_FIELD] = [*previous_told[:position], None, *previous_told[position:]]
    return result


def shelf_metadata(meta, slug):
    """书架用的公开书目：带 slug，并把两种日期证据归一成每章一格；坏数据只降级成 null，不拖垮书架。"""
    result = dict(meta)
    result["slug"] = slug
    chapters = result.get("chapters")
    count = len(chapters) if isinstance(chapters, list) else 0
    try:
        result["chapter_dates"] = chapter_dates(result)
    except (IndexError, KeyError, TypeError, ValueError):
        result["chapter_dates"] = [None] * count
        print(f"chapter dates unavailable: {slug}", file=sys.stderr)
    try:
        result["chapter_told_dates"] = chapter_told_dates(result)
    except (IndexError, KeyError, TypeError, ValueError):
        result["chapter_told_dates"] = [None] * count
        print(f"chapter told dates unavailable: {slug}", file=sys.stderr)
    return result
