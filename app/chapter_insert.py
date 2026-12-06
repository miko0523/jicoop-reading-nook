"""写书信箱的书，作者在已上架章节中间插一章（单书原子事务）。

插在 position=k（0 基，取 0..n-1；等于 n 请走 publish）：原 idx>=k 的章整体后移一位，
八类记着「第几章」的数据跟着走（规则见 chapter_insert_shift）；原有各章正文只挪位置不改内容，
别的书一个字节不动。books/<slug>/inserts.json 是单书作用域的幂等账（既有记录的 position 同步平移）。

做法：拿独占门 → 拿锁 → 整书与整份素材在 DATA_DIR/insert_tx/<slug>/<key>/ 暂存 → 目录换位 →
改全局 JSON → 校验 → 封口 → 记一笔插章代际（insert_gate 用它换算排队请求的章号）→ 放门。
事务账本、回滚、启动恢复在 chapter_insert_journal；读写门与章号换算在 insert_gate。
锁序：独占门 → topic → 书目录 → progress → annotation_events → writing_events → 该书批注文件升序
（与 publish 的 topic→书目录、revise 的 书目录→批注 / 书目录→writing_events 同向，不反转；
独占门最先拿，拿门时手里没有任何文件锁）。
"""
import contextlib
import hashlib
import os
import re
import time
from types import SimpleNamespace

import annotation_events
import chapter_insert_journal as journal
import chapter_insert_shift as shift
import chapter_media
import chapter_revision
import insert_gate

import app

KEY_RE = re.compile(r"[A-Za-z0-9._:-]{8,80}")


class InsertBusy(Exception):
    """独占门等超时，或这本书有插章事务没收口（恢复失败挂着）：路由层 503。"""


class InsertFailed(Exception):
    """事务中途失败：已回到插入前；回滚也失败时书进 stuck 名单（503）等重启恢复。路由层 500。"""


class VerifyError(Exception):
    """换位后校验对不上：触发回滚。"""


def _sha_bytes(raw):
    return hashlib.sha256(raw).hexdigest()


def _sha(path):
    with open(path, "rb") as f:
        return _sha_bytes(f.read())


def _load_meta(bdir):
    meta = app.load_json(os.path.join(bdir, "meta.json"), None)
    if not isinstance(meta, dict) or not isinstance(meta.get("chapters"), list) or not meta["chapters"]:
        raise LookupError("book not found")
    return meta


def _find_topic(slug, meta, actor):
    """这本书挂在哪个选题下；老书 meta 没记 topic_id 就按 claim.book_slug 找。找不到返回 None。"""
    def owns(topic):
        claim = topic.get("claims", {}).get(actor) if isinstance(topic, dict) else None
        return isinstance(claim, dict) and claim.get("book_slug") == slug

    first = app.get_topic(meta.get("topic_id")) if meta.get("topic_id") else None
    if owns(first):
        return first["id"]
    for topic in app.list_topics():
        if owns(topic):
            return topic["id"]
    return None


def _annotation_lock_paths(bdir, n):
    """该书批注文件锁（升序）：0..n 每章都锁（含还没有文件的章，防新批注落进旧目录），再加现存文件。"""
    adir = os.path.join(bdir, "annotations")
    found = set(range(n + 1))
    if os.path.isdir(adir):
        for name in os.listdir(adir):
            m = shift.ANNO_NAME.fullmatch(name)
            if m:
                found.add(int(m.group(1)))
    return [os.path.join(adir, f"{i:03d}.json") for i in sorted(found)]


def _replay(records, key, fingerprint, slug, n):
    """同书同 key 同内容 → 返回这章现在的位置；同 key 不同内容 → KeyConflict（409）。"""
    for record in records:
        if isinstance(record, dict) and record.get("key") == key:
            if any(record.get(field) != value for field, value in fingerprint.items()):
                raise chapter_revision.KeyConflict("insert key reused with different content")
            return {"ok": True, "replayed": True, "book": slug, "chapter": record.get("position"),
                    "title": record.get("title"), "chapters": n}
    return None


def insert_chapter(slug, actor, data):
    """作者在自己书的第 position 章（0 基）前插一章。返回 {ok, replayed, book, chapter, title, chapters}。

    position 是请求进门时看到的章号：排队等门期间若这本书又插过章，拿到门后经 insert_gate 换算。
    """
    entry = insert_gate.entry_seq()
    if actor not in app.WRITER_NAMES or not isinstance(data, dict):
        raise ValueError("bad request")
    key = app._clean_text(data.get("insert_key"), 80, required=True)
    if not KEY_RE.fullmatch(key):
        raise ValueError("bad insert key")
    position = data.get("position")
    if not shift.is_int(position) or position < 0:
        raise ValueError("bad position")
    title = app._clean_text(data.get("chapter_title"), 120, required=True)
    text = app._clean_text(data.get("text"), 200000, required=True)
    bdir = app.book_dir(slug)
    raw_dir = os.path.join(app.BOOKS_DIR, str(slug or ""))
    if not bdir or os.path.islink(raw_dir) or not os.path.isdir(bdir):
        raise LookupError("book not found")
    meta = _load_meta(bdir)
    chapter_revision.assert_book_author(meta, actor)  # 非作者 / 导入书：门和锁都不拿直接 403
    media_live = chapter_media._media_dir(slug)
    if not media_live or os.path.islink(os.path.join(chapter_media._media_root(), slug)):
        raise ValueError("unsafe media target")
    sha = _sha_bytes(text.encode("utf-8"))
    fingerprint = {"title": title, "sha256": sha, "requested_position": position}
    tid = _find_topic(slug, meta, actor)
    tpath = app.topic_path(tid) if tid else None
    with contextlib.ExitStack() as stack:
        if not insert_gate.GATE.acquire_exclusive(insert_gate.EXCLUSIVE_TIMEOUT):
            raise InsertBusy("site busy; retry the insert shortly")
        stack.callback(insert_gate.GATE.release_exclusive)
        if tpath:
            stack.enter_context(app.lock_for(tpath))
        stack.enter_context(app.lock_for(bdir))
        meta = _load_meta(bdir)  # 门内、锁内重读，以这份为准
        chapter_revision.assert_book_author(meta, actor)
        n = len(meta["chapters"])
        for path in (app.PROGRESS_FILE, annotation_events.events_file(), app.WRITING_EVENTS_FILE):
            stack.enter_context(app.lock_for(path))
        for path in _annotation_lock_paths(bdir, n):
            stack.enter_context(app.lock_for(path))
        if journal.is_stuck(slug):
            raise InsertBusy("book has an unfinished insert")
        replayed = _replay(shift.load_list(os.path.join(bdir, "inserts.json")), key, fingerprint, slug, n)
        if replayed:
            return replayed
        k = insert_gate.translate(slug, position, entry)
        if k >= n:
            raise ValueError("position out of range; append with publish")
        if os.path.lexists(journal.tx_dir(slug, key)):
            raise chapter_revision.KeyConflict("insert key already used for this book")
        plan = SimpleNamespace(
            slug=slug, actor=actor, key=key, k=k, requested=position, n=n, title=title, text=text,
            sha=sha, meta=meta, bdir=bdir, media_live=media_live, had_media=os.path.isdir(media_live),
            tid=tid, tpath=tpath, now=time.strftime("%Y-%m-%d %H:%M"),
        )
        return _run(plan)


def _global_paths(p):
    paths = {
        "progress.json": app.PROGRESS_FILE,
        "annotation_events.json": annotation_events.events_file(),
        "writing_events.json": app.WRITING_EVENTS_FILE,
    }
    if p.tpath:
        paths["topic.json"] = p.tpath
    return paths


def _run(p):
    """在独占门与全部锁内跑事务。普通异常 → 回滚到插入前再抛 InsertFailed。"""
    tdir = journal.tx_dir(p.slug, p.key)
    record = {"slug": p.slug, "key": p.key, "position": p.k, "phase": "staging",
              "book_live": p.bdir, "media_live": p.media_live, "had_media": p.had_media,
              "globals": {}, "created": p.now}
    try:
        os.makedirs(tdir)
    except OSError as exc:
        raise InsertFailed("cannot open insert transaction") from exc
    try:
        journal.begin(tdir, record, _global_paths(p))
        shift.stage_book(p, os.path.join(tdir, "book"))
        if p.had_media:
            shift.stage_media(p, os.path.join(tdir, "media"))
        journal.swap(tdir, record)
        journal.set_phase(tdir, record, "json")
        shift.write_globals(p)
        journal.set_phase(tdir, record, "verify")
        _verify(p, tdir)
        journal.set_phase(tdir, record, "done")
    except Exception as exc:
        try:
            journal.rollback(tdir, record)
        except Exception:
            journal.mark_stuck(p.slug)
            raise InsertFailed("insert failed and rollback failed; book held until restart") from exc
        raise InsertFailed("insert failed; rolled back") from exc
    except BaseException:
        journal.mark_stuck(p.slug)  # 进程正在死：这本书挂 503，现场留给重启恢复
        raise
    insert_gate.record_insert(p.slug, p.k)  # 仍持独占门：排队的请求放进来时按新编号换算
    return {"ok": True, "replayed": False, "book": p.slug, "chapter": p.k,
            "title": p.title, "chapters": p.n + 1}


# ---------------- 校验：拿留档的原目录逐个对 ----------------

def _verify(p, tdir):
    """章数 = 原 +1；原章正文/留档/批注逐个哈希平移后一致；素材逐个同 inode（硬链接）且数量一致。"""
    before = os.path.join(tdir, "before_book")
    meta = app.load_json(os.path.join(p.bdir, "meta.json"), None)
    if (not isinstance(meta, dict) or len(meta.get("chapters") or []) != p.n + 1
            or meta["chapters"][p.k] != p.title):
        raise VerifyError("meta")
    if _sha(os.path.join(p.bdir, "chapters", f"{p.k:03d}.txt")) != p.sha:
        raise VerifyError("new chapter")
    for sub, pattern, extra in (("chapters", shift.CHAPTER_NAME, 1), ("annotations", shift.ANNO_NAME, 0)):
        old_dir, new_dir = os.path.join(before, sub), os.path.join(p.bdir, sub)
        names = sorted(os.listdir(old_dir)) if os.path.isdir(old_dir) else []
        new_count = len(os.listdir(new_dir)) if os.path.isdir(new_dir) else 0
        if new_count != len(names) + extra:
            raise VerifyError(f"{sub} count")
        for name in names:
            old, new = os.path.join(old_dir, name), os.path.join(new_dir, shift.shift_name(name, p.k, pattern, 3))
            if os.path.isfile(old) and _sha(old) != _sha(new):
                raise VerifyError(sub)
    if p.had_media:
        _verify_media(p, os.path.join(tdir, "before_media"))


def _verify_media(p, old_root):
    count = 0
    for dirpath, _dirs, files in os.walk(old_root):
        for name in files:
            parts = os.path.relpath(os.path.join(dirpath, name), old_root).split(os.sep)
            if parts[0] == "chapters" and len(parts) > 1:
                parts[1] = shift.shift_name(parts[1], p.k, shift.MEDIA_NAME, 1)
            old, new = os.stat(os.path.join(dirpath, name)), os.stat(os.path.join(p.media_live, *parts))
            if (old.st_ino, old.st_dev) != (new.st_ino, new.st_dev):
                raise VerifyError("media")
            count += 1
    if count != sum(len(files) for _d, _s, files in os.walk(p.media_live)):
        raise VerifyError("media count")
