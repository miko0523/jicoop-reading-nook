#!/usr/bin/env python3
"""生成纸书模式使用的两张无缝平铺纸纹图。

仅依赖 Python 标准库，运行后会在当前工作目录生成：
- paper-day-grain.png   （384×384，日间半透明暖纸纹叠加层）
- paper-night-grain.png （384×384，夜间 #322D27 暖暗纸底纹）

两张图均采用固定随机种子，纯程序化生成（多层可平铺 Value Noise + 纸浆纤维），
不依赖外部素材，输出与仓库随附原图逐字节一致。
"""

import math
import os
import random
import struct
import zlib

TILE_SIZE = 384
DAY_SEED = 20261204
NIGHT_SEED = 20261206


def write_png_rgba(path, width, height, rows_bytes):
    """使用标准库手写 8-bit RGBA PNG 文件。"""

    def make_chunk(tag, data):
        crc = zlib.crc32(tag + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)

    raw = b"".join(b"\x00" + row for row in rows_bytes)
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    png = (
        b"\x89PNG\r\n\x1a\n"
        + make_chunk(b"IHDR", ihdr)
        + make_chunk(b"IDAT", zlib.compress(raw, 9))
        + make_chunk(b"IEND", b"")
    )
    with open(path, "wb") as fh:
        fh.write(png)


def tileable_value_noise(size, grid, seed):
    """生成四边无缝循环的二维平滑 Value Noise。"""
    rng = random.Random(seed)
    lattice = [[rng.random() for _ in range(grid)] for _ in range(grid)]
    out = [[0.0] * size for _ in range(size)]
    scale = grid / float(size)

    for y in range(size):
        fy = y * scale
        y0 = int(fy) % grid
        y1 = (y0 + 1) % grid
        ty = fy - int(fy)
        sy = ty * ty * (3.0 - 2.0 * ty)
        row0 = lattice[y0]
        row1 = lattice[y1]
        out_row = out[y]
        for x in range(size):
            fx = x * scale
            x0 = int(fx) % grid
            x1 = (x0 + 1) % grid
            tx = fx - int(fx)
            sx = tx * tx * (3.0 - 2.0 * tx)
            a = row0[x0] * (1.0 - sx) + row0[x1] * sx
            b = row1[x0] * (1.0 - sx) + row1[x1] * sx
            out_row[x] = a * (1.0 - sy) + b * sy
    return out


def add_fibers(canvas, size, count, seed, min_len, max_len, strength, dark_prob=0.6):
    """在高度场上叠加环绕边界的细纸浆纤维。"""
    rng = random.Random(seed)
    for _ in range(count):
        x = rng.uniform(0, size)
        y = rng.uniform(0, size)
        # 纸浆纤维略带水平走向，同时保留自然随机倾角
        angle = rng.gauss(0.0, 0.55) if rng.random() < 0.55 else rng.uniform(0, math.pi)
        length = rng.uniform(min_len, max_len)
        dx = math.cos(angle)
        dy = math.sin(angle)
        sign = -1.0 if rng.random() < dark_prob else 0.75
        amp = strength * rng.uniform(0.5, 1.0)
        steps = max(4, int(length * 1.4))
        for i in range(steps):
            t = i / float(steps - 1)
            weight = math.sin(t * math.pi)  # 两端渐弱
            px = int((x + dx * t * length) % size)
            py = int((y + dy * t * length) % size)
            canvas[py][px] += sign * amp * weight


def build_height_field(size, seed, fine_amp, short_fiber, long_fiber):
    """合成低/中/高频纸浆起伏、细颗粒与两层纤维。"""
    n_low = tileable_value_noise(size, 6, seed + 1)
    n_mid = tileable_value_noise(size, 18, seed + 2)
    n_high = tileable_value_noise(size, 64, seed + 3)
    rng = random.Random(seed + 4)

    field = [[0.0] * size for _ in range(size)]
    for y in range(size):
        row = field[y]
        rl, rm, rh = n_low[y], n_mid[y], n_high[y]
        for x in range(size):
            fine = (rng.random() - 0.5) * fine_amp
            row[x] = (rl[x] - 0.5) * 0.42 + (rm[x] - 0.5) * 0.28 + (rh[x] - 0.5) * 0.24 + fine

    add_fibers(field, size, seed=seed + 10, **short_fiber)
    add_fibers(field, size, seed=seed + 20, **long_fiber)
    return field


def generate_day_grain(out_path):
    """生成日间半透明纸纹叠加层（适用于暖米色纸底）。"""
    field = build_height_field(
        TILE_SIZE,
        DAY_SEED,
        fine_amp=0.24,
        short_fiber=dict(count=360, min_len=4, max_len=14, strength=0.18, dark_prob=0.65),
        long_fiber=dict(count=80, min_len=12, max_len=26, strength=0.11, dark_prob=0.55),
    )
    rows = []
    for y in range(TILE_SIZE):
        buf = bytearray(TILE_SIZE * 4)
        row = field[y]
        for x in range(TILE_SIZE):
            v = row[x]
            if v < 0:
                # 暖褐纤维暗纹，低透明保持版面干净
                a = min(28, int(abs(v) * 42))
                r, g, b = 122, 106, 84
            else:
                # 柔和米白高光
                a = min(22, int(v * 34))
                r, g, b = 255, 252, 245
            idx = x * 4
            buf[idx] = r
            buf[idx + 1] = g
            buf[idx + 2] = b
            buf[idx + 3] = a
        rows.append(bytes(buf))

    write_png_rgba(out_path, TILE_SIZE, TILE_SIZE, rows)
    print(f"已生成 {out_path} ({os.path.getsize(out_path)} bytes)")


def generate_night_grain(out_path):
    """生成夜间暖暗纸底纹（基准底色 #322D27）。"""
    field = build_height_field(
        TILE_SIZE,
        NIGHT_SEED,
        fine_amp=0.22,
        short_fiber=dict(count=340, min_len=4, max_len=14, strength=0.17, dark_prob=0.6),
        long_fiber=dict(count=70, min_len=12, max_len=24, strength=0.10, dark_prob=0.6),
    )
    br, bg, bb = 50, 45, 39
    rows = []
    for y in range(TILE_SIZE):
        buf = bytearray(TILE_SIZE * 4)
        row = field[y]
        for x in range(TILE_SIZE):
            delta = row[x] * 10.5
            idx = x * 4
            buf[idx] = max(0, min(255, int(round(br + delta * 1.05))))
            buf[idx + 1] = max(0, min(255, int(round(bg + delta * 0.98))))
            buf[idx + 2] = max(0, min(255, int(round(bb + delta * 0.88))))
            buf[idx + 3] = 255
        rows.append(bytes(buf))

    write_png_rgba(out_path, TILE_SIZE, TILE_SIZE, rows)
    print(f"已生成 {out_path} ({os.path.getsize(out_path)} bytes)")


def main():
    generate_day_grain("paper-day-grain.png")
    generate_night_grain("paper-night-grain.png")


if __name__ == "__main__":
    main()
