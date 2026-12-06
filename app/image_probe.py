"""正文插图：只信文件头，读出图片类型与宽高（不引第三方库）。

- png：签名后第一个块必须是 IHDR，宽高在其中；
- jpeg：从 SOI 后逐段扫，读第一个 SOF 段的宽高；扫描数据（SOS）或 EOI 前没见到 SOF 算坏图；
- webp：RIFF/WEBP 后第一个块认 VP8（有损）/ VP8L（无损）/ VP8X（扩展）三种。
截断、魔数不符、读不出宽高一律 ValueError；gif 等其它格式不收（沿用横幅的嗅探口径）。
本模块是纯函数，不 import app；tools/epub_import.py 也用它判断抽出来的图服务端收不收。
"""
import struct

PNG_SIG = b"\x89PNG\r\n\x1a\n"
# SOF0-3、5-7、9-11、13-15（C4=DHT、C8=JPG 扩展、CC=DAC 不是帧头）
JPEG_SOF = {0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF}
JPEG_NO_LENGTH = {0x01, 0xD8} | set(range(0xD0, 0xD8))  # TEM、SOI、RST0-7 没有段长


def probe(raw):
    """→ (ext, w, h)，ext ∈ png / jpg / webp。"""
    if raw[:8] == PNG_SIG:
        return ("png", *_png(raw))
    if raw[:3] == b"\xff\xd8\xff":
        return ("jpg", *_jpeg(raw))
    if raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
        return ("webp", *_webp(raw))
    raise ValueError("image not png/jpg/webp")


def _png(raw):
    if len(raw) < 24 or raw[12:16] != b"IHDR":
        raise ValueError("bad png header")
    return struct.unpack(">II", raw[16:24])


def _jpeg(raw):
    i, n = 2, len(raw)
    while i < n:
        if raw[i] != 0xFF:
            raise ValueError("bad jpeg marker")
        while i < n and raw[i] == 0xFF:  # 段间填充字节
            i += 1
        if i >= n:
            break
        marker = raw[i]
        i += 1
        if marker in JPEG_NO_LENGTH:
            continue
        if marker in (0xD9, 0xDA) or i + 2 > n:  # EOI / SOS：帧头之前就结束了
            break
        seg_len = struct.unpack(">H", raw[i:i + 2])[0]
        if seg_len < 2:
            raise ValueError("bad jpeg segment")
        if marker in JPEG_SOF:
            if seg_len < 7 or i + 7 > n:
                break
            height, width = struct.unpack(">HH", raw[i + 3:i + 7])  # 段长(2) 精度(1) 高(2) 宽(2)
            return width, height
        i += seg_len
    raise ValueError("jpeg without SOF")


def _webp(raw):
    kind = raw[12:16]
    if kind == b"VP8 ":
        # 帧标签 3 字节 + 起始码 9D 01 2A，随后宽高各 14 位（高 2 位是缩放）
        if len(raw) < 30 or raw[23:26] != b"\x9d\x01\x2a":
            raise ValueError("bad webp vp8 header")
        width, height = struct.unpack("<HH", raw[26:30])
        return width & 0x3FFF, height & 0x3FFF
    if kind == b"VP8L":
        if len(raw) < 25 or raw[20] != 0x2F:
            raise ValueError("bad webp vp8l header")
        bits = int.from_bytes(raw[21:25], "little")
        return (bits & 0x3FFF) + 1, ((bits >> 14) & 0x3FFF) + 1
    if kind == b"VP8X":
        if len(raw) < 30:
            raise ValueError("bad webp vp8x header")
        return int.from_bytes(raw[24:27], "little") + 1, int.from_bytes(raw[27:30], "little") + 1
    raise ValueError("unknown webp chunk")
