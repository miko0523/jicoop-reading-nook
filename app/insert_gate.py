"""插章的读写门与章号换算（10/2 复核返修：并发错章、换位窗口漏书）。

门：进程内一把写者优先的读写门 GATE。
- 除 /v2/ 静态文件外，每个请求从进门（parse_request）到处理完（handle_one_request 结束）全程持共享门；
- 插章事务持独占门（chapter_insert.insert_chapter 里拿，最多等 EXCLUSIVE_TIMEOUT 秒，等不到 503 busy）；
  插章请求本身不拿共享门（否则自己等自己）。
- 写者优先：有插章在等，新请求先排队；已在里面的请求跑完插章才开始；插章结束后排队的请求再进。
  所以每个请求要么整段跑在插章前，要么整段跑在插章后；两次 rename 之间没有请求读得到书目或章节。
- /v2/ 静态文件（封面、横幅、语音 Range）不拿门：慢客户端下载不卡插章；换位一瞬间最多 404 或拿到旧件。

章号换算（全站只此一处）：
- 每个请求进门时记下「插章代际」（本进程已提交的插章序号）；拿到共享门时若这期间有插章提交，
  就把请求带的章号按这些插章依次换算（章号 >= 插入位的 +1），再交给原路由，路由与数据层一行不改。
- 换算入口：URL 里的章号（CHAPTER_ROUTES）与 POST /api/progress 请求体里的 ch；
  插章自己的 position 在拿到独占门后用 translate() 换算（幂等比对仍用原值）。
- 只换算「进门早于插章提交」的请求；插章提交后才进门的请求按字面执行
  （没刷新的旧页面之后再发来的请求属于 README 写明的代价）。

另：恢复失败挂着的书（chapter_insert_journal 的 stuck 名单），URL 带它的请求一律 503。

配对不变量：请求在哪一把门上拿的共享门，就在同一把门上放（GateMixin 记住拿到的门对象）。
不能在放门时再按名字查一次模块全局 GATE——GATE 一旦被换掉（测试每例换一把新门），晚一步
收尾的请求线程会把旧门的「放」记到新门上：新门读者计数变 -1，之后的插章等独占门要等到超时。
"""
import io
import json
import re
import threading
from urllib.parse import quote, unquote, urlparse

import chapter_insert_journal as journal

import app

EXCLUSIVE_TIMEOUT = 30  # 插章等门最多 30 秒，等不到回 503 busy
SHARED_TIMEOUT = 60     # 普通请求排在插章后面最多等 60 秒（插章卡死时别把请求线程全挂住）
STATIC_PREFIX = "/v2/"
INSERT_ROUTE = re.compile(r"^/api/writer/books/[^/]+/chapters/insert$")
CHAPTER_ROUTES = (  # URL 里带章号（0 基）的路由；slug 在前、章号在后
    re.compile(r"^/read/(?P<slug>[^/]+)/(?P<ch>\d+)$"),
    re.compile(r"^/api/chapter/(?P<slug>[^/]+)/(?P<ch>\d+)$"),
    re.compile(r"^/api/note/(?P<slug>[^/]+)/(?P<ch>\d+)$"),
    re.compile(r"^/api/annotations/(?P<slug>[^/]+)/(?P<ch>\d+)$"),
    re.compile(r"^/api/agent/books/(?P<slug>[^/]+)/chapters/(?P<ch>\d+)$"),
    re.compile(r"^/api/agent/annotations/(?P<slug>[^/]+)/(?P<ch>\d+)/[a-f0-9]{8}/reply$"),
    re.compile(r"^/api/writer/books/(?P<slug>[^/]+)/chapters/(?P<ch>\d+)/(?:revise|media)$"),
)
PROGRESS_PATH = "/api/progress"
PROGRESS_LIMIT = 1024 * 1024  # 与路由层 body() 默认上限一致；超了不读，交给路由按原样拒


class RWGate:
    """写者优先的读写门：有写者在等时新读者排队；写者等读者清空，超时放弃。"""

    def __init__(self):
        self._cond = threading.Condition()
        self._readers = 0
        self._writer = False
        self._writers_waiting = 0

    def acquire_shared(self, timeout):
        with self._cond:
            if not self._cond.wait_for(lambda: not self._writer and not self._writers_waiting, timeout):
                return False
            self._readers += 1
            return True

    def release_shared(self):
        with self._cond:
            self._readers -= 1
            if not self._readers:
                self._cond.notify_all()

    def acquire_exclusive(self, timeout):
        with self._cond:
            self._writers_waiting += 1
            ok = self._cond.wait_for(lambda: not self._writer and not self._readers, timeout)
            self._writers_waiting -= 1
            if ok:
                self._writer = True
            else:
                self._cond.notify_all()  # 放行排在这个写者后面的读者
            return ok

    def release_exclusive(self):
        with self._cond:
            self._writer = False
            self._cond.notify_all()


GATE = RWGate()
_log = []  # [(seq, slug, position)]：本进程已提交的插章，按提交顺序
_log_guard = threading.Lock()
_local = threading.local()


def current_seq():
    with _log_guard:
        return _log[-1][0] if _log else 0


def record_insert(slug, position):
    """插章提交后（仍持独占门时）调用：代际 +1。"""
    with _log_guard:
        _log.append(((_log[-1][0] if _log else 0) + 1, slug, position))


def entry_seq():
    """当前请求进门时的代际；不是经 HTTP 进来的调用（测试、脚本）取此刻。"""
    entry = getattr(_local, "entry", None)
    return current_seq() if entry is None else entry


def _moves_since(since):
    with _log_guard:
        moves = {}
        for seq, slug, position in _log:
            if seq > since:
                moves.setdefault(slug, []).append(position)
        return moves


def _apply(positions, chapter):
    for position in positions:
        if chapter >= position:
            chapter += 1
    return chapter


def translate(slug, chapter, since):
    """进门时刻的章号 → 此刻的章号：依次套用 since 之后提交的该书插章。"""
    return _apply(_moves_since(since).get(slug, []), chapter)


def recover_all():
    """进程启动、对外接流量前：持独占门跑插章事务恢复。"""
    GATE.acquire_exclusive(None)
    try:
        return journal.recover_all()
    finally:
        GATE.release_exclusive()


def reply_503(handler, message):
    """回 503 并关连接；先读掉请求体，连接上不留半截。"""
    try:
        handler.body(64 * 1024 * 1024)
    except (app.PayloadTooLarge, app.BadRequest, OSError):
        pass
    body = json.dumps({"error": message}).encode()
    handler.send_response(503)
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    handler.send_header("Retry-After", "2")
    handler.send_header("Connection", "close")
    handler._security_headers()
    handler.send_header("Content-Length", str(len(body)))
    handler.end_headers()
    handler.wfile.write(body)
    handler.close_connection = True


def _stuck(handler, path):
    """恢复失败挂着的书：URL 路径段或查询值带它的请求 503。"""
    stuck = journal.stuck_slugs()
    if not stuck:
        return False
    words = set(path.split("/"))
    words.update(unquote(part.partition("=")[2]) for part in urlparse(handler.path).query.split("&"))
    if not stuck & words and _progress_slug(handler, path) not in stuck:
        return False
    reply_503(handler, "book is held by an unfinished chapter insert")
    return True


def _remap(handler, path):
    """进门以后有插章提交：把请求里的章号换算到此刻的编号（URL 或 progress 请求体）。"""
    moves = _moves_since(_local.entry)
    if not moves:
        return
    for route in CHAPTER_ROUTES:
        m = route.match(path)
        if m and m.group("slug") in moves:
            chapter = _apply(moves[m.group("slug")], int(m.group("ch")))
            query = urlparse(handler.path).query
            new_path = path[:m.start("ch")] + str(chapter) + path[m.end("ch"):]
            handler.path = quote(new_path) + (f"?{query}" if query else "")
            return
    if handler.command == "POST" and path == PROGRESS_PATH:
        _remap_progress(handler, moves)


def _progress_body(handler):
    """读出 POST /api/progress 的请求体并换成可重读的 BytesIO（路由稍后照常读）；读不了返回 None。"""
    if handler._gate_rfile is not None:
        return handler._gate_raw
    try:
        length = int(handler.headers.get("Content-Length") or 0)
    except ValueError:
        return None
    if not 0 < length <= PROGRESS_LIMIT:
        return None
    raw = handler.rfile.read(length)
    handler._gate_rfile, handler._gate_raw = handler.rfile, raw
    _set_progress_body(handler, raw)
    return raw


def _set_progress_body(handler, raw):
    handler._gate_raw, handler.rfile = raw, io.BytesIO(raw)
    del handler.headers["Content-Length"]
    handler.headers["Content-Length"] = str(len(raw))


def _progress_json(handler):
    raw = _progress_body(handler)
    try:
        data = json.loads(raw) if raw else None
    except ValueError:
        data = None
    return data if isinstance(data, dict) else None


def _progress_slug(handler, path):
    """POST /api/progress 的 slug 在请求体里：恢复失败挂着的书，进度也不许写（章节映射此时不可信）。"""
    if handler.command != "POST" or path != PROGRESS_PATH:
        return None
    data = _progress_json(handler)
    slug = data.get("slug") if data else None
    return slug if isinstance(slug, str) else None


def _remap_progress(handler, moves):
    data = _progress_json(handler)
    if data and isinstance(data.get("slug"), str) and data["slug"] in moves:
        chapter = data.get("ch")
        if isinstance(chapter, int) and not isinstance(chapter, bool) and chapter >= 0:
            data["ch"] = _apply(moves[data["slug"]], chapter)
            _set_progress_body(handler, json.dumps(data, ensure_ascii=False).encode("utf-8"))


class GateMixin:
    """放在 app.Handler 基类最前面：进门记代际 → 卡住的书 503 → 拿共享门 → 换算章号；处理完放门。"""

    _gate_held = None  # 本请求拿到共享门的那把门对象；None = 没拿门
    _gate_rfile = None
    _gate_raw = None

    def parse_request(self):
        self._gate_held, self._gate_rfile, self._gate_raw = None, None, None
        if not super().parse_request():
            return False
        _local.entry = current_seq()
        path = unquote(urlparse(self.path).path)
        if _stuck(self, path):
            return False
        if path.startswith(STATIC_PREFIX) or INSERT_ROUTE.match(path):
            return True
        gate = GATE  # 只读一次全局：拿门和放门必须是同一把
        if not gate.acquire_shared(SHARED_TIMEOUT):
            reply_503(self, "chapter insert in progress, retry shortly")
            return False
        self._gate_held = gate
        _remap(self, path)
        return True

    def handle_one_request(self):
        try:
            super().handle_one_request()
        finally:
            _local.entry = None
            if self._gate_rfile is not None:  # progress 请求体换算时借用过 rfile，还回去给 keep-alive 下一条
                self.rfile, self._gate_rfile = self._gate_rfile, None
            held, self._gate_held = self._gate_held, None
            if held is not None:
                held.release_shared()
