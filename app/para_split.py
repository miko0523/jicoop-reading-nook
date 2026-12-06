"""阅读页切段口径的 Python 版（正文插图的 after_p 按它数段）。

与新阅读页 reader.js 同一规则：正文按 "\\n" 切、每行按 JS String.prototype.trim 去空白、丢空行。
Python 的 str.strip() 与 JS trim 认的空白不完全一样（JS 多认 BOM U+FEFF，少认 \\x1c-\\x1f、U+0085），
所以这里显式列出 JS 的空白集合。正文文件按 get_chapter 同款文本模式读（通用换行：\\r\\n、\\r 都成 \\n）。
本模块是纯函数，不 import app；tools/epub_import.py 也用它。
"""

# ECMAScript WhiteSpace + LineTerminator：TAB VT FF SP NBSP ZWNBSP、Unicode Zs 全部，以及 LF CR LS PS
JS_WS = ("\t\n\v\f\r              "
         "    　﻿")


def split_paragraphs(text):
    """正文 → 段落列表（0 基序号即 after_p / 批注 p 的口径）。"""
    return [line for line in (raw.strip(JS_WS) for raw in str(text).split("\n")) if line]
