"""导入书的剧情笔记：DeepSeek 逐章写 150-250 字笔记，给伴读的我们快速接上前情。

- 只认导入的书：meta.source 必须等于 IMPORTED（save_book 写入）；缺失、未知、writing_nook 一律拒绝，
  生成和机器读口都过同一道闸。
- 总开关仍是 app.DEEPSEEK_ENABLED（默认关），key 仍从 config.json 读，都在 app.ds_chat 里判。
- 整章喂给模型（原来只喂前 8000 字，长章后半会丢），MAX_CHARS 只防异常大章。
- 笔记落 books/<slug>/notes/NNN.md，已有的跳过；list_notes 给机器读口用。
- 脚本形态：`python3 book_notes.py <slug>` 同步回填一本（服务不用重启）。
"""

import os
import sys
import threading
import time

import app

NOTE_PROMPT = (
    "你是共读助手，为AI伙伴生成剧情笔记，帮它快速恢复上下文而不必重读全文。"
    "请为这一章写150-250字笔记，包含：出场人物及关系、主要事件、关键伏笔或细节、章末状态。"
    "直接输出笔记正文，不要标题。"
)
MAX_CHARS = 30000
IMPORTED = "imported"

_running = set()
_running_lock = threading.Lock()


def _meta(slug):
    bdir = app.book_dir(slug)
    return app.load_json(os.path.join(bdir, "meta.json"), None) if bdir else None


def is_imported(meta):
    return bool(meta) and meta.get("source") == IMPORTED


def generate(slug, sleep=0.5):
    """同步逐章生成，已有跳过。返回计数；开关关、书不存在或非导入书返回 None。"""
    if not app.DEEPSEEK_ENABLED:
        return None
    meta = _meta(slug)
    if not is_imported(meta):
        return None
    os.makedirs(os.path.join(app.book_dir(slug), "notes"), exist_ok=True)
    made = skipped = failed = 0
    for i in range(len(meta["chapters"])):
        np = app.note_path(slug, i)
        if not np or os.path.exists(np):
            skipped += 1
            continue
        ch = app.get_chapter(slug, i)
        if not ch:
            failed += 1
            continue
        try:
            note = app.ds_chat(
                NOTE_PROMPT,
                f"《{meta['title']}》{ch['title']}\n\n{ch['text'][:MAX_CHARS]}",
                task="剧情笔记",
                detail=f"{meta['title']}·{ch['title'][:20]}",
            )
        except Exception:
            failed += 1
            time.sleep(5)
            continue
        if not note:
            failed += 1
            continue
        with open(np, "w", encoding="utf-8") as f:
            f.write(f"# {ch['title']}\n\n{note}\n")
        made += 1
        time.sleep(sleep)
    return {"made": made, "skipped": skipped, "failed": failed}


def gen_async(slug):
    """上传后台触发；同一本书同时只跑一个线程。"""
    if not app.DEEPSEEK_ENABLED or not is_imported(_meta(slug)):
        return
    with _running_lock:
        if slug in _running:
            return
        _running.add(slug)

    def work():
        try:
            generate(slug)
        finally:
            with _running_lock:
                _running.discard(slug)

    threading.Thread(target=work, daemon=True).start()


def list_notes(slug, upto=None):
    """机器读口：按章序返回已有笔记；upto 给了就只到第 upto 章（含）。书不存在或非导入书返回 None。"""
    meta = _meta(slug)
    if not is_imported(meta) or not meta.get("chapters"):
        return None
    last = len(meta["chapters"]) - 1 if upto is None else min(upto, len(meta["chapters"]) - 1)
    notes = []
    for i in range(last + 1):
        np = app.note_path(slug, i)
        if np and os.path.exists(np):
            with open(np, encoding="utf-8") as f:
                notes.append({"chapter": i, "title": meta["chapters"][i], "note": f.read().strip()})
    return {
        "slug": slug,
        "title": meta.get("title", slug),
        "total": len(meta["chapters"]),
        "notes": notes,
    }


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("用法：python3 book_notes.py <slug>")
    result = generate(sys.argv[1], sleep=0.2)
    print(result if result is not None else "未生成：开关关闭、书不存在或不是导入的书")
