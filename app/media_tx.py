"""章节素材的三态事务——横幅 / 语音 / 正文插图各管各的。

changes 的形状（由 chapter_media 解析请求得出）：
  没出现的类别 = 原样保留（清单字段与文件都不动）；
  值为 None     = 只清该类（旧件进备份）；
  值为新内容    = 只替换该类（旧件进备份）：
    banner (raw, ext) → banner.<ext>
    audio  [(raw, ext, dur)] → NN.<ext>
    images [(raw, ext, w, h, after_p)] → img/NN.<ext>，清单 images=[{after_p, src, w, h}]（空则不写这个字段）

一次请求改几类都是同一个事务。顺序：建 backup-<时间戳>/ → 旧 <N>.json 原字节拷进去 → 被替换/清掉那几类的
旧件挪进去（img/ 整个目录挪）→ 写新件（排他创建）→ 清单 save_json → commit 记幂等账。
任一步抛错：删新件、旧件挪回、清单用备份里的原件原子换回（原来没有就删）、本次新建的目录删掉，再原样抛出——
清单和所有旧文件逐字节回到请求前；撤销本身不分配新文件。撤销没做完则抛 RollbackFailed，备份现场保留。调用方持本书锁；软链/越界闸在调用方先过（chapter_revision.assert_safe_write）。
"""
import os
import re
import time
import uuid

import app

NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")  # 清单里认得的章目录直属素材名
IMG_DIR = "img"


def _write_file(path, raw):
    """新文件落盘的唯一出口：排他创建，不跟随已存在的软链（测试在这里注入失败）。"""
    with open(path, "xb") as f:
        f.write(raw)


def _read_bytes(path):
    try:
        with open(path, "rb") as f:
            return f.read()
    except FileNotFoundError:
        return None


def _quiet(fn, *args):
    try:
        fn(*args)
    except OSError:
        pass


def _plan(chapter_dir, manifest, changes):
    """算出要挪进备份的旧件名、要写的新件，并就地改好清单。只看 changes 里出现的类别。"""
    present = set(os.listdir(chapter_dir)) if os.path.isdir(chapter_dir) else set()
    moves, writes = [], []
    if "banner" in changes:
        old = manifest.get("banner")
        moves += [n for n in present if n.startswith("banner.") or (n == old and NAME_RE.fullmatch(n))]
        manifest["banner"] = None
        if changes["banner"] is not None:
            raw, ext = changes["banner"]
            writes.append((f"banner.{ext}", raw))
            manifest["banner"] = f"banner.{ext}"
    if "audio" in changes:
        old = {a.get("src") for a in manifest.get("audio") or [] if isinstance(a, dict)}
        moves += [n for n in present if n in old and NAME_RE.fullmatch(n)]
        manifest["audio"] = []
        for i, (raw, ext, dur) in enumerate(changes["audio"] or []):
            writes.append((f"{i:02d}.{ext}", raw))
            manifest["audio"].append({"src": f"{i:02d}.{ext}", "dur": dur})
    if "images" in changes:
        if IMG_DIR in present:
            moves.append(IMG_DIR)
        manifest.pop("images", None)
        images = []
        for i, (raw, ext, width, height, after_p) in enumerate(changes["images"] or []):
            src = f"{IMG_DIR}/{i:02d}.{ext}"
            writes.append((src, raw))
            images.append({"after_p": after_p, "src": src, "w": width, "h": height})
        if images:
            manifest["images"] = images  # 上传顺序即清单顺序：同锚多图按这个先后排
    # 新件名撞上不在清单里的旧文件：同样先挪进备份，绝不覆盖
    for name, _raw in writes:
        top = name.split("/")[0]
        if top in present and top not in moves:
            moves.append(top)
    return sorted(set(moves)), writes


def apply(cdir, idx, changes, commit):
    """改第 idx 章素材。cdir = media/<slug>；commit(manifest, backup_name) 在清单落盘后调用。

    返回 (manifest, backup_name)；没有可备份的旧东西时 backup_name 为 None。
    """
    chapter_dir = os.path.join(cdir, "chapters", str(idx))
    json_path = os.path.join(cdir, "chapters", f"{idx}.json")
    old_raw = _read_bytes(json_path)
    old = app.load_json(json_path, None) if old_raw is not None else None
    manifest = dict(old) if isinstance(old, dict) else {}  # 清单坏了按空的算，原字节照样进备份
    manifest.setdefault("banner", None)
    manifest.setdefault("audio", [])
    moves, writes = _plan(chapter_dir, manifest, changes)
    state = {"created": [], "backup_dir": None, "moved": [], "written": [], "new_img": None,
             "tmp_existed": os.path.lexists(json_path + ".tmp")}
    backup_name = None
    try:
        os.makedirs(os.path.dirname(cdir), exist_ok=True)  # media 根：别的书也在用，不算本次新建
        for path in (cdir, os.path.dirname(chapter_dir), chapter_dir):
            if not os.path.isdir(path):
                os.mkdir(path)
                state["created"].append(path)
        if moves or old_raw is not None:
            backup_name = f"backup-{time.strftime('%Y%m%d%H%M%S')}-{uuid.uuid4().hex[:4]}"
            backup_dir = os.path.join(chapter_dir, backup_name)
            os.mkdir(backup_dir)
            state["backup_dir"] = backup_dir
            if old_raw is not None:
                _write_file(os.path.join(backup_dir, f"{idx}.json"), old_raw)
            for name in moves:
                os.replace(os.path.join(chapter_dir, name), os.path.join(backup_dir, name))
                state["moved"].append(name)
        for name, raw in writes:
            path = os.path.join(chapter_dir, name)
            if "/" in name and not os.path.isdir(os.path.dirname(path)):
                os.mkdir(os.path.dirname(path))
                state["new_img"] = os.path.dirname(path)
            _write_file(path, raw)
            state["written"].append(path)
        app.save_json(json_path, manifest)
        commit(manifest, backup_name)
    except BaseException as exc:
        try:
            _rollback(chapter_dir, json_path, idx, old_raw, state)
        except RollbackFailed as failed:
            raise failed from exc
        raise
    return manifest, backup_name


class RollbackFailed(Exception):
    """事务失败后撤销也没做完：清单或旧件没回到请求前。备份现场原样留着等人处理。"""


def _rollback(chapter_dir, json_path, idx, old_raw, state):
    """逆序撤销：新件 → 新 img/ → 旧件挪回 → 清单换回备份里的原件 → 备份目录 → 本次新建的目录。

    全程不分配新文件（磁盘满时也能撤）：旧清单直接用备份目录里那份原字节 os.replace 换回。
    任何一步恢复失败都不吞：记下来，备份现场不清，最后抛 RollbackFailed。
    """
    failed = []

    def attempt(what, fn, *args):
        try:
            fn(*args)
        except FileNotFoundError:
            pass
        except OSError as exc:
            failed.append(f"{what}: {exc}")

    for path in reversed(state["written"]):
        attempt("remove new file", os.remove, path)
    if state["new_img"]:
        attempt("remove new img dir", os.rmdir, state["new_img"])
    backup_dir = state["backup_dir"]
    for name in reversed(state["moved"]):
        attempt(f"restore {name}", os.replace, os.path.join(backup_dir, name), os.path.join(chapter_dir, name))
    saved = os.path.join(backup_dir, f"{idx}.json") if backup_dir else None
    if _read_bytes(json_path) != old_raw:
        if old_raw is None:
            attempt("remove new manifest", os.remove, json_path)
        else:
            attempt("restore manifest", os.replace, saved, json_path)  # 原子换回，不新建文件
    elif saved:
        attempt("drop manifest copy", os.remove, saved)
    if failed:
        raise RollbackFailed("; ".join(failed))
    if backup_dir:
        _quiet(os.rmdir, backup_dir)
    if not state["tmp_existed"]:
        _quiet(os.remove, json_path + ".tmp")
    for path in reversed(state["created"]):
        _quiet(os.rmdir, path)
