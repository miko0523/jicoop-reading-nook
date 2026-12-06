"""读书角新前端的静态文件路由：把 `/v2/...` 映射到同目录 `web/`。

只负责读文件、判类型、发安全头；登录/公网分闸仍由 app.py 的 do_GET 在调用前完成
（本模块挂在 `self.authed()` 之后，和旧 `/` 同一道闸）。不读任何数据文件。
.html 文件里的 __SITE_NAME__ 占位符在发送时替换成站名（HTML 转义后）。
"""
import html
import os

WEB_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web")
PREFIX = "/v2/"

# 章节媒体写在数据目录 DATA_DIR/media/（加固部署下代码目录只读）；读取在 /v2/covers/... 同一 URL 上先查
# 数据目录、查不到再回落 web/covers 旧件，前端无感。MEDIA_DIR 由 app.py 启动时按
# DATA_DIR 赋值（本模块不 import app，防环）；测试可直接重绑。
MEDIA_DIR = None
# 站名：app.py 启动时按配置赋值；发送 .html 时替换 __SITE_NAME__
SITE_NAME = "读书角"

MIME = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".webp": "image/webp",
    ".ico": "image/x-icon",
    ".ttf": "font/ttf",
    ".woff": "font/woff",
    ".woff2": "font/woff2",
    # 章节语音：mp3/m4a 为主（iPhone Safari 全兼容），ogg 兼容旧 TTS 产物
    ".mp3": "audio/mpeg",
    ".m4a": "audio/mp4",
    ".ogg": "audio/ogg",
}
MEDIA = {".mp3", ".m4a", ".ogg"}
# 字体文件大且不变，允许浏览器缓存一周；html 每次取最新；css/js 短缓存
CACHE = {".ttf": "public, max-age=604800", ".woff": "public, max-age=604800",
         ".woff2": "public, max-age=604800", ".html": "no-store"}
CSP = ("default-src 'self'; img-src 'self' data:; "
       "style-src 'self' 'unsafe-inline'; script-src 'self'; font-src 'self'")


def resolve(path):
    """URL 路径 → 绝对文件路径；不在前缀下、逃逸或不存在 → None。

    covers/ 子树（章节媒体）先查数据目录 MEDIA_DIR，查不到回落 web/ 旧件；
    两个根都做 realpath 容器校验。
    """
    if not path.startswith(PREFIX):
        return None
    rel = path[len(PREFIX):] or "index.html"
    if rel.endswith("/"):
        rel += "index.html"
    if MEDIA_DIR and rel.startswith("covers/"):
        mbase = os.path.realpath(MEDIA_DIR)
        mtarget = os.path.realpath(os.path.join(mbase, rel[len("covers/"):]))
        if os.path.commonpath([mbase, mtarget]) == mbase and os.path.isfile(mtarget):
            return mtarget
    base = os.path.realpath(WEB_DIR)
    target = os.path.realpath(os.path.join(base, rel))
    if os.path.commonpath([base, target]) != base:
        return None
    if not os.path.isfile(target):
        return None
    return target


def serve(handler, path):
    """命中 /v2/ 就发文件并返回 True；不命中返回 False 交回给 app.py 继续路由。"""
    if not path.startswith(PREFIX):
        return False
    target = resolve(path)
    if target is None:
        handler.send_json({"error": "not found"}, 404)
        return True
    ext = os.path.splitext(target)[1].lower()
    ctype = MIME.get(ext)
    if ctype is None:
        handler.send_json({"error": "not found"}, 404)
        return True
    with open(target, "rb") as f:
        data = f.read()
    if ext == ".html":
        data = data.replace(b"__SITE_NAME__", html.escape(SITE_NAME).encode("utf-8"))
    # 音频要支持 Range（iPhone Safari 播放和拖进度都靠 206 分段取）
    status, extra = 200, {}
    rng = handler.headers.get("Range", "") if ext in MEDIA else ""
    if rng:
        part = _byte_range(rng, len(data))
        if part is None:
            handler.send_response(416)
            handler.send_header("Content-Range", f"bytes */{len(data)}")
            handler.send_header("Content-Length", "0")
            handler.end_headers()
            return True
        start, end = part
        extra["Content-Range"] = f"bytes {start}-{end}/{len(data)}"
        data = data[start:end + 1]
        status = 206
    handler.send_response(status)
    if ext in MEDIA:
        handler.send_header("Accept-Ranges", "bytes")
    for k, v in extra.items():
        handler.send_header(k, v)
    handler.send_header("Content-Type", ctype)
    handler.send_header("X-Content-Type-Options", "nosniff")
    handler.send_header("X-Frame-Options", "DENY")
    handler.send_header("Referrer-Policy", "no-referrer")
    handler.send_header("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
    handler.send_header("Content-Security-Policy", CSP)
    handler.send_header("Cache-Control", CACHE.get(ext, "no-cache"))
    handler.send_header("Content-Length", str(len(data)))
    handler.end_headers()
    handler.wfile.write(data)
    return True


def _byte_range(header, size):
    """解析单段 `bytes=a-b` / `bytes=a-` / `bytes=-n`；不合法或越界返回 None。"""
    if not header.startswith("bytes=") or "," in header or size <= 0:
        return None
    a, _, b = header[6:].strip().partition("-")
    try:
        if a == "":
            n = int(b)
            if n <= 0:
                return None
            return max(0, size - n), size - 1
        start = int(a)
        end = int(b) if b else size - 1
    except ValueError:
        return None
    if start < 0 or start >= size or end < start:
        return None
    return start, min(end, size - 1)
