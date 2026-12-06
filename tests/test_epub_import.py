# 通用导书工具 tools/epub_import.py（只在本机产文件，测试现场用 zipfile 造最小 epub）
# 跑法：在仓库根目录 python3 -m pytest -q tests/test_epub_import.py
# 覆盖（方案补丁反例清单最后两条 + 任务书第 3 项）：
#   - after_p 在生成最终正文段落的同一遍遍历里算：章首图（-1）、连续多图、图夹在段内、空段不计数、并章平移；
#   - 段落与阅读页切段口径一致（para_split），after_p 指向的就是那一句；gif/外链跳过，同一张图只抽一次；
#   - 标题取 h1-h3 / nav / ncx，章首标题行去掉一行；--skip（序号、文件名）、--merge-untitled；
#   - --to-txt：txt → app.split_chapters 拆出的章数、每章段落序列与 book.json 完全相同，save_book 入库后
#     插图按 after_p 走 media 接口上得去；拆不对的书拒绝出 txt；工具里抄的拆章正则与 app 逐字一致。
import base64
import importlib.util
import io
import json
import os
import shutil
import struct
import tempfile
import unittest
import zipfile
from contextlib import redirect_stdout
from unittest.mock import patch

import test_chapter_insert as base  # 先建沙盒、把沙盒放上 sys.path，下面的 app 模块才 import 得到

# isort: split
import chapter_media
import para_split
import web_static

app = base.app
TOOL = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tools", "epub_import.py")
_spec = importlib.util.spec_from_file_location("epub_import", TOOL)
tool = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(tool)


def png(w, h, tag=b""):
    return b"\x89PNG\r\n\x1a\n" + struct.pack(">I", 13) + b"IHDR" + struct.pack(">II", w, h) + b"\x08\x06\0\0\0" + tag


JPG = b"\xff\xd8\xff\xc0" + struct.pack(">HBHHB", 11, 8, 30, 40, 1) + b"\x01\x11\x00\xff\xd9"
WEBP = b"RIFF" + struct.pack("<I", 4 + 18) + b"WEBP" + b"VP8X" + struct.pack("<I", 10) + b"\0" * 4 \
    + (49).to_bytes(3, "little") + (59).to_bytes(3, "little")
GIF = b"GIF89a" + b"\0" * 20


def long(tag, n=15):
    return "".join(f"{tag}的第{k}句话，写得长一些好让每章正文超过五百字的门槛。" for k in range(n))


def xhtml(body):
    return ('<?xml version="1.0" encoding="utf-8"?>\n<!DOCTYPE html>\n<html xmlns="http://www.w3.org/1999/xhtml" '
            'xmlns:epub="http://www.idpf.org/2007/ops" xmlns:xlink="http://www.w3.org/1999/xlink">'
            f"<head><title>不进正文</title><style>p{{}}</style></head><body>{body}</body></html>")


DOCS = {
    "cover.xhtml": '<svg><image xlink:href="../images/cover.png"/></svg>',
    # 章首图 / 空段 / 连续多图 / 图夹在段内 / br 分行 / gif 跳过 / 注音不进正文
    "c1.xhtml": (f'<h1>出 发</h1><p><img src="../images/a.png" alt="a"/></p><p>　　{long("一")}</p>'
                 f'<p> </p><p>　</p><p>{long("二")}</p><img src="../images/b.jpg"/><img src="../images/c.webp"/>'
                 f'<p>前半句<img src="../images/e.png"/>后半句。{long("三")}</p>'
                 f'<p>第一行<br/>第二行<ruby>漢<rt>kan</rt></ruby>。</p><div><img src="../images/d.gif"/></div>'),
    # 没有标题标签：标题来自 nav；章首那行与目录标题相同 → 去掉
    "c2.xhtml": f'<p class="t">归来</p><p>{long("四")}</p><p>{long("五")}</p>',
    # 没标题的插图页：--merge-untitled 并进上一章，a.png 复用不重抽
    "plate.xhtml": '<div><img src="../images/a.png"/></div><p>插图说明。</p>',
    # 标题来自 ncx 之外的 h2；图在最后一段之后
    "c3.xhtml": f'<h2>回家</h2><p>{long("六")}</p><p>{long("七")}<img src="../images/a.png"/></p>',
}


def make_epub(path, docs=DOCS, spine=("cover.xhtml", "c1.xhtml", "c2.xhtml", "plate.xhtml", "c3.xhtml")):
    images = {"cover.png": png(600, 800, b"cover"), "a.png": png(10, 20, b"a"), "b.jpg": JPG, "c.webp": WEBP,
              "e.png": png(5, 5, b"e"), "d.gif": GIF}
    items = "".join(f'<item id="{n}" href="text/{n}" media-type="application/xhtml+xml"/>' for n in docs)
    items += "".join(f'<item id="i{n}" href="images/{n}" media-type="image/x"/>' for n in images)
    items += ('<item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>'
              '<item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>')
    opf = ('<?xml version="1.0"?><package xmlns="http://www.idpf.org/2007/opf" version="3.0">'
           '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>小 王子</dc:title></metadata>'
           f'<manifest>{items}</manifest><spine toc="ncx">'
           + "".join(f'<itemref idref="{n}"/>' for n in spine) + "</spine></package>")
    nav = xhtml('<nav epub:type="toc"><ol><li><a href="text/c1.xhtml">第一章 出发</a></li>'
                '<li><a href="text/c2.xhtml#top">归来</a></li></ol></nav>')
    ncx = ('<?xml version="1.0"?><ncx xmlns="http://www.daisy.org/z3986/2005/ncx/"><navMap>'
           '<navPoint id="p3"><navLabel><text>第三章 回家</text></navLabel><content src="text/c3.xhtml"/></navPoint>'
           '</navMap></ncx>')
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("mimetype", "application/epub+zip")
        z.writestr("META-INF/container.xml", '<?xml version="1.0"?><container version="1.0" '
                   'xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles>'
                   '<rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/>'
                   "</rootfiles></container>")
        z.writestr("OEBPS/content.opf", opf)
        z.writestr("OEBPS/nav.xhtml", nav)
        z.writestr("OEBPS/toc.ncx", ncx)
        for name, body in docs.items():
            z.writestr(f"OEBPS/text/{name}", xhtml(body))
        for name, raw in images.items():
            z.writestr(f"OEBPS/images/{name}", raw)
    return images


class EpubImportTests(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp(prefix="rn-epub-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.epub = os.path.join(self.tmp, "小王子.epub")
        self.images = make_epub(self.epub)
        self.out = os.path.join(self.tmp, "out")
        os.makedirs(self.out)
        self.log = []

    def build(self, **kw):
        kw.setdefault("skips", ["1"])
        kw.setdefault("merge_untitled", True)
        return tool.build(self.epub, self.out, log=self.log.append, **kw)

    def test_after_p_computed_in_the_same_pass_as_paragraphs(self):
        book = self.build()
        self.assertEqual(book["title"], "小 王子")
        self.assertEqual([c["title"] for c in book["chapters"]], ["出 发", "归来", "回家"])
        c1, c2, c3 = book["chapters"]
        p1 = c1["text"].split("\n")
        # 正文一段一行，且与阅读页切段口径逐段相同（没有空段、没有首尾空白）
        for chapter in book["chapters"]:
            self.assertEqual(para_split.split_paragraphs(chapter["text"]), chapter["text"].split("\n"))
        self.assertEqual(p1, [long("一"), long("二"), "前半句后半句。" + long("三"), "第一行", "第二行漢。"])
        self.assertEqual(c1["images"], [{"after_p": -1, "file": "img/c01-01.png"}, {"after_p": 1, "file": "img/c01-02.jpg"},
                                        {"after_p": 1, "file": "img/c01-03.webp"}, {"after_p": 2, "file": "img/c01-04.png"}])
        # 并章：插图页的图跟在上一章最后一段后面，说明文字接在后面；a.png 复用第一章抽出的文件
        self.assertEqual(c2["text"].split("\n"), [long("四"), long("五"), "插图说明。"])
        self.assertEqual(c2["images"], [{"after_p": 1, "file": "img/c01-01.png"}])
        self.assertEqual(c3["images"], [{"after_p": 1, "file": "img/c01-01.png"}])
        with open(os.path.join(self.out, "book.json"), encoding="utf-8") as f:
            self.assertEqual(json.load(f), book)
        self.assertEqual(sorted(os.listdir(os.path.join(self.out, "img"))),
                         ["c01-01.png", "c01-02.jpg", "c01-03.webp", "c01-04.png"])
        self.assertEqual(base._read(os.path.join(self.out, "img", "c01-04.png")), self.images["e.png"])
        self.assertTrue(any("d.gif" in line and "不收" in line for line in self.log))
        self.assertTrue(any(line.startswith("#1 ") and line.endswith("跳过") for line in self.log))

    def test_skip_by_name_and_without_merge(self):
        book = self.build(skips=["cover.xhtml"], merge_untitled=False)
        self.assertEqual([c["title"] for c in book["chapters"]], ["出 发", "归来", "", "回家"])
        self.assertEqual(book["chapters"][2], {"title": "", "text": "插图说明。",
                                               "images": [{"after_p": -1, "file": "img/c01-01.png"}]})
        with self.assertRaises(SystemExit):
            tool.build(self.epub, os.path.join(self.tmp, "out2"), skips=["nope.xhtml"], log=self.log.append)

    def test_to_txt_splits_back_to_the_same_paragraphs_and_images_upload(self):
        book = self.build()
        text = tool.to_txt(book)
        self.assertIsNone(tool.check_txt(book, text))
        chapters = app.split_chapters(text)  # 入库真拆章函数
        self.assertEqual(len(chapters), len(book["chapters"]))
        for (_title, body), chapter in zip(chapters, book["chapters"]):
            self.assertEqual(para_split.split_paragraphs(body), para_split.split_paragraphs(chapter["text"]))
        # 再走一遍真入库：save_book → 导入书配 media_editors → 每章插图按 after_p 走 media 接口上得去
        with patch.object(app, "BOOKS_DIR", os.path.join(self.tmp, "books")), \
                patch.object(app, "WRITING_EVENTS_FILE", os.path.join(self.tmp, "events.json")), \
                patch.object(web_static, "MEDIA_DIR", os.path.join(self.tmp, "media")):
            slug, meta = app.save_book(f"{book['title']}.txt", text.encode("utf-8"))
            meta["media_editors"] = ["birch"]
            app.save_json(os.path.join(app.BOOKS_DIR, slug, "meta.json"), meta)
            for idx, chapter in enumerate(book["chapters"]):
                self.assertEqual(chapter_media._paragraph_count(app.book_dir(slug), idx),
                                 len(chapter["text"].split("\n")))
                images = [{"after_p": i["after_p"], "data": base64.b64encode(
                    base._read(os.path.join(self.out, i["file"]))).decode()} for i in chapter["images"]]
                result = chapter_media.set_chapter_media(slug, idx, "birch", {"media_key": f"epub-img-{idx:04d}",
                                                                            "images": images})
                self.assertEqual([i["after_p"] for i in result["images"]], [i["after_p"] for i in chapter["images"]])

    def test_cli_refuses_txt_that_would_split_differently(self):
        short = {"a.xhtml": "<h1>甲</h1><p>很短。</p>", "b.xhtml": "<h1>乙</h1><p>也短。</p>"}
        epub = os.path.join(self.tmp, "short.epub")
        make_epub(epub, docs=short, spine=tuple(short))
        out = os.path.join(self.tmp, "short-out")
        with redirect_stdout(io.StringIO()), patch("sys.stderr", io.StringIO()) as err:
            self.assertEqual(tool.main([epub, out, "--to-txt"]), 2)
        self.assertIn("没写 txt", err.getvalue())
        self.assertEqual(os.listdir(out), ["book.json"])
        # 正文里混进像章节标题的行：入库会多拆一章 → 同样拒
        tricky = dict(DOCS, **{"c2.xhtml": f'<h2>归来</h2><p>{long("四")}</p><p>第二章 混进来的行</p><p>{long("五")}</p>'})
        epub2 = os.path.join(self.tmp, "tricky.epub")
        make_epub(epub2, docs=tricky)
        os.makedirs(os.path.join(self.tmp, "tricky-out"))
        book = tool.build(epub2, os.path.join(self.tmp, "tricky-out"), skips=["1"], merge_untitled=True,
                          log=self.log.append)
        self.assertIn("4 章", tool.check_txt(book, tool.to_txt(book)))
        # 正常书走 CLI：book.json + <书名>.txt；输出目录非空拒绝
        with redirect_stdout(io.StringIO()):
            self.assertEqual(tool.main([self.epub, os.path.join(self.tmp, "cli"), "--skip", "1",
                                        "--merge-untitled", "--to-txt"]), 0)
        self.assertEqual(sorted(os.listdir(os.path.join(self.tmp, "cli"))), ["book.json", "img", "小 王子.txt"])
        with self.assertRaises(SystemExit):
            tool.main([self.epub, os.path.join(self.tmp, "cli")])

    def test_chapter_patterns_copy_matches_app(self):
        self.assertEqual(tool.CHAPTER_PATTERNS, app.CHAPTER_PATTERNS)


if __name__ == "__main__":
    unittest.main()
