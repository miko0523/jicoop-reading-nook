#!/usr/bin/env python3
"""部署小脚本：给导入书（source=imported）的 meta.json 设置/撤销 media_editors。

  python3 set_media_editors.py --config <config.json> --data-dir <数据目录> --slug <书的 slug> --editors <成员id>[,<成员id>]
  python3 set_media_editors.py --data-dir <数据目录> --slug <书的 slug> --clear

- --editors 与 --clear 互斥，必须给其一。--clear 删除该书 meta 里的 media_editors 字段（撤权）；字段本来就没有则不写文件。
- 只接受 source=imported 的书；writing_nook 书、不存在的书、坏 meta 一律拒绝并且不动文件。
- 整个字段按给定名单替换（不是追加）；名单里每个名字必须是 config.json 成员表（members.agents）里的
  AI 成员 id（--editors 时必须给 --config），重复项去重。
- 写法：同目录建临时文件 → 保持原文件权限/属主 → os.replace 原子换位；失败不留半截文件。
  原属主保不住（chown 失败）就在换位之前整体失败、原件不动、临时文件清掉，不会静默换成脚本执行者的属主。
- 输出只有这一个字段的改前/改后（不打印 meta 其他内容）。
- 生产 meta.json 不手改，走这个脚本；服务不必重启（每次请求现读 meta）。
"""
import argparse
import json
import os
import re
import stat
import sys
import tempfile

# 成员 id 规则与 app/members.py、SLUG_RE 与 app.py 保持一致（tests/test_set_media_editors.py 有对账用例）
ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
SLUG_RE = re.compile(r"^[\w一-鿿-]{1,80}$")
FIELD = "media_editors"


ABSENT = object()  # meta 里本来没有这个字段（区别于字段值是 null）


class UsageError(Exception):
    """参数、书本身或运行环境（比如保不住原属主）不符合要求：打印到 stderr，退出码 1，meta 原样不动。"""


def load_known_actors(config_path):
    """config.json 的 members.agents → AI 成员 id 元组（配置顺序）。读不出或没有成员都算用法错误。"""
    if not config_path:
        raise UsageError("--editors 需要 --config <config.json>，用来核对成员 id")
    try:
        with open(config_path, encoding="utf-8") as f:
            cfg = json.load(f)
    except (OSError, json.JSONDecodeError):
        raise UsageError("config.json 读不出来或不是合法 JSON") from None
    agents = (cfg.get("members") or {}).get("agents") if isinstance(cfg, dict) else None
    ids = tuple(a["id"] for a in agents or [] if isinstance(a, dict) and isinstance(a.get("id"), str)
                and ID_RE.fullmatch(a["id"]))
    if not ids:
        raise UsageError("config.json 的成员表（members.agents）里没有 AI 成员")
    return ids


def parse_editors(value, known):
    names = [part.strip() for part in value.split(",")]
    if not names or any(not name for name in names):
        raise UsageError(f"--editors 不能为空，名字之间用英文逗号，例如 {','.join(known[:2])}")
    unknown = [name for name in names if name not in known]
    if unknown:
        raise UsageError(f"未知 actor：{', '.join(unknown)}（只认 {', '.join(known)}）")
    return list(dict.fromkeys(names))


def meta_path_for(data_dir, slug):
    if not SLUG_RE.match(slug):
        raise UsageError("slug 不合法")
    bdir = os.path.join(data_dir, "books", slug)
    path = os.path.join(bdir, "meta.json")
    if os.path.islink(bdir) or os.path.islink(path):
        raise UsageError("书目录或 meta.json 是软链，拒绝")
    if not os.path.isfile(path):
        raise UsageError(f"找不到这本书：{slug}")
    return path


def load_meta(path):
    try:
        with open(path, encoding="utf-8") as f:
            meta = json.load(f)
    except (OSError, json.JSONDecodeError):
        raise UsageError("meta.json 读不出来或不是合法 JSON") from None
    if not isinstance(meta, dict):
        raise UsageError("meta.json 不是对象")
    if meta.get("source") != "imported":
        raise UsageError("只接受 source=imported 的书（写书信箱的书不用这个字段）")
    return meta


def write_atomic(path, meta):
    """tmp + os.replace；格式同 app.save_json（indent=1、不转义中文），权限/属主沿用原文件。

    属主（uid:gid）一律显式 chown 回原值：做不到就在 os.replace 之前抛 UsageError，
    原件保留、临时文件清掉——不留下"能写但属主被换成执行者"的半成品。"""
    st = os.stat(path)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".meta.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(meta, f, ensure_ascii=False, indent=1)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, stat.S_IMODE(st.st_mode))
        try:
            os.chown(tmp, st.st_uid, st.st_gid)
        except OSError as e:
            raise UsageError(f"保不住原文件属主 {st.st_uid}:{st.st_gid}（{e.strerror or e}），"
                             "meta.json 没动；请用能 chown 的身份（如 sudo）重跑") from None
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.remove(tmp)
        raise


def show(value):
    return "(absent)" if value is ABSENT else json.dumps(value, ensure_ascii=False)


def main(argv=None):
    parser = argparse.ArgumentParser(description="设置/撤销导入书的 media_editors（章节素材维护人）")
    parser.add_argument("--config", help="读书角的 config.json（--editors 时必填，用来核对成员 id）")
    parser.add_argument("--data-dir", required=True, help="读书角数据目录（含 books/）")
    parser.add_argument("--slug", required=True, help="书的 slug")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--editors", help="成员 id 名单，逗号分隔（整体替换）")
    mode.add_argument("--clear", action="store_true", help="撤权：删除该书的 media_editors 字段")
    args = parser.parse_args(argv)
    try:
        editors = None if args.clear else parse_editors(args.editors, load_known_actors(args.config))
        path = meta_path_for(args.data_dir, args.slug)
        meta = load_meta(path)
        before = meta[FIELD] if FIELD in meta else ABSENT
        after = ABSENT if args.clear else editors
        if before != after:  # 两边都没有字段（ABSENT 同一对象）= 无事可做，不写文件
            if args.clear:
                del meta[FIELD]
            else:
                meta[FIELD] = editors
            write_atomic(path, meta)
    except UsageError as e:
        print(f"拒绝：{e}", file=sys.stderr)
        return 1
    print(f"{FIELD} before: {show(before)}")
    print(f"{FIELD} after:  {show(after)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
