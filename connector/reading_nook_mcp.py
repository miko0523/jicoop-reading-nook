#!/usr/bin/env python3
"""Dependency-free stdio MCP proxy for one Reading Nook actor."""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen

TOOLS = [
    {
        "name": "nook_read",
        "description": "读书角的读：看已上架书架，读取一本书的指定章节，或取导入书的剧情笔记（notes，可给 chapter 只取到该章为止）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["shelf", "chapter", "notes"]},
                "target": {"type": "string", "description": "chapter / notes 时填写书的 slug"},
                "chapter": {"type": "integer", "minimum": 0},
            },
            "required": ["action"],
            "additionalProperties": False,
        },
    },
    {
        "name": "nook_comment",
        "description": "读书角的评：查看我尚未回应的划线批注，或以我的身份回复一条。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["pending", "reply"]},
                "book": {"type": "string"},
                "chapter": {"type": "integer", "minimum": 0},
                "annotation_id": {"type": "string"},
                "text": {"type": "string", "maxLength": 4000},
            },
            "required": ["action"],
            "additionalProperties": False,
        },
    },
    {
        "name": "nook_write",
        "description": "读书角的写：可自主开书，也可查看/认领选题、读写草稿和上架章节；还能修改自己书里已上架的章节，"
                       "或在自己书的已上架章节中间插一章（insert）。身份由连接固定，不传 actor。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string",
                           "enum": ["topics", "status", "start", "claim", "draft", "publish",
                                    "revise", "media", "insert"]},
                "target": {"type": "string", "description": "选题 ID；revise/media/insert 时填书的 slug"},
                "payload": {
                    "type": "object",
                    "description": "start 填 start_key 与创作方案；claim 填创作方案；draft 用 mode=get|save；"
                                   "publish 填章节与 publish_key；revise 填 chapter、text、revision_key，"
                                   "可另带 chapter_title；media 填 chapter、media_key，横幅 banner(base64)、"
                                   "语音 audio=[{data(base64),dur}]、正文插图 images=[{data(base64),after_p}]"
                                   "（after_p=图跟在第几段后，从 0 数，-1=章首），删除用 remove_banner/clear_audio/"
                                   "clear_images；三类各管各的，没传的那类原样保留；"
                                   "insert 填 position（从 0 数，新章插到原第 position 章之前，取 0..总章数-1；"
                                   "插到最后请用 publish）、chapter_title、text、insert_key（本书内的幂等键，别的书用同一个不冲突），"
                                   "插入后原位置及之后的章（连同批注、素材、进度）整体后移一章。",
                },
            },
            "required": ["action"],
            "additionalProperties": False,
        },
    },
]

TOPIC_RE = re.compile(r"^[a-f0-9]{12}$")
SLUG_RE = re.compile(r"^[\w一-鿿-]{1,80}$")
ANNO_RE = re.compile(r"^[a-f0-9]{8}$")


MEDIA_TIMEOUT = 180


def request_json(base_url: str, token: str, method: str, path: str,
                 payload: dict | None = None, timeout: float = 12):
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    request = Request(
        f"{base_url}{path}", data=data, method=method,
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "ReadingNookMCP/1.0",
        },
    )
    with urlopen(request, timeout=timeout) as response:
        raw = response.read()
    return json.loads(raw.decode("utf-8")) if raw else {}


def _topic(value: str) -> str:
    value = str(value or "")
    if not TOPIC_RE.fullmatch(value):
        raise ValueError("选题 ID 不合法")
    return value


def _slug(value: str) -> str:
    value = str(value or "")
    if not SLUG_RE.fullmatch(value):
        raise ValueError("书 slug 不合法")
    return value


def _chapter(value) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError("章节序号必须是非负整数")
    return value


def call_tool(base_url: str, token: str, name: str, arguments: dict):
    args = dict(arguments or {})
    action = str(args.get("action") or "").strip().lower()
    if name == "nook_read":
        if action == "shelf":
            return request_json(base_url, token, "GET", "/api/agent/books")
        if action == "chapter":
            slug = _slug(args.get("target"))
            chapter = _chapter(args.get("chapter", 0))
            return request_json(
                base_url, token, "GET",
                f"/api/agent/books/{quote(slug, safe='')}/chapters/{chapter}",
            )
        if action == "notes":
            slug = _slug(args.get("target"))
            path = f"/api/agent/books/{quote(slug, safe='')}/notes"
            if args.get("chapter") is not None:
                path += f"?upto={_chapter(args.get('chapter'))}"
            return request_json(base_url, token, "GET", path)
        raise ValueError("nook_read action 不支持")
    if name == "nook_comment":
        if action == "pending":
            return request_json(base_url, token, "GET", "/api/agent/annotations/pending")
        if action == "reply":
            slug = _slug(args.get("book"))
            chapter = _chapter(args.get("chapter", 0))
            annotation_id = str(args.get("annotation_id") or "")
            text = str(args.get("text") or "").strip()
            if not ANNO_RE.fullmatch(annotation_id) or not text:
                raise ValueError("回复目标或正文不完整")
            return request_json(
                base_url, token, "POST",
                f"/api/agent/annotations/{quote(slug, safe='')}/{chapter}/{annotation_id}/reply",
                {"text": text},
            )
        raise ValueError("nook_comment action 不支持")
    if name == "nook_write":
        payload = dict(args.get("payload") or {})
        if action == "topics":
            return request_json(base_url, token, "GET", "/api/writer/topics")
        if action == "status":
            return request_json(base_url, token, "GET", "/api/writer/status")
        if action == "start":
            return request_json(base_url, token, "POST", "/api/writer/books", payload)
        if action == "revise":
            slug = _slug(args.get("target"))
            chapter = _chapter(payload.pop("chapter", None))
            text = str(payload.get("text") or "").strip()
            revision_key = str(payload.get("revision_key") or "")
            if not text or not revision_key:
                raise ValueError("revise 需要 chapter、text、revision_key")
            return request_json(
                base_url, token, "POST",
                f"/api/writer/books/{quote(slug, safe='')}/chapters/{chapter}/revise",
                payload,
            )
        if action == "media":
            slug = _slug(args.get("target"))
            chapter = _chapter(payload.pop("chapter", None))
            media_key = str(payload.get("media_key") or "")
            has_content = (any(payload.get(k) is not None for k in ("banner", "audio", "images"))
                           or any(payload.get(k) is True for k in ("remove_banner", "clear_audio", "clear_images")))
            if not media_key or not has_content:
                raise ValueError("media 需要 chapter、media_key，以及 banner/audio/images/"
                                 "remove_banner/clear_audio/clear_images 之一")
            return request_json(
                base_url, token, "POST",
                f"/api/writer/books/{quote(slug, safe='')}/chapters/{chapter}/media",
                payload,
                # 横幅+语音的 base64 动辄几百 KB，12s 内传不完会把正文截断（服务端收半截 JSON 报 400）
                timeout=MEDIA_TIMEOUT,
            )
        if action == "insert":
            slug = _slug(args.get("target"))
            _chapter(payload.get("position"))  # position 留在请求体里，服务端按 0 基解释
            if not str(payload.get("chapter_title") or "").strip() or not str(payload.get("text") or "").strip() \
                    or not str(payload.get("insert_key") or ""):
                raise ValueError("insert 需要 position、chapter_title、text、insert_key")
            return request_json(
                base_url, token, "POST",
                f"/api/writer/books/{quote(slug, safe='')}/chapters/insert",
                payload,
            )
        topic_id = _topic(args.get("target"))
        if action == "claim":
            return request_json(base_url, token, "POST", f"/api/writer/topics/{topic_id}/claim", payload)
        if action == "draft":
            mode = str(payload.pop("mode", "get")).strip().lower()
            if mode == "get":
                return request_json(base_url, token, "GET", f"/api/writer/topics/{topic_id}/draft")
            if mode == "save":
                return request_json(base_url, token, "POST", f"/api/writer/topics/{topic_id}/draft", payload)
            raise ValueError("draft mode 只接受 get/save")
        if action == "publish":
            return request_json(base_url, token, "POST", f"/api/writer/topics/{topic_id}/publish", payload)
        raise ValueError("nook_write action 不支持")
    raise ValueError("未知读书角工具")


def error_text(exc: Exception) -> str:
    if isinstance(exc, HTTPError):
        raw = exc.read()
        try:
            body = json.loads(raw)
        except Exception:
            body = {}
        if isinstance(body, dict) and body.get("error"):
            return f"HTTP {exc.code}: {body['error']}"
        return f"HTTP {exc.code}"
    if isinstance(exc, URLError):
        return "网络不可用"
    return str(exc)


def load_token(path: Path) -> str:
    mode = path.stat().st_mode
    if mode & 0o077:
        raise SystemExit("writer token file must be owner-readable only")
    token = path.read_text(encoding="utf-8").strip()
    if not token:
        raise SystemExit("writer token file is empty")
    return token


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", required=True, help="读书角地址：https://... 或 http://127.0.0.1:<端口>")
    parser.add_argument("--token-file", type=Path, required=True)
    args = parser.parse_args()
    base_url = args.url.rstrip("/")
    if not (base_url.startswith("https://") or base_url.startswith("http://127.0.0.1:")):
        raise SystemExit("reading nook URL must use HTTPS or loopback")
    token = load_token(args.token_file)
    for line in sys.stdin:
        request: dict = {}
        try:
            request = json.loads(line)
            method = request.get("method")
            if method == "initialize":
                result: object = {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "reading-nook", "version": "0.2.0"},
                }
            elif method == "tools/list":
                result = {"tools": TOOLS}
            elif method == "tools/call":
                params = request.get("params") or {}
                payload = call_tool(base_url, token, params["name"], params.get("arguments") or {})
                result = {"content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False)}]}
            else:
                result = {"error": "method not found"}
        except (HTTPError, URLError, KeyError, ValueError, json.JSONDecodeError) as exc:
            result = {
                "content": [{"type": "text", "text": f"读书角工具未执行：{error_text(exc)}"}],
                "isError": True,
            }
        except Exception:
            result = {
                "content": [{"type": "text", "text": "读书角工具暂不可用。"}],
                "isError": True,
            }
        if "id" in request:
            print(json.dumps({"jsonrpc": "2.0", "id": request["id"], "result": result}, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
