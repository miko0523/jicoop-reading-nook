"""作者给自己书的已上架章节传横幅图与语音，走接口落到前端既有静态约定；加正文插图。

产物位置（加固部署 ProtectSystem=strict 下代码目录只读，所以写数据目录）：
  DATA_DIR/media/<slug>/chapters/<N>.json
    {"banner": "banner.png"|null, "audio": [{"src","dur"}], "images": [{"after_p","src","w","h"}]（可选）}
  素材文件放同级 chapters/<N>/ 目录（插图在 chapters/<N>/img/NN.<ext>）；读取走 /v2/covers/<slug>/chapters/...
  同一 URL，web_static 先查数据目录再回落 web/covers 旧件。

规矩：
- 权限走 media_access.assert_media_access：原作者，或导入书 meta.media_editors
  里的 actor；别人的书、未列入的导入书、旧书一律拒。media editor 只管素材，不带来正文权限。
- 类型只信内容嗅探（magic bytes），不信扩展名：横幅/插图 png/jpg/webp，语音 mp3/m4a；
  插图宽高由服务端读文件头（image_probe），不信客户端。
- 文件名后端自己起（banner.<ext> / NN.<ext> / img/NN.<ext>），传入文件名整个忽略，防路径穿越。
- 上限：横幅 ≤10MB、语音单段 ≤20MB、单章语音 ≤50 段、插图单张 ≤5MB、单章插图 ≤40 张、
  插图宽高各 1..8000；单次请求解码后合计 ≤45MB（base64 后仍低于路由层 64MB body 上限）。
- 插图 after_p：图跟在第几段后面，按阅读页切段口径（para_split）数本章段落，只收整数 -1..段数-1
  （-1 = 章首）；布尔、-2、超尾一律拒。同锚多图按上传顺序。
- 三类素材三态（事务在 media_tx）：没传 = 原样保留（清单字段与文件都不动）；传了内容 = 只替换该类，
  旧件进 chapters/<N>/backup-<时间戳>/；remove_banner / clear_audio / clear_images = 只清该类（旧件同样进备份）。
  内容与对应的清除开关同传 → 400；空列表 audio: [] / images: [] 等同清该类。一次请求改几类是一个原子事务，
  任一步失败清单和所有旧文件逐字节回到请求前。
- 幂等键 media_key 复用 publish/revise 同款模式（同 key 重发返回首次结果，不重写）；
  key 命中时校验章号与操作指纹，跨章/跨操作复用抛 KeyConflict（路由层 409）。
  指纹只在请求涉及插图时才带 images/clear_images 两项，老请求重发的指纹与早先一致。
- 每次真变更记一条 chapter_media_updated 到 writing_events.json（不发通知，带插图张数）；
  事件 id 从 media_key 稳定派生、按 id 去重，replay 路径同样补记。
- 写入前对 media 落点（含 img/）做 islink+realpath 校验，软链一律拒（chapter_revision.assert_safe_write）。
"""
import base64
import binascii
import hashlib
import json
import os
import re
import time

import chapter_revision
import image_probe
import media_access
import media_tx
import para_split
import web_static

import app

KEY_RE = re.compile(r"[A-Za-z0-9._:-]{8,80}")
BANNER_LIMIT = 10 * 1024 * 1024       # 横幅单张 ≤10MB（解码后）
AUDIO_LIMIT = 20 * 1024 * 1024        # 语音单段 ≤20MB（解码后）
AUDIO_MAX_SEGMENTS = 50               # 单章语音 ≤50 段
IMAGE_LIMIT = 5 * 1024 * 1024         # 插图单张 ≤5MB（解码后）
IMAGES_MAX = 40                       # 单章插图 ≤40 张
IMAGE_DIM_MAX = 8000                  # 插图宽、高各 1..8000 像素
TOTAL_LIMIT = 45 * 1024 * 1024        # 单次请求解码后合计 ≤45MB
KINDS = (("banner", "remove_banner"), ("audio", "clear_audio"), ("images", "clear_images"))


def history_path(bdir):
    return os.path.join(bdir, "media_revisions.json")


def _media_root():
    """数据目录媒体根；web_static.MEDIA_DIR 未赋值时按 DATA_DIR 现算。"""
    return web_static.MEDIA_DIR or os.path.join(app.DATA_DIR, "media")


def _media_dir(slug):
    """media/<slug> 的绝对路径；slug 逃逸/穿越 → None。"""
    if not slug or not app.SLUG_RE.match(slug):
        return None
    base = os.path.realpath(_media_root())
    d = os.path.realpath(os.path.join(base, slug))
    if os.path.commonpath([base, d]) != base:
        return None
    return d


def _sniff_banner(raw):
    if raw[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    if raw[:3] == b"\xff\xd8\xff":
        return "jpg"
    if raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
        return "webp"
    raise ValueError("banner not a png/jpg/webp")


def _sniff_audio(raw):
    # MP3：ID3v2 头，或帧同步（前 11 bit 全 1）
    if raw[:3] == b"ID3" or (len(raw) >= 2 and raw[0] == 0xFF and raw[1] & 0xE0 == 0xE0):
        return "mp3"
    # M4A：ISO BMFF ftyp 盒，品牌限 M4A/M4B/通用 AAC-in-MP4 兼容品牌
    if raw[4:8] == b"ftyp" and raw[8:12] in (b"M4A ", b"M4B ", b"M4A", b"isom", b"mp41", b"mp42"):
        return "m4a"
    raise ValueError("audio not mp3/m4a")


def _decode_b64(value, limit):
    if not isinstance(value, str) or not value:
        raise ValueError("bad base64")
    try:
        raw = base64.b64decode(value, validate=True)
    except (binascii.Error, ValueError):
        raise ValueError("bad base64") from None
    if not raw or len(raw) > limit:
        raise ValueError("file too large")
    return raw


def _parse_banner(value):
    raw = _decode_b64(value, BANNER_LIMIT)
    return raw, _sniff_banner(raw)


def _parse_audio(value):
    if not isinstance(value, list) or len(value) > AUDIO_MAX_SEGMENTS:
        raise ValueError("bad audio list")
    segments = []
    for item in value:
        if not isinstance(item, dict):
            raise ValueError("bad audio segment")
        raw = _decode_b64(item.get("data"), AUDIO_LIMIT)
        ext = _sniff_audio(raw)
        dur = item.get("dur")
        if isinstance(dur, bool) or not isinstance(dur, (int, float)) or dur <= 0 or dur > 86400:
            raise ValueError("bad dur")
        segments.append((raw, ext, round(float(dur), 1)))
    return segments


def _parse_images(value):
    """→ [(raw, ext, w, h, after_p)]；after_p 只先挡类型与下界，上界进锁后按本章段数再验。"""
    if not isinstance(value, list) or len(value) > IMAGES_MAX:
        raise ValueError("bad images list")
    images = []
    for item in value:
        if not isinstance(item, dict):
            raise ValueError("bad image")
        after_p = item.get("after_p")
        if isinstance(after_p, bool) or not isinstance(after_p, int) or after_p < -1:
            raise ValueError("bad after_p")
        raw = _decode_b64(item.get("data"), IMAGE_LIMIT)
        ext, width, height = image_probe.probe(raw)
        if not (1 <= width <= IMAGE_DIM_MAX and 1 <= height <= IMAGE_DIM_MAX):
            raise ValueError("bad image size")
        images.append((raw, ext, width, height, after_p))
    return images


PARSERS = {"banner": _parse_banner, "audio": _parse_audio, "images": _parse_images}


def _parse_payload(data):
    """校验并解码请求体 → changes：{类别: 新内容 | None(清空)}；没出现的类别原样保留。"""
    if not isinstance(data, dict):
        raise ValueError("bad payload")
    changes = {}
    for field, flag in KINDS:
        given, cleared = data.get(field) is not None, data.get(flag) is True
        if given and cleared:
            raise ValueError(f"{flag} 与 {field} 不能同时给")
        if given:
            changes[field] = PARSERS[field](data[field]) or None  # 空列表 = 清空该类
        elif cleared:
            changes[field] = None
    if not changes:
        raise ValueError("nothing to do")
    total = len((changes.get("banner") or (b"",))[0])
    total += sum(len(item[0]) for kind in ("audio", "images") for item in changes.get(kind) or [])
    if total > TOTAL_LIMIT:
        raise ValueError("payload too large")
    return changes


def _sha(raw):
    return hashlib.sha256(raw).hexdigest()


def _fingerprint(changes):
    """幂等记录的操作指纹：同 key 但内容/操作不同 → 冲突，不冒充成功。

    前四项与原式逐字相同（老请求重发仍命中 replay）；涉及插图时才追加 images/clear_images。
    """
    banner, audio = changes.get("banner"), changes.get("audio")
    payload = {
        "banner": _sha(banner[0]) if banner else None,
        "audio": [_sha(raw) for raw, _, _ in audio or []],
        "remove_banner": "banner" in changes and banner is None,
        "clear_audio": "audio" in changes and audio is None,
    }
    if "images" in changes:
        payload["images"] = [[_sha(item[0]), item[4]] for item in changes["images"] or []]
        payload["clear_images"] = changes["images"] is None
    return _sha(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8"))


def _paragraph_count(bdir, idx):
    """本章正文按阅读页口径的段数（与 get_chapter 同款文本模式读，通用换行）。"""
    try:
        with open(os.path.join(bdir, "chapters", f"{idx:03d}.txt"), encoding="utf-8") as f:
            return len(para_split.split_paragraphs(f.read()))
    except (OSError, UnicodeDecodeError):
        raise LookupError("chapter text not readable") from None


def _media_event(slug, title, actor, idx, banner, audio_count, image_count, backup_name, media_key):
    event = {
        "id": chapter_revision.derive_event_id("chapter_media_updated", slug, idx, media_key),
        "kind": "chapter_media_updated",
        "book": slug,
        "title": title or "",
        "actor": actor,
        "chapter": idx + 1,
        "banner": banner,
        "audio": audio_count,
        "images": image_count,
        "backup": backup_name,
        "at": time.strftime("%Y-%m-%d %H:%M"),
    }
    return chapter_revision.append_event(event)


def set_chapter_media(slug, idx, actor, data):
    """作者（或导入书的 media editor）给第 idx 章（0 基）设置横幅/语音/插图；三类各管各的（见模块说明）。"""
    if actor not in app.WRITER_NAMES:
        raise ValueError("bad actor")
    media_key = app._clean_text(data.get("media_key") if isinstance(data, dict) else None,
                                80, required=True)
    if not KEY_RE.fullmatch(media_key):
        raise ValueError("bad media key")
    if isinstance(idx, bool) or not isinstance(idx, int) or idx < 0:
        raise ValueError("bad chapter")
    changes = _parse_payload(data)
    fingerprint = _fingerprint(changes)
    bdir = app.book_dir(slug)
    raw_dir = os.path.join(app.BOOKS_DIR, str(slug or ""))
    cdir = _media_dir(slug)
    if not bdir or not cdir or os.path.islink(raw_dir) or not os.path.isdir(bdir):
        raise LookupError("book not found")
    with app.lock_for(bdir):
        if os.path.islink(raw_dir):
            raise ValueError("unsafe target")
        meta = app.load_json(os.path.join(bdir, "meta.json"), None)
        if not isinstance(meta, dict) or not meta.get("chapters"):
            raise LookupError("book not found")
        if not 0 <= idx < len(meta["chapters"]):
            raise LookupError("chapter not found")
        media_access.assert_media_access(meta, actor)
        hpath = history_path(bdir)
        history = app.load_json(hpath, [])
        if not isinstance(history, list):
            history = []
        for record in history:
            if isinstance(record, dict) and record.get("key") == media_key:
                # 跨章/跨操作复用同 key：拒，不冒充成功（路由层 409）
                if record.get("chapter") != idx:
                    raise chapter_revision.KeyConflict("media key used for another chapter")
                if record.get("fingerprint") != fingerprint:
                    raise chapter_revision.KeyConflict("media key used for another operation")
                # replay 路径也补记事件（按 id 去重）：上次事件写漏了这里能补上
                _media_event(slug, meta.get("title"), actor, idx, record.get("banner"),
                             len(record.get("audio") or []), len(record.get("images") or []),
                             record.get("backup"), media_key)
                return {"ok": True, "replayed": True, "book": slug, "chapter": idx,
                        "banner": record.get("banner"), "audio": record.get("audio", []),
                        "images": record.get("images", []), "backup": record.get("backup")}
        if changes.get("images"):
            paras = _paragraph_count(bdir, idx)
            if any(item[4] > paras - 1 for item in changes["images"]):
                raise ValueError("after_p out of range")
        chapter_dir = os.path.join(cdir, "chapters", str(idx))
        # 软链越界闸：media/<slug>、chapters 子目录、章目录、清单文件、插图目录都验
        chapter_revision.assert_safe_write(
            _media_root(), cdir, os.path.dirname(chapter_dir), chapter_dir,
            os.path.join(cdir, "chapters", f"{idx}.json"), os.path.join(chapter_dir, media_tx.IMG_DIR))

        def commit(manifest, backup_name):
            # 幂等账在事务里落：写账失败同样整单回滚，media_key 不占位、可重试
            history.append({
                "key": media_key, "chapter": idx, "fingerprint": fingerprint,
                "banner": manifest["banner"], "audio": manifest["audio"],
                "images": manifest.get("images", []), "backup": backup_name, "actor": actor,
                "at": time.strftime("%Y-%m-%d %H:%M"),
            })
            app.save_json(hpath, history)

        manifest, backup_name = media_tx.apply(cdir, idx, changes, commit)
    images = manifest.get("images", [])
    _media_event(slug, meta.get("title"), actor, idx, manifest["banner"],
                 len(manifest["audio"]), len(images), backup_name, media_key)
    return {"ok": True, "replayed": False, "book": slug, "chapter": idx,
            "banner": manifest["banner"], "audio": manifest["audio"], "images": images,
            "backup": backup_name}


def dispatch_post(handler, path):
    """do_POST 的章节媒体分发；命中返回 True，不命中返回 False 交回主分发。"""
    m = re.match(r"^/api/writer/books/([^/]+)/chapters/(\d+)/media$", path)
    if not m:
        return False
    actor = handler._writer_actor()
    if not actor:
        handler.send_json({"error": "unauthorized"}, 401)
        return True
    try:
        data = json.loads(handler.body(64 * 1024 * 1024) or b"{}")
        handler.send_json(set_chapter_media(m.group(1), int(m.group(2)), actor, data))
    except app.PayloadTooLarge:
        handler.send_json({"error": "payload too large"}, 413)
    except (app.BadRequest, json.JSONDecodeError, ValueError, TypeError):
        handler.send_json({"error": "bad request"}, 400)
    except LookupError:
        handler.send_json({"error": "not found"}, 404)
    except chapter_revision.KeyConflict:
        # 幂等键跨章/跨操作复用：409，不冒充成功
        handler.send_json({"error": "key conflict"}, 409)
    except PermissionError as exc:
        handler.send_json(app.forbidden_body(exc), 403)
    return True
