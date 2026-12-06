#!/usr/bin/env python3
"""通用 epub → 读书角导入素材。只在本机读 epub、写文件，不连任何服务器。

用法：
  python3 tools/epub_import.py 书.epub 输出目录 [--skip 1 --skip copyright.xhtml ...] [--merge-untitled] [--to-txt]
产出（输出目录须不存在或为空）：
  book.json  {title, chapters:[{title, text, images:[{after_p, file}]}]}
             text 一段一行（与现有入库 txt 同口径）；file 相对输出目录（img/cNN-MM.<ext>，同一张图只抽一次）
  img/       抽出来的图，只留服务端收的 png/jpg/webp（gif、svg 等跳过并提示）
  --to-txt   另出 <书名>.txt：每章「第N章 标题」一行起头、一段一行，喂现有 save_book（网页上传）。写之前先按
             app.split_chapters 的本地拆章规则自检一遍，拆出来的章数或任一章段落对不上 book.json 就不写、退出码 2
             （常见原因：不到 3 章 / 平均每章不足 500 字 / 正文里有像章节标题的行）。

章节怎么划：spine 里每个 xhtml 默认一章；标题取首个 h1/h2/h3，没有就用 nav/ncx 目录里的标题。
  --skip            按 spine 序号（从 1 数，见运行时打印的清单）或文件名跳过封面、版权页等，可重复给；
  --merge-untitled  没有标题的文档并入前一章（插图页、续页）。
章首第一行若就是标题行（标题标签本身，或与目录标题相同的那行），去掉这一行。

after_p 口径：与阅读页切段同口径（para_split：按 \\n 切、trim、丢空行，0 基；-1 = 章首）。
在生成最终正文段落的同一遍遍历里算：遇到 <img>/<image> 时记下「此刻已经输出了多少个非空段」-1；
图夹在段内的算跟在该段之后；空段不计数；并章时按前一章段数整体平移。
"""
import argparse
import json
import os
import posixpath
import re
import sys
import zipfile
from html.parser import HTMLParser
from urllib.parse import unquote
from xml.etree import ElementTree

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "app"))
import image_probe  # noqa: E402  只读文件头，纯函数
import para_split  # noqa: E402  阅读页切段口径，纯函数

BLOCK_TAGS = {"p", "div", "h1", "h2", "h3", "h4", "h5", "h6", "li", "ul", "ol", "dl", "dt", "dd", "blockquote",
              "section", "article", "aside", "header", "footer", "nav", "pre", "table", "tr", "td", "th",
              "figure", "figcaption", "hr", "br", "body", "main"}
HEADINGS = {"h1", "h2", "h3"}
SKIP_TEXT = {"head", "title", "script", "style", "rt", "rp"}  # 注音 rt/rp 不进正文
WS_RE = re.compile(r"\s+")
TXT_TITLE_MAX = 38  # 入库标题正则在「第N章」后最多认 40 个字符，留两格余量
# 抄自 app.CHAPTER_PATTERNS（tests/test_epub_import.py 断言两边逐字一致；app 改了这里跟着改）
CHAPTER_PATTERNS = [
    r"^\s*((?:第\s*[0-9一二三四五六七八九十百千两〇零]+\s*[章节回卷部集])[^\n]{0,40}"
    r"|(?:序章|序幕|楔子|引子|尾声|终章|后记|番外)[^\n]{0,40}"
    r"|(?:Chapter|CHAPTER)\s+\d+[^\n]{0,40})\s*$",
    r"^\s*(\d{3,4}\s+[^\n]{1,40}?)\s*$",
    r"^\s*(\d{1,4}\s*[、.．·:：\s][^\n]{1,35}?)\s*$",
    r"^\s*([一二三四五六七八九十百]+\s*[、.．·:：][^\n]{1,35}?)\s*$",
]


def clean(text):
    """一段文字收成一行：各种空白（含全角空格、不换行空格）并成一个半角空格，去 BOM，去首尾。"""
    return WS_RE.sub(" ", text.replace("﻿", "")).strip()


def _local(tag):
    return tag.rsplit("}", 1)[-1]


def _resolve(base_file, href):
    return posixpath.normpath(posixpath.join(posixpath.dirname(base_file), unquote(href.split("#")[0])))


class DocWalker(HTMLParser):
    """一遍走完一个 xhtml：段落与插图位置同时产出。images = [(after_p, src)]，src 是文档里的原始引用。"""

    def __init__(self, toc_title):
        super().__init__(convert_charrefs=True)
        self.toc_title = toc_title
        self.paras, self.images, self.title = [], [], None
        self._buf, self._pending, self._skip, self._heading, self._dropped = [], [], 0, None, False

    def handle_starttag(self, tag, attrs):
        if tag in SKIP_TEXT:
            self._skip += 1
        elif tag == "br" and self._heading:
            self._buf.append(" ")  # 标题里的换行只当空格，标题保持一行
        elif tag in BLOCK_TAGS:
            self._flush()
        if tag in HEADINGS and self._heading is None:
            self._heading = tag
        if tag in ("img", "image"):
            attrs = dict(attrs)
            src = attrs.get("src") or attrs.get("xlink:href") or attrs.get("href")
            if src:
                if clean("".join(self._buf)):
                    self._pending.append(src)  # 图夹在段内：跟在这一段之后，段落收口时落位
                else:
                    self.images.append((len(self.paras) - 1, src))

    def handle_endtag(self, tag):
        if tag in SKIP_TEXT:
            self._skip = max(0, self._skip - 1)
        elif tag in BLOCK_TAGS and not (tag == "br" and self._heading):
            self._flush()
        if tag == self._heading:
            self._heading = None

    def handle_data(self, data):
        if not self._skip:
            self._buf.append(data)

    def close(self):
        super().close()
        self._flush()

    def _flush(self):
        text = clean("".join(self._buf))
        self._buf = []
        if text:
            if self._heading and self.title is None:
                self.title = text
            # 章首第一行就是标题行：去掉这一行（只去一次）
            if not self.paras and not self._dropped and (self._heading or text == self.toc_title):
                self._dropped = True
            else:
                self.paras.append(text)
        for src in self._pending:
            self.images.append((len(self.paras) - 1, src))
        self._pending = []


class _NavTitles(HTMLParser):
    """EPUB3 nav 文档：<nav> 里每个 <a href> 的文字。"""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.links, self._nav, self._href, self._text = [], 0, None, []

    def handle_starttag(self, tag, attrs):
        if tag == "nav":
            self._nav += 1
        elif tag == "a" and self._nav:
            self._href, self._text = dict(attrs).get("href"), []

    def handle_endtag(self, tag):
        if tag == "nav":
            self._nav = max(0, self._nav - 1)
        elif tag == "a" and self._href:
            self.links.append((self._href, clean("".join(self._text))))
            self._href = None

    def handle_data(self, data):
        if self._href:
            self._text.append(data)


def read_package(z):
    """→ (书名, spine 文档路径列表, {文档路径: 目录标题})。"""
    container = ElementTree.fromstring(z.read("META-INF/container.xml"))
    opf_path = next(e.get("full-path") for e in container.iter() if _local(e.tag) == "rootfile")
    opf = ElementTree.fromstring(z.read(opf_path))
    title = next((clean(e.text) for e in opf.iter() if _local(e.tag) == "title" and e.text and clean(e.text)), "")
    manifest = {e.get("id"): e for e in opf.iter() if _local(e.tag) == "item" and e.get("href")}
    path = {key: _resolve(opf_path, e.get("href")) for key, e in manifest.items()}
    spine_el = next(e for e in opf.iter() if _local(e.tag) == "spine")
    spine = [path[e.get("idref")] for e in spine_el if _local(e.tag) == "itemref" and e.get("idref") in path
             and "html" in manifest[e.get("idref")].get("media-type", "")]
    toc = {}
    for key, e in manifest.items():
        if "nav" in (e.get("properties") or "").split():
            parser = _NavTitles()
            parser.feed(z.read(path[key]).decode("utf-8", "replace"))
            for href, text in parser.links:
                if text:
                    toc.setdefault(_resolve(path[key], href), text)
    ncx = spine_el.get("toc") or next((k for k, e in manifest.items()
                                       if e.get("media-type") == "application/x-dtbncx+xml"), None)
    if ncx in path:
        for point in ElementTree.fromstring(z.read(path[ncx])).iter():
            if _local(point.tag) != "navPoint":
                continue
            label = next((clean(t.text or "") for t in point.iter() if _local(t.tag) == "text"), "")
            src = next((c.get("src") for c in point if _local(c.tag) == "content"), None)
            if label and src:
                toc.setdefault(_resolve(path[ncx], src), label)
    return title, spine, toc


def _skipped(skips, position, name):
    return str(position) in skips or name in skips or posixpath.basename(name) in skips


def build(epub_path, out_dir, skips=(), merge_untitled=False, log=print):
    """读 epub，写 out_dir/book.json 与 out_dir/img/；返回 book 字典。"""
    skips = set(skips)
    chapters, files = [], {}  # files: zip 内图片路径 → 输出相对路径
    with zipfile.ZipFile(epub_path) as z:
        title, spine, toc = read_package(z)
        unknown = skips - {str(i) for i in range(1, len(spine) + 1)} - set(spine) - {posixpath.basename(n) for n in spine}
        if unknown:
            raise SystemExit(f"--skip 没对上任何 spine 文档：{sorted(unknown)}")
        for position, name in enumerate(spine, 1):
            walker = DocWalker(toc.get(name))
            walker.feed(z.read(name).decode("utf-8", "replace"))
            walker.close()
            doc_title = walker.title or toc.get(name)
            note = f"#{position} {name} 标题={doc_title or '（无）'} 段={len(walker.paras)} 图={len(walker.images)}"
            if _skipped(skips, position, name):
                log(note + " → 跳过")
                continue
            if not walker.paras and not walker.images:
                log(note + " → 空文档，略过")
                continue
            if not doc_title and merge_untitled and chapters:
                chapter, offset = chapters[-1], len(chapters[-1]["paras"])
                log(note + f" → 并入第 {len(chapters)} 章")
            else:
                chapter, offset = {"title": doc_title or "", "paras": [], "images": []}, 0
                chapters.append(chapter)
                log(note + f" → 第 {len(chapters)} 章")
            chapter["paras"] += walker.paras
            for after_p, src in walker.images:
                out = _extract(z, name, src, len(chapters), files, out_dir, log)
                if out:
                    chapter["images"].append({"after_p": after_p + offset, "file": out})
    book = {"title": title, "chapters": [{"title": c["title"], "text": "\n".join(c["paras"]), "images": c["images"]}
                                         for c in chapters]}
    with open(os.path.join(out_dir, "book.json"), "w", encoding="utf-8") as f:
        json.dump(book, f, ensure_ascii=False, indent=1)
    return book


def _extract(z, doc, src, chapter_no, files, out_dir, log):
    """把一张图抽到 out_dir/img/；服务端不收的类型跳过。返回相对输出目录的路径或 None。"""
    if re.match(r"^[a-z][a-z0-9+.-]*:", src, re.I):
        log(f"  跳过外链/内嵌图：{src[:60]}")
        return None
    path = _resolve(doc, src)
    if path in files:
        return files[path]
    try:
        raw = z.read(path)
        ext, width, height = image_probe.probe(raw)
    except KeyError:
        log(f"  跳过：epub 里找不到 {path}")
        return None
    except ValueError:
        log(f"  跳过：{path} 不是 png/jpg/webp（服务端不收）")
        return None
    if len(raw) > 5 * 1024 * 1024 or max(width, height) > 8000:
        log(f"  注意：{path} 超出服务端上限（单图 ≤5MB、宽高 ≤8000），上传前先缩")
    rel = f"img/c{chapter_no:02d}-{sum(v.startswith(f'img/c{chapter_no:02d}-') for v in files.values()) + 1:02d}.{ext}"
    os.makedirs(os.path.join(out_dir, "img"), exist_ok=True)
    with open(os.path.join(out_dir, rel), "wb") as f:
        f.write(raw)
    files[path] = rel
    return rel


def to_txt(book):
    """book.json → save_book 能吃的 txt：每章「第N章 标题」一行，正文一段一行，章间空一行。"""
    parts = [f"第{i}章 {clean(c['title'])[:TXT_TITLE_MAX]}".rstrip() + "\n" + c["text"] + "\n"
             for i, c in enumerate(book["chapters"], 1)]
    return "\n".join(parts)


def local_split(text):
    """复刻 app.split_chapters 的本地拆章分支（不走 AI / 按字数兜底）；按标题拆不出来 → None。"""
    best = None
    for pat in CHAPTER_PATTERNS:
        matches = list(re.finditer(pat, text, re.MULTILINE))
        if len(matches) >= 3 and (best is None or len(matches) > len(best) * 1.15):
            best = matches
    if not best:
        return None
    head = text[:best[0].start()].strip()
    chapters = [("开篇", head)] if len(head) > 200 else []
    for i, m in enumerate(best):
        body = text[m.end():best[i + 1].start() if i + 1 < len(best) else len(text)].strip()
        if body:
            chapters.append((m.group(1).strip(), body))
    if not chapters or sum(len(b) for _, b in chapters) / len(chapters) <= 500:
        return None
    return chapters


def check_txt(book, text):
    """txt 拆回来的每章段落必须与 book.json 一致；不一致返回原因，一致返回 None。"""
    want = [para_split.split_paragraphs(c["text"]) for c in book["chapters"]]
    got = local_split(text)
    if got is None:
        return f"入库时不会按「第N章」拆（共 {len(want)} 章；要求至少 3 章、平均每章超过 500 字）"
    got = [para_split.split_paragraphs(body) for _, body in got]
    if len(got) != len(want):
        return f"入库会拆成 {len(got)} 章，book.json 是 {len(want)} 章（多半是正文里有像章节标题的行）"
    for i, (a, b) in enumerate(zip(got, want), 1):
        if a != b:
            return f"第 {i} 章入库后的段落和 book.json 对不上（{len(a)} 段 vs {len(b)} 段）"
    return None


def main(argv=None):
    parser = argparse.ArgumentParser(description="epub → 读书角 book.json + 插图（只在本机产出文件）")
    parser.add_argument("epub")
    parser.add_argument("out_dir")
    parser.add_argument("--skip", action="append", default=[], help="跳过的 spine 序号（从 1 数）或文件名，可重复")
    parser.add_argument("--merge-untitled", action="store_true", help="没有标题的文档并入前一章")
    parser.add_argument("--to-txt", action="store_true", help="另出 <书名>.txt 供现有 save_book 入库")
    args = parser.parse_args(argv)
    if os.path.isdir(args.out_dir) and os.listdir(args.out_dir):
        raise SystemExit(f"输出目录不是空的：{args.out_dir}")
    os.makedirs(args.out_dir, exist_ok=True)
    book = build(args.epub, args.out_dir, args.skip, args.merge_untitled)
    print(f"《{book['title']}》{len(book['chapters'])} 章，插图 "
          f"{sum(len(c['images']) for c in book['chapters'])} 处 → {os.path.join(args.out_dir, 'book.json')}")
    if args.to_txt:
        text = to_txt(book)
        problem = check_txt(book, text)
        if problem:
            print(f"没写 txt：{problem}", file=sys.stderr)
            return 2
        name = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "-", book["title"]).strip(" .") or "book"
        with open(os.path.join(args.out_dir, f"{name}.txt"), "w", encoding="utf-8") as f:
            f.write(text)
        print(f"txt → {os.path.join(args.out_dir, name + '.txt')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
