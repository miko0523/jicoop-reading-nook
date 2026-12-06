"""作者修改自己书里已上架的章节（正文必传，章名可选）。

只接受 meta.source == "writing_nook" 且作者（meta.author_id，旧书按显示名唯一反查，
见 members.resolve_author）等于调用方的书；导入书与其他人的书一律拒绝。
改前把旧正文留档为 chapters/NNN.v<版本>.txt（版本从 1 递增，旧版不删）；
幂等键 revision_key 复用 publish 的同款模式（同 key 重发返回首次结果，不改第二次）；
每次真改写记一条 chapter_revised 到 writing_events.json（不发通知）；
锚句不在新正文里的批注不删，标 anchor_gone=true（锚句回来则摘标），
读取口直接透出新字段与 anchor 原句，前端展示另有人做。

2026-10-01 复核返修（四条）：
1. 留档不可覆盖：备份目标已存在就跳过不写（保住最初旧版）；version 分配看
   盘上已有备份文件而不是只看 history，部分失败后的重试据此收敛——
   正文已是新内容的重试沿用上次版本、不再产生新备份。
2. 事件 id 从 revision_key 稳定派生（annotation_events 同款），按 id 去重；
   新鲜路径与 replay 路径都调用补记，保证事件最终记上且只记一次。
3. key 命中时校验 record 的 chapter==请求 idx，跨章复用 key 抛 KeyConflict
   （路由层 409），不冒充另一章改成功。
4. 写备份/写正文前对 chapters 目录与目标文件做 islink+realpath 校验，
   落点必须在本书 bdir 内；软链一律拒。
"""
import hashlib
import json
import os
import re
import time

import members

import app

KEY_RE = re.compile(r"[A-Za-z0-9._:-]{8,80}")


class KeyConflict(Exception):
    """幂等键被复用到另一章（或另一操作）：路由层映射 409，不能冒充成功。"""


def revisions_path(bdir):
    return os.path.join(bdir, "revisions.json")


def assert_book_author(meta, actor):
    """权限判定（revise 用；后来素材上架另走 media_access，在作者之上
    加放行导入书 media_editors，这里仍只认作者）：只有 writing_nook 的书且
    作者（meta.author_id；旧书没有 id 时按 meta.author 显示名唯一反查）是调用方才放行；
    导入书与别人的书一律 PermissionError；作者推断不出 → AuthorUnresolved（PermissionError 子类）。"""
    if meta.get("source") != "writing_nook":
        raise PermissionError("not a writing_nook book")
    author, _how = app.book_author(meta)
    if author is None:
        # 没有 author_id、显示名又推断不出唯一作者：一律拒绝修改（读不受影响），给出明确原因
        raise members.AuthorUnresolved(members.AuthorUnresolved.MESSAGE)
    if author != actor:
        raise PermissionError("not your book")


def assert_safe_write(base_dir, *paths):
    """软链越界闸门：每个落点 realpath 后必须仍在 base_dir 内，路径本身是软链一律拒。"""
    real_root = os.path.realpath(base_dir)
    for path in paths:
        if os.path.islink(path):
            raise ValueError("unsafe target")
        if os.path.commonpath([real_root, os.path.realpath(path)]) != real_root:
            raise ValueError("unsafe target")


def _anchor_present(anchor, text):
    """锚句判定与阅读页渲染同口径：正文按行 trim 后做子串匹配。"""
    anchor = str(anchor or "").strip()
    if not anchor:
        return True  # 空锚不算失效，不动它
    return any(anchor in line.strip() for line in text.splitlines())


def _mark_orphans(bdir, idx, text):
    """按新正文回扫本章批注：锚句不在 → 标 anchor_gone；回来了 → 摘标。

    只加/摘一个布尔字段，不删条目、不动 p/o 坐标。返回有变动的条目数。
    """
    ap = os.path.join(bdir, "annotations", f"{idx:03d}.json")
    if not os.path.isfile(ap):
        return 0
    with app.lock_for(ap):
        items = app.load_json(ap, [])
        if not isinstance(items, list):
            return 0
        changed = 0
        for item in items:
            if not isinstance(item, dict):
                continue
            gone = not _anchor_present(item.get("anchor"), text)
            if gone and not item.get("anchor_gone"):
                item["anchor_gone"] = True
                changed += 1
            elif not gone and item.get("anchor_gone"):
                del item["anchor_gone"]
                changed += 1
        if changed:
            app.save_json(ap, items)
    return changed


def derive_event_id(kind, slug, idx, key):
    """事件 id 从幂等键稳定派生：同一修订永远同一个 id，追加按 id 去重。"""
    raw = f"{kind}|{slug}|{idx}|{key}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:12]


def append_event(event):
    """按 id 去重追加（annotation_events 同款）；已存在则返回既有事件，不追加第二行。"""
    with app.lock_for(app.WRITING_EVENTS_FILE):
        events = app.load_json(app.WRITING_EVENTS_FILE, [])
        if not isinstance(events, list):
            events = []
        for existing in events:
            if isinstance(existing, dict) and existing.get("id") == event["id"]:
                return existing
        events.append(event)
        app.save_json(app.WRITING_EVENTS_FILE, events[-500:])
    return event


def _revision_event(slug, title, actor, idx, version, anchor_gone, revision_key):
    return {
        "id": derive_event_id("chapter_revised", slug, idx, revision_key),
        "kind": "chapter_revised",
        "book": slug,
        "title": title or "",
        "actor": actor,
        "chapter": idx + 1,
        "version": version,
        "anchor_gone": anchor_gone,
        "at": time.strftime("%Y-%m-%d %H:%M"),
    }


def revise_chapter(slug, idx, actor, data):
    """作者修改自己书的已上架章节。返回结果 dict；异常语义见路由层注释。"""
    if actor not in app.WRITER_NAMES:
        raise ValueError("bad actor")
    revision_key = app._clean_text(data.get("revision_key"), 80, required=True)
    if not KEY_RE.fullmatch(revision_key):
        raise ValueError("bad revision key")
    if isinstance(idx, bool) or not isinstance(idx, int) or idx < 0:
        raise ValueError("bad chapter")
    text = app._clean_text(data.get("text"), 200000, required=True)
    title_value = data.get("chapter_title")
    chapter_title = app._clean_text(title_value, 120, required=True) \
        if title_value is not None else None
    bdir = app.book_dir(slug)
    raw_dir = os.path.join(app.BOOKS_DIR, str(slug or ""))
    if not bdir or os.path.islink(raw_dir) or not os.path.isdir(bdir):
        raise LookupError("book not found")
    with app.lock_for(bdir):
        if os.path.islink(raw_dir):
            raise ValueError("unsafe target")
        meta_path = os.path.join(bdir, "meta.json")
        meta = app.load_json(meta_path, None)
        if not isinstance(meta, dict) or not meta.get("chapters"):
            raise LookupError("book not found")
        if not 0 <= idx < len(meta["chapters"]):
            raise LookupError("chapter not found")
        assert_book_author(meta, actor)
        rpath = revisions_path(bdir)
        history = app.load_json(rpath, [])
        if not isinstance(history, list):
            history = []
        for record in history:
            if isinstance(record, dict) and record.get("key") == revision_key:
                # 跨章复用同 key：拒，不冒充另一章改成功（路由层 409）
                if record.get("chapter") != idx:
                    raise KeyConflict("revision key used for another chapter")
                # replay 路径也补记事件（按 id 去重）：上次事件写漏了这里能补上
                append_event(_revision_event(slug, meta.get("title"), actor, idx,
                                             record.get("version"),
                                             record.get("anchor_gone", 0), revision_key))
                return {"ok": True, "replayed": True, "book": slug, "chapter": idx,
                        "title": record.get("title"), "version": record.get("version"),
                        "backup": record.get("backup"),
                        "anchor_gone": record.get("anchor_gone", 0)}
        chapters_dir = os.path.join(bdir, "chapters")
        chapter_path = os.path.join(chapters_dir, f"{idx:03d}.txt")
        # 软链越界闸：chapters 目录与目标文件都要落在本书 bdir 内
        assert_safe_write(bdir, chapters_dir, chapter_path)
        try:
            with open(chapter_path, encoding="utf-8") as f:
                old_text = f.read()
        except OSError:
            raise LookupError("chapter not found") from None
        backups = [f for f in os.listdir(chapters_dir)
                   if re.fullmatch(rf"{idx:03d}\.v\d+\.txt", f)]
        if old_text == text:
            # 正文已是目标内容：上次写到一半（正文已进盘）的重试，或空操作——
            # 沿用既有版本、不再产生新备份
            version = max(len(backups), 1)
            backup = backups[-1] if backups else None
        else:
            # version 分配看盘上已有备份（不看 history），失败重试据此收敛
            version = len(backups) + 1
            backup = f"{idx:03d}.v{version}.txt"
            backup_path = os.path.join(chapters_dir, backup)
            assert_safe_write(bdir, backup_path)
            if not os.path.exists(backup_path):
                # 留档不可覆盖：已存在就保住最初旧版
                with open(backup_path, "w", encoding="utf-8") as f:
                    f.write(old_text)
            with open(chapter_path, "w", encoding="utf-8") as f:
                f.write(text)
        if chapter_title is not None:
            meta["chapters"][idx] = chapter_title
        meta["updated"] = time.strftime("%Y-%m-%d %H:%M")
        app.save_json(meta_path, meta)
        anchor_gone = _mark_orphans(bdir, idx, text)
        history.append({
            "key": revision_key, "chapter": idx, "version": version,
            "title": meta["chapters"][idx], "backup": backup,
            "anchor_gone": anchor_gone, "actor": actor,
            "at": meta["updated"],
        })
        app.save_json(rpath, history)
    append_event(_revision_event(slug, meta.get("title"), actor, idx, version,
                                 anchor_gone, revision_key))
    return {"ok": True, "replayed": False, "book": slug, "chapter": idx,
            "title": meta["chapters"][idx], "version": version,
            "backup": backup, "anchor_gone": anchor_gone}


def dispatch_post(handler, path):
    """do_POST 的章节修订分发；命中返回 True，不命中返回 False 交回主分发。"""
    m = re.match(r"^/api/writer/books/([^/]+)/chapters/(\d+)/revise$", path)
    if not m:
        return False
    actor = handler._writer_actor()
    if not actor:
        handler.send_json({"error": "unauthorized"}, 401)
        return True
    try:
        data = json.loads(handler.body() or b"{}")
        handler.send_json(revise_chapter(m.group(1), int(m.group(2)), actor, data))
    except app.PayloadTooLarge:
        handler.send_json({"error": "payload too large"}, 413)
    except (app.BadRequest, json.JSONDecodeError, ValueError, TypeError):
        handler.send_json({"error": "bad request"}, 400)
    except LookupError:
        handler.send_json({"error": "not found"}, 404)
    except KeyConflict:
        handler.send_json({"error": "key conflict"}, 409)
    except PermissionError as exc:
        handler.send_json(app.forbidden_body(exc), 403)
    return True
