"""站点外观配置：站名、顶栏右上角可选的「返回」链接、纸书模式可选的自定义翻页音效。

config.json 里三个可选键：

    "site_name": "读书角",
    "home_link": {"label": "回首页", "url": "https://example.com/"},
    "flip_sound_url": "/v2/assets/my-flip.mp3"

- site_name：页面标题、顶栏、书架页眉、登录页统一取它；不配用 DEFAULT_SITE_NAME。
- home_link：不配（或 null）就不显示返回按钮。url 只允许 http/https 绝对地址，或以单个 / 开头的
  同源相对路径（不许 //host 这种协议相对写法、反斜杠、空白和控制字符）。前端渲染时再校验一次，
  并且只用 textContent / setAttribute 落 DOM，不拼 HTML。
- flip_sound_url：不配就用 WebAudio 现场合成的翻页声（不带任何音频文件）。配了就播这个文件；
  只收以单个 / 开头的本站路径（页面 CSP 是 default-src 'self'，外站地址本来也取不到），
  例如把自己的音效放进 app/web/assets/ 后写 "/v2/assets/<文件名>"。载入失败前端回落到合成声。

这些都是公开信息，经 /api/members 的 site 段下发前端。
"""
from urllib.parse import urlsplit

DEFAULT_SITE_NAME = "读书角"
NAME_MAX = 40
LABEL_MAX = 20
URL_MAX = 2048


class SiteConfigError(ValueError):
    """站点配置不合法；消息是给人看的中文，app.py 打印后拒绝启动。"""


def _text(value, limit, where):
    if not isinstance(value, str) or not value.strip():
        raise SiteConfigError(f"{where} 必须是非空字符串")
    value = value.strip()
    if len(value) > limit:
        raise SiteConfigError(f"{where} 不能超过 {limit} 个字")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
        raise SiteConfigError(f"{where} 不能含控制字符")
    return value


def safe_url(url):
    """http/https 绝对地址或同源相对路径 → 原样返回；否则 None。"""
    if not isinstance(url, str) or not url or len(url) > URL_MAX:
        return None
    if any(ord(ch) <= 32 or ord(ch) == 127 for ch in url) or "\\" in url:
        return None
    if url.startswith("/"):
        return None if url.startswith("//") else url
    try:
        parts = urlsplit(url)
    except ValueError:
        return None
    if parts.scheme.lower() not in ("http", "https") or not parts.netloc:
        return None
    return url


class Site:
    def __init__(self, name, home_link, flip_sound_url=None):
        self.name = name
        self.home_link = home_link
        self.flip_sound_url = flip_sound_url

    def public_dict(self):
        return {"name": self.name, "home_link": dict(self.home_link) if self.home_link else None,
                "flip_sound_url": self.flip_sound_url}


def parse(cfg):
    """整份 config.json（dict）→ Site；不合法抛 SiteConfigError。"""
    raw_name = cfg.get("site_name")
    name = DEFAULT_SITE_NAME if raw_name is None else _text(raw_name, NAME_MAX, "site_name")
    raw_sound = cfg.get("flip_sound_url")
    flip_sound_url = None
    if raw_sound not in (None, ""):
        flip_sound_url = safe_url(raw_sound)
        if flip_sound_url is None or not flip_sound_url.startswith("/"):
            raise SiteConfigError("flip_sound_url 只能是以 / 开头的本站路径，例如 /v2/assets/my-flip.mp3")
    raw_link = cfg.get("home_link")
    if raw_link is None:
        return Site(name, None, flip_sound_url)
    if not isinstance(raw_link, dict) or set(raw_link) != {"label", "url"}:
        raise SiteConfigError("home_link 必须是 {\"label\": ..., \"url\": ...}，或者不配")
    label = _text(raw_link["label"], LABEL_MAX, "home_link.label")
    url = safe_url(raw_link["url"])
    if url is None:
        raise SiteConfigError("home_link.url 只能是 http/https 地址，或以 / 开头的本站路径")
    return Site(name, {"label": label, "url": url}, flip_sound_url)
