"""插章的平移规则：八类记着「第几章」的数据，插在 k 之后各自怎么 +1。

本模块只管「怎么改」，不拿锁、不管事务：chapter_insert 在全部锁内、按 journal 阶段调用。
  暂存（写进 DATA_DIR/insert_tx/<slug>/<key>/ 下的副本，正式目录不碰）：
    1. chapters/NNN.txt、NNN.vV.txt 改名；meta.chapters 插入、latest_chapter=k+1、updated
    2. annotations/NNN.json 改名
    3. media/<slug>/chapters/<N>.json 与 <N>/ 改名（素材硬链接，不复制字节）
    4. revisions.json 的 chapter 与 backup 文件名；media_revisions.json 只改 chapter
    另：inserts.json 既有记录 position 平移，追加本次记录
  全局 JSON（换位之后、仍持锁时直接改正式文件，失败由 journal 写回原字节）：
    5. topic 里该作者 claim 的 published_count 按最终章数校准（last_publish_key 不动）
    6. progress.json 该书 ch / resume.ch / furthest.ch，以及 seen（打开过的章号）里 >=k 的各 +1
       （新章不进 seen；老记录没有 seen 字段就不造）
    7. annotation_events.json 该书事件 chapter（0 基；event_id 不改）
    8. writing_events.json 该书 chapter_published/revised/media_updated/inserted 的 chapter（1 基；id 不改），
       并追加一条 chapter_inserted（不发通知）
"""
import os
import re
import shutil

import annotation_events
import chapter_dates
import chapter_revision
import progress_state

import app

CHAPTER_NAME = re.compile(r"(\d+)((?:\.v\d+)?\.txt)")  # chapters/NNN.txt 与 NNN.vV.txt
ANNO_NAME = re.compile(r"(\d+)(\.json)")               # annotations/NNN.json
MEDIA_NAME = re.compile(r"(\d+)(\.json)?")             # media/<slug>/chapters/<N>.json 与 <N>/
BOOK_KINDS = ("chapter_revised", "chapter_media_updated", "chapter_inserted")  # 带 book 字段的写书事件


def is_int(value):
    return isinstance(value, int) and not isinstance(value, bool)


def load_list(path):
    value = app.load_json(path, [])
    return value if isinstance(value, list) else []


def shift_name(name, k, pattern, width):
    """规范命名（无多余前导零）的章号文件/目录名：章号 >=k 的 +1；不认识的名字原样返回。"""
    m = pattern.fullmatch(name)
    if not m or m.group(1) != f"{int(m.group(1)):0{width}d}":
        return name
    num = int(m.group(1))
    return f"{num + 1 if num >= k else num:0{width}d}{m.group(2) or ''}"


# ---------------- 暂存：按新章号排好整书与整份素材 ----------------

def _replicate(src, dst, link):
    """原样复制一个文件或整棵目录：link=True 用硬链接（素材），否则复制（小文本）。软链一律拒。"""
    if os.path.lexists(dst):
        raise ValueError("name clash in staging")
    if os.path.islink(src):
        raise ValueError("unsafe entry")
    if os.path.isdir(src):
        os.makedirs(dst)
        for name in sorted(os.listdir(src)):
            _replicate(os.path.join(src, name), os.path.join(dst, name), link)
    elif os.path.isfile(src):
        (os.link if link else shutil.copy2)(src, dst)
    else:
        raise ValueError("unsafe entry")


def stage_tree(src, dst, renames, k, link):
    """src 整棵搬进 dst；renames 里点名的子目录，其直属条目按章号平移改名，其余原样。"""
    os.makedirs(dst)
    for name in sorted(os.listdir(src)):
        path = os.path.join(src, name)
        if name in renames and os.path.isdir(path) and not os.path.islink(path):
            pattern, width = renames[name]
            os.makedirs(os.path.join(dst, name))
            for entry in sorted(os.listdir(path)):
                _replicate(os.path.join(path, entry),
                           os.path.join(dst, name, shift_name(entry, k, pattern, width)), link)
        else:
            _replicate(path, os.path.join(dst, name), link)


def stage_media(p, dst):
    stage_tree(p.media_live, dst, {"chapters": (MEDIA_NAME, 1)}, p.k, link=True)


def _shift_history(path, k, rename_backup):
    """revisions.json / media_revisions.json：chapter>=k 的 +1；只有 revisions 的 backup 跟着改名。"""
    history = app.load_json(path, None)
    if not isinstance(history, list):
        return
    changed = False
    for item in history:
        if isinstance(item, dict) and is_int(item.get("chapter")) and item["chapter"] >= k:
            item["chapter"] += 1
            if rename_backup and isinstance(item.get("backup"), str):
                item["backup"] = shift_name(item["backup"], k, CHAPTER_NAME, 3)
            changed = True
    if changed:
        app.save_json(path, history)


def stage_book(p, dst):
    renames = {"chapters": (CHAPTER_NAME, 3), "annotations": (ANNO_NAME, 3)}
    stage_tree(p.bdir, dst, renames, p.k, link=False)
    os.makedirs(os.path.join(dst, "chapters"), exist_ok=True)
    with open(os.path.join(dst, "chapters", f"{p.k:03d}.txt"), "x", encoding="utf-8") as f:
        f.write(p.text)
    meta = chapter_dates.insert_meta(p.meta, p.k)
    meta["chapters"] = p.meta["chapters"][:p.k] + [p.title] + p.meta["chapters"][p.k:]
    meta["latest_chapter"] = p.k + 1
    meta["updated"] = p.now
    app.save_json(os.path.join(dst, "meta.json"), meta)
    _shift_history(os.path.join(dst, "revisions.json"), p.k, rename_backup=True)
    _shift_history(os.path.join(dst, "media_revisions.json"), p.k, rename_backup=False)
    records = load_list(os.path.join(dst, "inserts.json"))
    for item in records:
        if isinstance(item, dict) and is_int(item.get("position")) and item["position"] >= p.k:
            item["position"] += 1
    records.append({"key": p.key, "position": p.k, "requested_position": p.requested, "title": p.title,
                    "sha256": p.sha, "actor": p.actor, "at": p.now})
    app.save_json(os.path.join(dst, "inserts.json"), records)


# ---------------- 全局 JSON：topic / progress / annotation_events / writing_events ----------------

def _shift_ch(holder, k):
    if isinstance(holder, dict) and is_int(holder.get("ch")) and holder["ch"] >= k:
        holder["ch"] += 1
        return True
    return False


def _shift_seen(record, k):
    """进度记录的 seen（打开过的章号）：>=k 的 +1，新章 k 不进 seen。必须在平移 ch/furthest 之前调。

    老记录没有 seen：就地按插章前的旧口径（0..旧 furthest.ch，受上限约束）生成一份再平移——
    旧章的「读过」身份保住，新章明确不在里面。不在这里迁，之后读取口的兜底会把新章也算读过，
    并在下一次写进度时永久落盘（10/2 复核实撞）。
    """
    seen = record.get("seen")
    if not isinstance(seen, list):
        normalized = progress_state.normalize(record)
        if normalized is None:  # 脏记录：读取口本来就丢弃它，不造
            return False
        seen = normalized["seen"]
    record["seen"] = [v + 1 if is_int(v) and v >= k else v for v in seen]
    return True


def write_globals(p):
    if p.tpath:
        topic = app.load_json(p.tpath, None)
        if isinstance(topic, dict):
            topic = app._normalize_topic(topic)
            claim = topic["claims"].get(p.actor)
            if claim and claim.get("book_slug") == p.slug and claim.get("published_count") != p.n + 1:
                claim["published_count"] = p.n + 1  # 以最终章数校准，不机械 +1
                app.save_json(p.tpath, topic)
    progress = app.load_json(app.PROGRESS_FILE, None)
    record = progress.get(p.slug) if isinstance(progress, dict) else None
    if isinstance(record, dict):
        moved = [_shift_seen(record, p.k)]  # 先迁 seen：老记录要用平移前的 furthest 生成
        moved += [_shift_ch(holder, p.k) for holder in (record, record.get("resume"), record.get("furthest"))]
        if any(moved):
            app.save_json(app.PROGRESS_FILE, progress)
    events_path = annotation_events.events_file()
    events = app.load_json(events_path, None)
    if isinstance(events, list):
        changed = False
        for event in events:
            if (isinstance(event, dict) and event.get("book") == p.slug
                    and is_int(event.get("chapter")) and event["chapter"] >= p.k):
                event["chapter"] += 1
                changed = True
        if changed:
            app.save_json(events_path, events)
    _write_writing_events(p)


def _write_writing_events(p):
    events = load_list(app.WRITING_EVENTS_FILE)
    for event in events:
        if not isinstance(event, dict) or not is_int(event.get("chapter")) or event["chapter"] < p.k + 1:
            continue
        kind = event.get("kind")
        mine = (kind in BOOK_KINDS and event.get("book") == p.slug) or (
            kind == "chapter_published" and p.tid is not None
            and event.get("topic_id") == p.tid and event.get("actor") == p.actor)
        if mine:
            event["chapter"] += 1
    events.append({
        "id": chapter_revision.derive_event_id("chapter_inserted", p.slug, p.k, p.key),
        "kind": "chapter_inserted",
        "book": p.slug,
        "title": p.meta.get("title") or "",
        "actor": p.actor,
        "chapter": p.k + 1,
        "chapter_title": p.title,
        "at": p.now,
    })
    app.save_json(app.WRITING_EVENTS_FILE, events[-500:])
