# 专项：正文插图（清单 images 字段 + media 接口三态事务 + 插章随行）
# 跑法：在仓库根目录 python3 -m pytest -q tests/test_chapter_images.py
# 覆盖（复核补丁反例清单逐条）：
#   - 文件头读宽高：png IHDR / jpeg SOF（含前置 APP 段、渐进式）/ webp VP8 VP8L VP8X；坏头、gif 拒；
#   - images 上传/读回/幂等/替换留备份/clear_images；三态：只传语音不动横幅与插图、只传插图不动横幅语音、
#     混合两类保留第三类；内容与 clear 同传 400；
#   - 写完第一类、第二类失败（以及清单写崩、记账写崩）：清单与所有旧文件逐字节回滚，目录也回到原样；
#   - img/ 是软链、章目录软链、坏图头、超张数/单图大小/总量/异常宽高 → 拒；
#   - after_p：-1 正常，-2 / 布尔 / 字符串 / 超尾拒，按阅读页切段口径数段（空行、全角空格、BOM、\r\n）；同锚多图顺序稳定；
#   - 导入书 media editor 可传（函数层 + 路由层 200）、未列入 403；老请求指纹不变；
#   - 插章后 images 清单与 img/ 随章整体平移，字节与 inode 不变。
# 只用临时数据目录；夹具复用 test_chapter_insert 的沙盒与 InsertBase。
import base64
import http.client
import json
import os
import shutil
import struct
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.parse import quote

import test_chapter_insert as base  # 先建沙盒、把沙盒放上 sys.path，下面的 app 模块才 import 得到

# isort: split
import chapter_media
import chapter_revision
import image_probe
import insert_gate
import media_tx
import para_split
import web_static

app = base.app
TEXT = "第一段。\r\n\r\n　　第二段。\n   \n﻿\n第三段。\n　\n第四段。\n"  # 阅读页口径 4 段
MP3 = b"ID3\x04\x00\x00\x00\x00\x00\x00" + b"\x00" * 32
OLD_PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32  # 横幅只嗅探魔数


def b64(raw):
    return base64.b64encode(raw).decode("ascii")


def png(w, h, tail=b"png-body"):
    return b"\x89PNG\r\n\x1a\n" + struct.pack(">I", 13) + b"IHDR" + struct.pack(">II", w, h) + b"\x08\x06\0\0\0" + tail


def jpg(w, h, sof=0xC0, tail=b"jpg-body"):
    app0 = b"\xff\xe0" + struct.pack(">H", 16) + b"JFIF\0\x01\x01\0\0\x01\0\x01\0\0"
    frame = b"\xff" + bytes([sof]) + struct.pack(">HBHHB", 11, 8, h, w, 1) + b"\x01\x11\x00"
    return b"\xff\xd8" + app0 + b"\xff\xff" + frame + b"\xff\xda\x00\x02" + tail


def webp(kind, w, h):
    if kind == "VP8 ":
        data = b"\x10\x02\x00" + b"\x9d\x01\x2a" + struct.pack("<HH", w, h) + b"\0" * 8
    elif kind == "VP8L":
        data = b"\x2f" + ((w - 1) | (h - 1) << 14).to_bytes(4, "little") + b"\0" * 8
    else:
        data = b"\x10\0\0\0" + (w - 1).to_bytes(3, "little") + (h - 1).to_bytes(3, "little")
    chunk = kind.encode() + struct.pack("<I", len(data)) + data
    return b"RIFF" + struct.pack("<I", 4 + len(chunk)) + b"WEBP" + chunk


def tree(root):
    """root 下全部目录与文件字节（回滚要连目录一起回到原样）。"""
    out = {}
    for dirpath, _dirs, files in os.walk(root):
        rel = os.path.relpath(dirpath, root)
        out[rel + "/"] = None
        for name in files:
            out[os.path.normpath(os.path.join(rel, name))] = base._read(os.path.join(dirpath, name))
    return out


class ImageProbeTests(unittest.TestCase):
    def test_reads_dimensions_from_headers_only(self):
        self.assertEqual(image_probe.probe(png(640, 480)), ("png", 640, 480))
        self.assertEqual(image_probe.probe(jpg(1200, 900)), ("jpg", 1200, 900))
        self.assertEqual(image_probe.probe(jpg(33, 7777, sof=0xC2)), ("jpg", 33, 7777))  # 渐进式 SOF2
        self.assertEqual(image_probe.probe(webp("VP8 ", 300, 200)), ("webp", 300, 200))
        self.assertEqual(image_probe.probe(webp("VP8L", 16383, 1)), ("webp", 16383, 1))
        self.assertEqual(image_probe.probe(webp("VP8X", 4000, 3000)), ("webp", 4000, 3000))

    def test_bad_headers_rejected(self):
        bad = [
            b"GIF89a" + b"\0" * 40,                                  # gif 不收
            b"\x89PNG\r\n\x1a\n" + b"\0" * 32,                       # 没有 IHDR
            png(10, 10)[:20],                                        # 截断
            b"\xff\xd8\xff\xe0\x00\x10" + b"\0" * 14 + b"\xff\xda\x00\x02",  # SOS 前没有 SOF
            b"\xff\xd8\xff\xc0\x00",                                 # SOF 截断
            webp("VP8 ", 3, 3)[:26],                                 # VP8 截断
            b"RIFF\x10\0\0\0WEBPABCD" + b"\0" * 16,                  # 不认识的块
            b"MZ\x90\0" + b"\0" * 64,
        ]
        for raw in bad:
            with self.assertRaises(ValueError, msg=raw[:12]):
                image_probe.probe(raw)

    def test_paragraphs_follow_reader_split(self):
        self.assertEqual(para_split.split_paragraphs(TEXT.replace("\r\n", "\n")),
                         ["第一段。", "第二段。", "第三段。", "第四段。"])
        self.assertEqual(para_split.split_paragraphs(" 甲 \n\x85\n"), ["甲", "\x85"])  # JS 不认 U+0085


class ImagesBase(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp(prefix="rn-images-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        for obj, attr, value in (
            (app, "DATA_DIR", self.tmp), (app, "BOOKS_DIR", os.path.join(self.tmp, "books")),
            (app, "WRITING_EVENTS_FILE", os.path.join(self.tmp, "writing_events.json")),
            (web_static, "MEDIA_DIR", os.path.join(self.tmp, "media")),
        ):
            patcher = patch.object(obj, attr, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.slug = self.make_book("插图测试书", source="writing_nook", author="alder")

    def make_book(self, slug, source, author=None, editors=None):
        bdir = os.path.join(app.BOOKS_DIR, slug)
        base._put(os.path.join(bdir, "chapters", "000.txt"), TEXT.encode("utf-8"))
        base._put(os.path.join(bdir, "chapters", "001.txt"), "第二章只有一段。")
        meta = {"title": slug, "chapters": ["一", "二"], "created": "2026-10-02 10:00", "source": source}
        if author:
            meta.update(author=app.WRITER_NAMES[author], status="published")
        if editors:
            meta["media_editors"] = editors
        app.save_json(os.path.join(bdir, "meta.json"), meta)
        return slug

    def put(self, key, actor="alder", idx=0, slug=None, **fields):
        return chapter_media.set_chapter_media(slug or self.slug, idx, actor, dict(fields, media_key="img-" + key))

    def cdir(self, *parts, idx=0):
        return os.path.join(self.tmp, "media", self.slug, "chapters", str(idx), *parts)

    def manifest(self, idx=0):
        return app.load_json(os.path.join(self.tmp, "media", self.slug, "chapters", f"{idx}.json"), None)

    def seed_all_three(self):
        """先放齐三类：横幅、两段语音、两张插图。"""
        return self.put("seed-0001", banner=b64(OLD_PNG),
                        audio=[{"data": b64(MP3), "dur": 3}, {"data": b64(MP3 + b"2"), "dur": 4}],
                        images=[{"data": b64(png(10, 20)), "after_p": 0}, {"data": b64(jpg(30, 40)), "after_p": 3}])


class ImageUploadTests(ImagesBase):
    def test_upload_readback_and_same_anchor_order(self):
        images = [{"data": b64(png(640, 480)), "after_p": -1}, {"data": b64(jpg(800, 600)), "after_p": 2},
                  {"data": b64(webp("VP8X", 1024, 768)), "after_p": 2}, {"data": b64(png(5, 5)), "after_p": 3}]
        result = self.put("img-0001", images=images)
        expected = [{"after_p": -1, "src": "img/00.png", "w": 640, "h": 480},
                    {"after_p": 2, "src": "img/01.jpg", "w": 800, "h": 600},
                    {"after_p": 2, "src": "img/02.webp", "w": 1024, "h": 768},
                    {"after_p": 3, "src": "img/03.png", "w": 5, "h": 5}]
        self.assertEqual(result["images"], expected)
        self.assertEqual(self.manifest(), {"banner": None, "audio": [], "images": expected})
        self.assertIsNone(result["backup"])  # 空章第一次传：没有旧件要备份
        for item, sent in zip(expected, images):
            self.assertEqual(base._read(self.cdir(item["src"])), base64.b64decode(sent["data"]))
            # /v2/covers 同一 URL 读回数据目录里的新件
            url = f"/v2/covers/{self.slug}/chapters/0/{item['src']}"
            self.assertEqual(web_static.resolve(url), self.cdir(item["src"]))
        event = [e for e in app.load_json(app.WRITING_EVENTS_FILE, []) if e["kind"] == "chapter_media_updated"]
        self.assertEqual((len(event), event[0]["images"], event[0]["audio"]), (1, 4, 0))

    def test_replay_replace_and_clear_images_keep_backup(self):
        first = self.put("img-0002", images=[{"data": b64(png(10, 10)), "after_p": 0}])
        replayed = self.put("img-0002", images=[{"data": b64(png(10, 10)), "after_p": 0}])
        self.assertTrue(replayed["replayed"])
        self.assertEqual(replayed["images"], first["images"])
        self.assertFalse(any(n.startswith("backup-") for n in os.listdir(self.cdir())))
        with self.assertRaises(chapter_revision.KeyConflict):  # 同 key 换锚
            self.put("img-0002", images=[{"data": b64(png(10, 10)), "after_p": 1}])
        with self.assertRaises(chapter_revision.KeyConflict):  # 同 key 换章
            self.put("img-0002", idx=1, images=[{"data": b64(png(10, 10)), "after_p": 0}])
        replaced = self.put("img-0003", images=[{"data": b64(jpg(7, 8)), "after_p": 1}])
        self.assertEqual(replaced["images"], [{"after_p": 1, "src": "img/00.jpg", "w": 7, "h": 8}])
        self.assertEqual(base._read(self.cdir(replaced["backup"], "img", "00.png")), png(10, 10))
        self.assertFalse(os.path.exists(self.cdir("img", "00.png")))
        cleared = self.put("img-0004", clear_images=True)
        self.assertEqual(cleared["images"], [])
        self.assertEqual(self.manifest(), {"banner": None, "audio": []})  # 清空后不留空字段
        self.assertEqual(base._read(self.cdir(cleared["backup"], "img", "00.jpg")), jpg(7, 8))
        self.assertFalse(os.path.exists(self.cdir("img")))
        self.assertEqual(self.put("img-0005", images=[])["images"], [])  # 空列表 = 清该类
        with self.assertRaises(ValueError):  # 内容与 clear 同传
            self.put("img-0006", images=[{"data": b64(png(1, 1)), "after_p": 0}], clear_images=True)

    def test_three_states_never_touch_other_kinds(self):
        self.seed_all_three()
        seeded = self.manifest()
        img_before = tree(self.cdir("img"))
        inode = os.stat(self.cdir("img", "00.png")).st_ino
        # 只传语音：横幅与插图（清单字段、文件、inode）都不动
        result = self.put("tri-0001", audio=[{"data": b64(MP3 + b"new"), "dur": 9}])
        self.assertEqual(result["images"], seeded["images"])
        self.assertEqual(self.manifest(), {**seeded, "audio": [{"src": "00.mp3", "dur": 9.0}]})
        self.assertEqual(tree(self.cdir("img")), img_before)
        self.assertEqual(os.stat(self.cdir("img", "00.png")).st_ino, inode)
        self.assertEqual(base._read(self.cdir("banner.png")), OLD_PNG)
        self.assertEqual(sorted(os.listdir(self.cdir(result["backup"]))), ["0.json", "00.mp3", "01.mp3"])
        # 只传插图：横幅与语音不动
        audio_bytes = base._read(self.cdir("00.mp3"))
        result = self.put("tri-0002", images=[{"data": b64(webp("VP8L", 2, 3)), "after_p": -1}])
        self.assertEqual(self.manifest()["audio"], [{"src": "00.mp3", "dur": 9.0}])
        self.assertEqual((self.manifest()["banner"], base._read(self.cdir("00.mp3"))), ("banner.png", audio_bytes))
        self.assertEqual(sorted(os.listdir(self.cdir(result["backup"]))), ["0.json", "img"])
        # 混合两类（横幅 + 清语音）：第三类插图保留
        images_now = self.manifest()["images"]
        result = self.put("tri-0003", banner=b64(jpg(5, 2)), clear_audio=True)
        self.assertEqual(self.manifest(), {"banner": "banner.jpg", "audio": [], "images": images_now})
        self.assertTrue(os.path.isfile(self.cdir("img", "00.webp")))
        self.assertEqual(sorted(os.listdir(self.cdir(result["backup"]))), ["0.json", "00.mp3", "banner.png"])

    def test_failure_after_first_kind_rolls_back_byte_for_byte(self):
        self.seed_all_three()
        before = tree(self.tmp)
        real_write, real_save = media_tx._write_file, app.save_json

        def fail_on_image(path, raw):
            if f"{os.sep}img{os.sep}" in path:
                raise OSError("disk full (injected)")
            return real_write(path, raw)

        def fail_on(suffix):
            def save(path, data):
                if path.endswith(suffix):
                    raise OSError("disk full (injected)")
                return real_save(path, data)
            return patch.object(app, "save_json", save)

        payload = dict(banner=b64(jpg(4, 4)), images=[{"data": b64(png(9, 9)), "after_p": 1}])
        for n, injected in enumerate((patch.object(media_tx, "_write_file", fail_on_image),  # 横幅已写、插图写崩
                                      fail_on(os.path.join("chapters", "0.json")),          # 清单写崩
                                      fail_on("media_revisions.json"))):                    # 记账写崩
            with injected, self.assertRaises(OSError):
                self.put(f"roll-000{n}", **payload)
            self.assertEqual(tree(self.tmp), before, n)
        # 回滚后 media_key 不占位，可直接重试成功
        self.assertEqual(self.put("roll-0000", **payload)["banner"], "banner.jpg")

    def test_rollback_allocates_nothing_when_ledger_write_fails_on_full_disk(self):
        """复核：新清单已替换、记账写崩，且此后任何新文件都分配不了（磁盘满）——仍逐字节回到请求前。"""
        self.seed_all_three()
        before = tree(self.tmp)
        real_save, real_open, full = app.save_json, open, []

        def save(path, data):
            if path.endswith("media_revisions.json"):
                full.append(True)
                raise OSError("disk full (injected)")
            return real_save(path, data)

        def guarded_open(path, mode="r", *args, **kwargs):
            if full and any(flag in mode for flag in "wxa+"):
                raise OSError("disk full: no new file (injected)")
            return real_open(path, mode, *args, **kwargs)

        payload = dict(banner=b64(jpg(4, 4)), images=[{"data": b64(png(9, 9)), "after_p": 1}])
        with patch.object(app, "save_json", save), patch.object(media_tx, "open", guarded_open, create=True), \
                self.assertRaises(OSError) as caught:
            self.put("full-0001", **payload)
        self.assertNotIsInstance(caught.exception, media_tx.RollbackFailed)
        self.assertEqual(tree(self.tmp), before)

    def test_failed_restore_is_loud_and_keeps_the_backup(self):
        """恢复阶段 rename 失败：错误可见（RollbackFailed，挂着原始异常），备份现场原样留着。"""
        self.seed_all_three()
        real_save, real_replace = app.save_json, os.replace

        def save(path, data):
            if path.endswith("media_revisions.json"):
                raise OSError("ledger write failed (injected)")
            return real_save(path, data)

        def replace(src, dst):
            if f"{os.sep}backup-" in src:  # 从备份往回挪 = 恢复方向
                raise OSError("rename failed (injected)")
            return real_replace(src, dst)

        payload = dict(banner=b64(jpg(4, 4)), images=[{"data": b64(png(9, 9)), "after_p": 1}])
        with patch.object(app, "save_json", save), patch.object(media_tx.os, "replace", replace), \
                self.assertRaises(media_tx.RollbackFailed) as caught:
            self.put("loud-0001", **payload)
        self.assertIsInstance(caught.exception.__cause__, OSError)
        self.assertIn("restore", str(caught.exception))
        backups = [n for n in os.listdir(self.cdir()) if n.startswith("backup-")]
        kept = [n for n in backups if os.path.isfile(self.cdir(n, "0.json")) and os.path.isdir(self.cdir(n, "img"))]
        self.assertEqual(len(kept), 1)  # 旧清单原字节、旧 img/、旧横幅都还在这份备份里
        self.assertTrue(any(n.startswith("banner.") for n in os.listdir(self.cdir(kept[0]))))

    def test_symlinks_bad_images_and_limits_rejected(self):
        self.seed_all_three()
        outside = os.path.join(self.tmp, "外面")
        os.makedirs(outside)
        one = [{"data": b64(png(1, 1)), "after_p": 0}]
        os.replace(self.cdir("img"), os.path.join(outside, "img"))
        os.symlink(os.path.join(outside, "img"), self.cdir("img"))  # img/ 是软链（目录逃逸）
        before = tree(self.tmp)
        for fields in ({"images": one}, {"audio": [{"data": b64(MP3), "dur": 1}]}):
            with self.assertRaises(ValueError):
                self.put("link-0001", **fields)
        self.assertEqual(tree(self.tmp), before)
        os.remove(self.cdir("img"))
        os.replace(os.path.join(outside, "img"), self.cdir("img"))
        cases = [
            [{"data": b64(b"GIF89a" + b"\0" * 30), "after_p": 0}],             # 坏图头
            [{"data": b64(png(0, 10)), "after_p": 0}],                          # 宽 0
            [{"data": b64(png(8001, 10)), "after_p": 0}],                       # 宽超
            [{"data": b64(jpg(10, 9000)), "after_p": 0}],                       # 高超
            [{"data": b64(png(1, 1)), "after_p": 0}] * 41,                      # 超张数
            [{"data": b64(png(1, 1, tail=b"\0" * chapter_media.IMAGE_LIMIT)), "after_p": 0}],  # 单图超 5MB
            [{"data": "!!not base64!!", "after_p": 0}], [{"after_p": 0}], ["not-a-dict"], "not-a-list",
        ]
        for i, images in enumerate(cases):
            with self.assertRaises(ValueError, msg=i):
                self.put(f"bad-{i:04d}", images=images)
        with patch.object(chapter_media, "TOTAL_LIMIT", 100), self.assertRaises(ValueError):  # 合计超限
            self.put("bad-total", images=[{"data": b64(png(1, 1, tail=b"\0" * 60)), "after_p": 0}] * 2)
        before_dir = os.path.join(self.tmp, "media", self.slug, "chapters")
        os.replace(self.cdir(), self.cdir() + "-real")
        os.symlink(self.cdir() + "-real", self.cdir())  # 章目录是软链
        with self.assertRaises(ValueError):
            self.put("link-0002", images=one)
        self.assertEqual(sorted(os.listdir(before_dir)), ["0", "0-real", "0.json"])

    def test_after_p_bounds_follow_reader_paragraphs(self):
        ok = self.put("ap-0001", images=[{"data": b64(png(1, 1)), "after_p": -1},
                                         {"data": b64(png(2, 2)), "after_p": 3}])  # 4 段：-1..3
        self.assertEqual([i["after_p"] for i in ok["images"]], [-1, 3])
        for i, bad in enumerate((-2, 4, True, False, "1", 1.0, None)):
            with self.assertRaises(ValueError, msg=bad):
                self.put(f"ap-bad-{i}", images=[{"data": b64(png(1, 1)), "after_p": bad}])
        # 第二章只有一段：只收 -1、0
        self.assertEqual(self.put("ap-0002", idx=1, images=[{"data": b64(png(1, 1)), "after_p": 0}])["images"][0]["src"],
                         "img/00.png")
        with self.assertRaises(ValueError):
            self.put("ap-0003", idx=1, images=[{"data": b64(png(1, 1)), "after_p": 1}])
        self.assertEqual(self.manifest()["images"], ok["images"])  # 被拒的请求没落盘

    def test_media_editor_permission_and_legacy_fingerprint(self):
        imported = self.make_book("导入插图书", source="imported", editors=["birch"])
        one = [{"data": b64(png(3, 3)), "after_p": 0}]
        self.assertEqual(len(self.put("ed-0001", actor="birch", slug=imported, images=one)["images"]), 1)
        for actor in ("alder", "cedar"):
            with self.assertRaises(PermissionError):
                self.put(f"ed-{actor}", actor=actor, slug=imported, images=one)
        with self.assertRaises(PermissionError):  # 写书信箱的书：非作者照拒
            self.put("ed-0002", actor="birch", images=one)
        # 不涉及插图的请求，指纹与原式逐字一致（老 key 重发仍 replay）
        raw = OLD_PNG
        legacy = {"banner": chapter_media._sha(raw), "audio": [], "remove_banner": False, "clear_audio": False}
        expected = chapter_media._sha(json.dumps(legacy, sort_keys=True, separators=(",", ":")).encode())
        self.assertEqual(chapter_media._fingerprint(chapter_media._parse_payload({"banner": b64(raw)})), expected)


class ImageRouteTests(ImagesBase):
    """路由级：media editor 带 images 走真 bearer token 200，未列入 403，越界 400；/v2/covers 读回。"""

    def test_route_roundtrip(self):
        imported = self.make_book("路由插图书", source="imported", editors=["birch"])
        tokens = {"birch": "test-birch-writer-token", "alder": "test-alder-writer-token"}
        stack = [patch.object(app, "WRITER_TOKENS", tokens), patch.object(insert_gate, "GATE", insert_gate.RWGate())]
        for patcher in stack:
            patcher.start()
            self.addCleanup(patcher.stop)
        server = app.ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)

        def req(method, path, body=None, headers=None):
            conn = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=10)
            conn.request(method, quote(path), body=body, headers=headers or {})
            resp = conn.getresponse()
            out = resp.status, resp.read()
            conn.close()
            return out

        path = f"/api/writer/books/{imported}/chapters/0/media"

        def body(key, after_p=0):
            return json.dumps({"media_key": "img-" + key, "images": [{"data": b64(png(12, 34)), "after_p": after_p}]})

        auth = {"Content-Type": "application/json"}
        self.assertEqual(req("POST", path, body("rt-0001"), {**auth, "Authorization": "Bearer " + tokens["alder"]})[0],
                         403)
        self.assertEqual(req("POST", path, body("rt-0002", 9), {**auth, "Authorization": "Bearer " + tokens["birch"]})[0],
                         400)
        status, data = req("POST", path, body("rt-0003"), {**auth, "Authorization": "Bearer " + tokens["birch"]})
        self.assertEqual((status, json.loads(data)["images"]), (200, [{"after_p": 0, "src": "img/00.png", "w": 12,
                                                                        "h": 34}]))
        cookie = None
        conn = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=10)
        conn.request("POST", "/api/login", body=json.dumps({"passcode": app.PASSCODE}))
        resp = conn.getresponse()
        cookie = resp.getheader("Set-Cookie").split(";")[0]
        resp.read()
        conn.close()
        status, data = req("GET", f"/v2/covers/{imported}/chapters/0/img/00.png", headers={"Cookie": cookie})
        self.assertEqual((status, data), (200, png(12, 34)))


class InsertCarriesImagesTests(base.InsertBase):
    """插章：images 清单与 img/ 随章整体平移，清单字节、图片字节与 inode 都不变。"""

    def setUp(self):
        super().setUp()
        media = self.media()
        manifest = {"banner": None, "audio": [{"src": "00.mp3", "dur": 5.0}],
                    "images": [{"after_p": -1, "src": "img/00.png", "w": 9, "h": 9},
                               {"after_p": 0, "src": "img/01.jpg", "w": 4, "h": 3}]}
        base._json(f"{media}/chapters/2.json", manifest)
        base._put(f"{media}/chapters/2/img/00.png", png(9, 9))
        base._put(f"{media}/chapters/2/img/01.jpg", jpg(4, 3))
        self.original = self.snapshot()

    def test_images_move_with_their_chapter(self):
        k = 1  # 原第 2、3、4 章（idx 1..3）后移一位：带图的 idx2 → idx3
        inodes = {name: os.stat(self.media("chapters", "2", "img", name)).st_ino for name in ("00.png", "01.jpg")}
        self.insert(k)
        mk = f"media/{base.SLUG}/chapters"
        self.assertEqual(base._read(self.media("chapters", "3.json")), self.original[f"{mk}/2.json"])
        self.assertEqual(app.load_json(self.media("chapters", "3.json"), {})["images"][1]["after_p"], 0)
        for name, inode in inodes.items():
            moved = self.media("chapters", "3", "img", name)
            self.assertEqual(base._read(moved), self.original[f"{mk}/2/img/{name}"])
            self.assertEqual(os.stat(moved).st_ino, inode)
        self.assertFalse(os.path.exists(self.media("chapters", "2.json")))  # 原 idx1 本来没有素材
        self.assertFalse(os.path.exists(self.media("chapters", "2")))


if __name__ == "__main__":
    unittest.main()
