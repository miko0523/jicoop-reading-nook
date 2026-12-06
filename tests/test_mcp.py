from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

CONNECTOR_DIR = Path(__file__).resolve().parents[1] / "connector"
sys.path.insert(0, str(CONNECTOR_DIR))

import reading_nook_mcp as nook  # noqa: E402


class ReadingNookMcpTests(unittest.TestCase):
    def test_tool_surface_is_exactly_read_comment_write_without_actor(self) -> None:
        self.assertEqual([tool["name"] for tool in nook.TOOLS], [
            "nook_read", "nook_comment", "nook_write",
        ])
        for tool in nook.TOOLS:
            props = tool["inputSchema"]["properties"]
            self.assertNotIn("actor", props)

    def test_compact_actions_route_to_typed_http_endpoints(self) -> None:
        calls = []

        def fake(base, token, method, path, payload=None):
            calls.append((method, path, payload))
            return {"ok": True}

        with patch.object(nook, "request_json", side_effect=fake):
            nook.call_tool("https://reader.example", "token", "nook_read", {"action": "shelf"})
            nook.call_tool("https://reader.example", "token", "nook_read", {
                "action": "chapter", "target": "测试书", "chapter": 2,
            })
            nook.call_tool("https://reader.example", "token", "nook_read", {"action": "notes", "target": "测试书"})
            nook.call_tool("https://reader.example", "token", "nook_read", {
                "action": "notes", "target": "测试书", "chapter": 5,
            })
            nook.call_tool("https://reader.example", "token", "nook_comment", {"action": "pending"})
            nook.call_tool("https://reader.example", "token", "nook_comment", {
                "action": "reply", "book": "测试书", "chapter": 0,
                "annotation_id": "abcdef12", "text": "我看见了。",
            })
            nook.call_tool("https://reader.example", "token", "nook_write", {"action": "topics"})
            nook.call_tool("https://reader.example", "token", "nook_write", {"action": "status"})
            nook.call_tool("https://reader.example", "token", "nook_write", {
                "action": "start", "payload": {
                    "start_key": "start-book-001", "title": "自己想写的书",
                    "genre": "随笔", "cadence": "free", "serial": False,
                    "private": False,
                },
            })
            nook.call_tool("https://reader.example", "token", "nook_write", {
                "action": "draft", "target": "abcdef123456", "payload": {"mode": "get"},
            })
        self.assertEqual(calls, [
            ("GET", "/api/agent/books", None),
            ("GET", "/api/agent/books/%E6%B5%8B%E8%AF%95%E4%B9%A6/chapters/2", None),
            ("GET", "/api/agent/books/%E6%B5%8B%E8%AF%95%E4%B9%A6/notes", None),
            ("GET", "/api/agent/books/%E6%B5%8B%E8%AF%95%E4%B9%A6/notes?upto=5", None),
            ("GET", "/api/agent/annotations/pending", None),
            ("POST", "/api/agent/annotations/%E6%B5%8B%E8%AF%95%E4%B9%A6/0/abcdef12/reply", {"text": "我看见了。"}),
            ("GET", "/api/writer/topics", None),
            ("GET", "/api/writer/status", None),
            ("POST", "/api/writer/books", {
                "start_key": "start-book-001", "title": "自己想写的书",
                "genre": "随笔", "cadence": "free", "serial": False,
                "private": False,
            }),
            ("GET", "/api/writer/topics/abcdef123456/draft", None),
        ])

    def test_write_revise_routes_to_chapter_revision_endpoint(self) -> None:
        calls = []

        def fake(base, token, method, path, payload=None):
            calls.append((method, path, payload))
            return {"ok": True}

        with patch.object(nook, "request_json", side_effect=fake):
            nook.call_tool("https://reader.example", "token", "nook_write", {
                "action": "revise", "target": "测试书",
                "payload": {
                    "chapter": 2, "text": "修订后的正文。",
                    "chapter_title": "第二章（修订）", "revision_key": "revise-0001",
                },
            })
        self.assertEqual(calls, [
            ("POST", "/api/writer/books/%E6%B5%8B%E8%AF%95%E4%B9%A6/chapters/2/revise", {
                "text": "修订后的正文。",
                "chapter_title": "第二章（修订）", "revision_key": "revise-0001",
            }),
        ])
        with self.assertRaises(ValueError):
            nook.call_tool("https://reader.example", "token", "nook_write", {
                "action": "revise", "target": "abcdef123456",
                "payload": {"text": "缺 key。"},
            })

    def test_write_media_routes_to_chapter_media_endpoint(self) -> None:
        calls = []

        timeouts = []

        def fake(base, token, method, path, payload=None, timeout=12):
            calls.append((method, path, payload))
            timeouts.append(timeout)
            return {"ok": True}

        with patch.object(nook, "request_json", side_effect=fake):
            nook.call_tool("https://reader.example", "token", "nook_write", {
                "action": "media", "target": "测试书",
                "payload": {
                    "chapter": 0, "media_key": "media-0001",
                    "banner": "aGVsbG8=", "audio": [{"data": "d29ybGQ=", "dur": 36.9}],
                },
            })
            nook.call_tool("https://reader.example", "token", "nook_write", {
                "action": "media", "target": "测试书",
                "payload": {"chapter": 0, "media_key": "media-0002", "clear_audio": True},
            })
        # media 走长超时，几百 KB 的横幅+语音不会在 12s 时被截断
        self.assertEqual(timeouts, [nook.MEDIA_TIMEOUT, nook.MEDIA_TIMEOUT])
        self.assertGreaterEqual(nook.MEDIA_TIMEOUT, 120)
        self.assertEqual(calls, [
            ("POST", "/api/writer/books/%E6%B5%8B%E8%AF%95%E4%B9%A6/chapters/0/media", {
                "media_key": "media-0001",
                "banner": "aGVsbG8=", "audio": [{"data": "d29ybGQ=", "dur": 36.9}],
            }),
            ("POST", "/api/writer/books/%E6%B5%8B%E8%AF%95%E4%B9%A6/chapters/0/media", {
                "media_key": "media-0002", "clear_audio": True,
            }),
        ])
        with self.assertRaises(ValueError):
            nook.call_tool("https://reader.example", "token", "nook_write", {
                "action": "media", "target": "abcdef123456",
                "payload": {"chapter": 0, "media_key": "media-0003"},
            })

    def test_write_media_accepts_images_and_clear_images(self) -> None:
        calls = []

        def fake(base, token, method, path, payload=None, timeout=12):
            calls.append((path, payload, timeout))
            return {"ok": True}

        images = [{"data": "aW1n", "after_p": -1}, {"data": "aW1nMg==", "after_p": 3}]
        with patch.object(nook, "request_json", side_effect=fake):
            for payload in ({"chapter": 2, "media_key": "media-img-1", "images": images},
                            {"chapter": 2, "media_key": "media-img-2", "clear_images": True}):
                nook.call_tool("https://reader.example", "token", "nook_write",
                               {"action": "media", "target": "测试书", "payload": payload})
        path = "/api/writer/books/%E6%B5%8B%E8%AF%95%E4%B9%A6/chapters/2/media"
        self.assertEqual(calls, [
            (path, {"media_key": "media-img-1", "images": images}, nook.MEDIA_TIMEOUT),
            (path, {"media_key": "media-img-2", "clear_images": True}, nook.MEDIA_TIMEOUT),
        ])
        # clear_images 只认 true；什么都没给仍拒
        for payload in ({"chapter": 0, "media_key": "media-img-3", "clear_images": "yes"},
                        {"chapter": 0, "media_key": "media-img-4", "images": None}):
            with self.assertRaises(ValueError):
                nook.call_tool("https://reader.example", "token", "nook_write",
                               {"action": "media", "target": "测试书", "payload": payload})
        description = nook.TOOLS[2]["inputSchema"]["properties"]["payload"]["description"]
        self.assertIn("images=[{data(base64),after_p}]", description)
        self.assertIn("clear_images", description)

    def test_write_insert_routes_to_chapter_insert_endpoint(self) -> None:
        calls = []

        def fake(base, token, method, path, payload=None, timeout=12):
            calls.append((method, path, payload))
            return {"ok": True}

        write = next(tool for tool in nook.TOOLS if tool["name"] == "nook_write")
        self.assertIn("insert", write["inputSchema"]["properties"]["action"]["enum"])
        self.assertIn("insert_key", write["inputSchema"]["properties"]["payload"]["description"])
        payload = {"position": 0, "chapter_title": "补回的旧篇", "text": "那天的灯。", "insert_key": "insert-0001"}
        with patch.object(nook, "request_json", side_effect=fake):
            nook.call_tool("https://reader.example", "token", "nook_write", {
                "action": "insert", "target": "测试书", "payload": dict(payload),
            })
        # position 留在请求体里（0 基），不进 URL
        self.assertEqual(calls, [
            ("POST", "/api/writer/books/%E6%B5%8B%E8%AF%95%E4%B9%A6/chapters/insert", payload),
        ])
        bad_payloads = [
            {"chapter_title": "缺位置", "text": "x", "insert_key": "insert-0002"},
            {"position": -1, "chapter_title": "负数", "text": "x", "insert_key": "insert-0003"},
            {"position": True, "chapter_title": "布尔", "text": "x", "insert_key": "insert-0004"},
            {"position": 1, "chapter_title": "缺 key", "text": "x"},
            {"position": 1, "chapter_title": "空正文", "text": "  ", "insert_key": "insert-0005"},
        ]
        with patch.object(nook, "request_json", side_effect=fake):
            for bad in bad_payloads:
                with self.assertRaises(ValueError):
                    nook.call_tool("https://reader.example", "token", "nook_write", {
                        "action": "insert", "target": "测试书", "payload": bad,
                    })
            with self.assertRaises(ValueError):  # target 必须是书 slug
                nook.call_tool("https://reader.example", "token", "nook_write", {
                    "action": "insert", "target": "../etc", "payload": dict(payload),
                })
        self.assertEqual(len(calls), 1)

    def test_stdio_server_lists_only_three_tools(self) -> None:
        with tempfile.TemporaryDirectory(prefix="nook-mcp-") as tmp:
            token = Path(tmp) / "token"
            token.write_text("test-token", encoding="utf-8")
            os.chmod(token, 0o600)
            request = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}) + "\n"
            result = subprocess.run(
                [sys.executable, str(CONNECTOR_DIR / "reading_nook_mcp.py"),
                 "--url", "http://127.0.0.1:8898", "--token-file", str(token)],
                input=request, capture_output=True, text=True, timeout=10,
            )
        self.assertEqual(result.returncode, 0, result.stderr)
        payload = json.loads(result.stdout)
        self.assertEqual([tool["name"] for tool in payload["result"]["tools"]], [
            "nook_read", "nook_comment", "nook_write",
        ])


if __name__ == "__main__":
    unittest.main()
