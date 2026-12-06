"""单书插章的事务账本：暂存/留档目录、journal 阶段、回滚与启动恢复、恢复失败的书名单。

全部落在 DATA_DIR/insert_tx/<slug>/<insert_key>/（insert_key 是单书作用域；与 books/、media/ 同一文件系统，
os.replace 换位；
不在 books/、media/ 根下，书架 list_books 与 /v2/covers 静态路由都碰不到）：
  journal.json                 {slug, key, position, phase, book_live, media_live, had_media, globals}
  orig/<name>                  动手前全局 JSON 的原字节（topic / progress / annotation_events / writing_events）
  book/  media/                暂存：按新章号排好的整书与整份素材（换位后就成了正式目录）
  before_book/  before_media/  换位挪下来的原目录；成功后留档在此，不删
阶段 staging → swap → json → verify → done，每进一个阶段先落 journal 再动手。
done 之前失败（进程内异常，或进程死了重启）一律回到插入前：原目录换回、全局 JSON 写回原字节、
本事务目录删掉（此时里面只剩暂存副本与原字节拷贝）。done 之后什么都不回滚。
回滚失败（或进程中途死掉、重启恢复也回滚不动）的书进 stuck 名单：insert_gate 对它的请求一律 503，
别的书照常。事务的串行与读写隔离靠 insert_gate 的读写门，本模块不拿门。
"""
import os
import shutil
import sys
import threading

import app

TX_ROOT = None  # 默认 DATA_DIR/insert_tx；测试可直接重绑
JOURNAL = "journal.json"

_stuck = set()  # 插章没收口、回滚不动的书：请求一律 503，等人看或重启恢复
_stuck_guard = threading.Lock()


def tx_root():
    return TX_ROOT or os.path.join(app.DATA_DIR, "insert_tx")


def tx_dir(slug, key):
    """slug 过了 SLUG_RE（与 books/<slug> 同一套），可直接当目录名；同一个 key 在不同书里互不相干。"""
    return os.path.join(tx_root(), slug, key)


def mark_stuck(slug):
    with _stuck_guard:
        _stuck.add(slug)


def clear_stuck(slug):
    with _stuck_guard:
        _stuck.discard(slug)


def is_stuck(slug):
    with _stuck_guard:
        return slug in _stuck


def stuck_slugs():
    with _stuck_guard:
        return set(_stuck)


def _move(src, dst):
    """目录换位的唯一出口（同一文件系统内 rename，测试在这里注入崩溃）。"""
    os.replace(src, dst)


def begin(tdir, journal, global_paths):
    """事务目录已建好：先拷全局 JSON 原字节，再落第一版 journal（staging）。

    journal 落盘前死掉 → 重启时这个目录没有 journal，按"正式数据没动过"直接删。
    """
    orig = os.path.join(tdir, "orig")
    os.makedirs(orig)
    for name, path in global_paths.items():
        existed = os.path.isfile(path)
        if existed:
            shutil.copyfile(path, os.path.join(orig, name))
        journal["globals"][name] = {"path": path, "existed": existed}
    app.save_json(os.path.join(tdir, JOURNAL), journal)


def set_phase(tdir, journal, phase):
    journal["phase"] = phase
    app.save_json(os.path.join(tdir, JOURNAL), journal)


def _pairs(tdir, journal):
    """(正式目录, 暂存目录, 留档目录)：书一对，有素材目录时再一对。"""
    pairs = [(journal["book_live"], os.path.join(tdir, "book"), os.path.join(tdir, "before_book"))]
    if journal.get("had_media"):
        pairs.append((journal["media_live"], os.path.join(tdir, "media"),
                      os.path.join(tdir, "before_media")))
    return pairs


def swap(tdir, journal):
    """原目录挪去留档名，暂存目录挪成正式名（书、素材各一次）。"""
    set_phase(tdir, journal, "swap")
    for live, staged, before in _pairs(tdir, journal):
        _move(live, before)
        _move(staged, live)


def _unswap(live, staged, before):
    """按现场状态把原目录换回；重复执行安全（已换回就什么都不做）。"""
    if not os.path.isdir(before):
        return  # 原目录从没挪走，或已经挪回
    if os.path.lexists(live):
        if os.path.lexists(staged):
            raise RuntimeError("live and staged both present")  # 不认识的现场，不猜
        _move(live, staged)
    _move(before, live)


def _restore_globals(tdir, journal):
    """全局 JSON 写回动手前的原字节（tmp+replace）；原来没有的文件删掉。"""
    for name, info in journal["globals"].items():
        path = info["path"]
        if info["existed"]:
            tmp = path + ".tmp"
            shutil.copyfile(os.path.join(tdir, "orig", name), tmp)
            os.replace(tmp, path)
        elif os.path.lexists(path):
            os.remove(path)


def discard(tdir):
    """删本事务目录。只在原目录都已归位（before_* 不在）时删：此时里面只剩暂存副本。"""
    for name in ("before_book", "before_media"):
        if os.path.lexists(os.path.join(tdir, name)):
            raise RuntimeError("original still parked in tx dir")
    shutil.rmtree(tdir)
    try:
        os.rmdir(os.path.dirname(tdir))  # 这本书名下没有别的事务目录了就一并收掉
    except OSError:
        pass


def rollback(tdir, journal):
    """回到插入前。按阶段幂等：中途再死，重启再跑一遍结果一样。"""
    phase = journal.get("phase")
    if phase == "done":
        return
    if phase in ("json", "verify"):
        _restore_globals(tdir, journal)
    if phase != "staging":
        for live, staged, before in _pairs(tdir, journal):
            _unswap(live, staged, before)
    discard(tdir)


def _tx_dirs(root):
    """insert_tx/<slug>/<key>/ 两层，按名字排序；软链与杂项一律跳过。"""
    for slug in sorted(os.listdir(root)):
        sdir = os.path.join(root, slug)
        if os.path.islink(sdir) or not os.path.isdir(sdir):
            continue
        for key in sorted(os.listdir(sdir)):
            tdir = os.path.join(sdir, key)
            if not os.path.islink(tdir) and os.path.isdir(tdir):
                yield f"{slug}/{key}", tdir


def recover_all():
    """进程启动时、对外接流量前调用（insert_gate.recover_all 持独占门调它）：
    未 done 的事务一律回滚；回滚不了的书进 stuck 名单挂 503，别的书照常。"""
    root = tx_root()
    if not os.path.isdir(root):
        return {}
    report = {}
    for name, tdir in _tx_dirs(root):
        journal = app.load_json(os.path.join(tdir, JOURNAL), None)
        if isinstance(journal, dict) and journal.get("phase") == "done":
            continue  # 已封口的留档
        if not isinstance(journal, dict) and not set(os.listdir(tdir)) <= {"orig"}:
            # 没 journal 的事务目录最多只有 orig/（journal 落盘前就死了）；别的样子不认识，一个字节不动
            report[name] = "skipped: unknown layout"
            print(f"chapter insert recovery {name}: {report[name]}", file=sys.stderr)
            continue
        try:
            if isinstance(journal, dict):
                rollback(tdir, journal)
            else:
                discard(tdir)  # journal 都没落下就死了：正式数据一个字节没动
            report[name] = "rolled_back"
        except Exception as exc:  # 回滚不动：这本书挂 503 等人看
            if isinstance(journal, dict) and journal.get("slug"):
                mark_stuck(journal["slug"])
            report[name] = f"failed: {type(exc).__name__}"
        print(f"chapter insert recovery {name}: {report[name]}", file=sys.stderr)
    return report
