"""主人批注的改/删：只认 owner 字段是主人（当前 id 或配置的历史 id）的批注。"""

from __future__ import annotations

import json
import re
from urllib.parse import unquote, urlparse

import annotation_targets
import annotations

import app


def update_note(slug: str, chapter: int, annotation_id: str, note: str) -> dict:
    """改一条批注的正文；只有 owner 是主人的批注能改。"""
    if not re.fullmatch(r"[a-f0-9]{8}", str(annotation_id or "")):
        raise ValueError("bad annotation")
    text = app._clean_text(note, 2000)
    path = annotations.anno_path(slug, chapter)
    if not path:
        raise LookupError("book not found")
    with app.lock_for(path):
        items = app.load_json(path, [])
        for item in items:
            if isinstance(item, dict) and item.get("id") == annotation_id:
                if not app.MEMBERS.is_owner_id(item.get("owner")):
                    raise PermissionError("not owner annotation")
                item["note"] = text
                item["kind"] = annotation_targets.annotation_kind(text)
                app.save_json(path, items)
                return {"ok": True}
    raise LookupError("annotation not found")


def delete_annotation(slug: str, chapter: int, annotation_id: str) -> dict:
    """删一条批注；只有 owner 是主人的批注能删。"""
    if not re.fullmatch(r"[a-f0-9]{8}", str(annotation_id or "")):
        raise ValueError("bad annotation")
    path = annotations.anno_path(slug, chapter)
    if not path:
        raise LookupError("book not found")
    with app.lock_for(path):
        items = app.load_json(path, [])
        for index, item in enumerate(items):
            if isinstance(item, dict) and item.get("id") == annotation_id:
                if not app.MEMBERS.is_owner_id(item.get("owner")):
                    raise PermissionError("not owner annotation")
                del items[index]
                app.save_json(path, items)
                return {"ok": True}
    raise LookupError("annotation not found")


def handle_put(handler) -> None:
    """HTTP adapter for owner note edits; kept outside the legacy app entrypoint."""
    if not handler.manage_authed():
        return handler.send_json({"error": "unauthorized"}, 401)
    if not handler._csrf_ok():
        return handler.send_json({"error": "bad origin"}, 403)
    path = unquote(urlparse(handler.path).path)
    match = re.fullmatch(r"/api/annotations/([^/]+)/([0-9]+)", path)
    if not match:
        return handler.send_json({"error": "not found"}, 404)
    query = urlparse(handler.path).query
    params = dict(part.split("=", 1) for part in query.split("&") if "=" in part)
    try:
        data = json.loads(handler.body() or b"{}")
        return handler.send_json(
            update_note(match.group(1), int(match.group(2)), params.get("id", ""), data.get("note", ""))
        )
    except app.PayloadTooLarge:
        return handler.send_json({"error": "payload too large"}, 413)
    except (app.BadRequest, json.JSONDecodeError, TypeError, ValueError):
        return handler.send_json({"error": "bad request"}, 400)
    except PermissionError:
        return handler.send_json({"error": "forbidden"}, 403)
    except LookupError:
        return handler.send_json({"error": "not found"}, 404)
