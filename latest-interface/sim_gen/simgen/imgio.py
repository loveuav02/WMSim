# -*- coding: utf-8 -*-
"""
imgio.py —— 极简 PNG 写出（只用标准库 zlib，不依赖 matplotlib/PIL）
================================================================
生成"中间特征图"（RD图、时频图、梅尔图、深度/边缘图）时需要写 PNG。
为了不引入大依赖，这里用 zlib + struct 手写最简 PNG 编码器：
只支持 8bit 灰度(L) 和 8bit 真彩(RGB)，足以满足特征图需求。
"""

from __future__ import annotations

import struct
import zlib
from typing import Union

import numpy as np

_PNG_SIG = b"\x89PNG\r\n\x1a\n"


def _chunk(tag: bytes, data: bytes) -> bytes:
    return (struct.pack(">I", len(data)) + tag + data
            + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))


def _write(path: str, width: int, height: int, color_type: int, raw: bytes) -> None:
    ihdr = struct.pack(">IIBBBBB", width, height, 8, color_type, 0, 0, 0)
    idat = zlib.compress(raw, 6)
    with open(path, "wb") as f:
        f.write(_PNG_SIG)
        f.write(_chunk(b"IHDR", ihdr))
        f.write(_chunk(b"IDAT", idat))
        f.write(_chunk(b"IEND", b""))


def _to_u8(arr: np.ndarray) -> np.ndarray:
    a = np.asarray(arr, dtype=float)
    lo, hi = float(np.min(a)), float(np.max(a))
    if hi - lo < 1e-9:
        return np.zeros(a.shape, dtype=np.uint8)
    return np.clip((a - lo) / (hi - lo) * 255.0, 0, 255).astype(np.uint8)


def write_png_gray(path: str, arr2d: np.ndarray) -> str:
    """写灰度 PNG。arr2d 会自动归一化到 0~255。"""
    g = _to_u8(arr2d)
    h, w = g.shape
    raw = b"".join(b"\x00" + g[y].tobytes() for y in range(h))
    _write(path, w, h, 0, raw)
    return path


def write_png_rgb(path: str, arr3d: np.ndarray) -> str:
    """写真彩 PNG。arr3d 形状 (H,W,3)，会按全图归一化。"""
    a = np.asarray(arr3d, dtype=float)
    if a.ndim != 3 or a.shape[2] not in (3, 4):
        raise ValueError("RGB 图像需为 (H,W,3)")
    rgb = _to_u8(a[:, :, :3])
    h, w, _ = rgb.shape
    raw = b"".join(b"\x00" + rgb[y].tobytes() for y in range(h))
    _write(path, w, h, 2, raw)
    return path


def write_png_colormap(path: str, arr2d: np.ndarray, cmap: str = "jet") -> str:
    """灰度图 -> 彩色伪彩图（jet / gray）。用于 RD 图、时频图更直观。"""
    g = _to_u8(arr2d).astype(float) / 255.0
    if cmap == "gray":
        rgb = np.stack([g, g, g], axis=-1)
    else:  # jet 近似
        r = np.clip(1.5 - np.abs(4.0 * g - 3.0), 0, 1)
        gg = np.clip(1.5 - np.abs(4.0 * g - 2.0), 0, 1)
        b = np.clip(1.5 - np.abs(4.0 * g - 1.0), 0, 1)
        rgb = np.stack([r, gg, b], axis=-1)
    return write_png_rgb(path, rgb * 255.0)


# ---------- 特征图生成（供各模态"中间特征"输出用）----------

def synth_rd_map(n_range: int = 256, n_doppler: int = 128,
                 peaks=(()),
                 noise_db: float = -40.0, seed: int = 0) -> np.ndarray:
    """合成距离-多普勒(RD)图。peaks: [(range_idx, doppler_idx, amp_db), ...]"""
    rng = np.random.default_rng(seed)
    img = rng.normal(noise_db, 3.0, size=(n_doppler, n_range))
    for (ri, di, amp) in peaks:
        rr, dd = int(ri), int(di)
        yy, xx = np.mgrid[0:n_doppler, 0:n_range]
        img = np.maximum(img, amp - 0.02 * ((xx - rr) ** 2 + (yy - dd) ** 2))
    return img


def synth_time_freq(n_freq: int = 128, n_time: int = 256,
                    freq_line=None, seed: int = 0) -> np.ndarray:
    """合成时频图（被动雷达 LFM 呈斜线）。"""
    rng = np.random.default_rng(seed)
    img = rng.normal(-35.0, 3.0, size=(n_freq, n_time))
    if freq_line is None:
        freq_line = np.linspace(20, 100, n_time)
    for x, fy in enumerate(np.asarray(freq_line)):
        y = int(round(float(fy)))
        y = max(0, min(n_freq - 1, y))
        img[max(0, y - 2):y + 3, x] += 45.0
    return img


def synth_mel(n_mel: int = 64, n_time: int = 200,
              f0: float = 120.0, seed: int = 0) -> np.ndarray:
    """合成梅尔谱（旋翼谐波簇）。"""
    rng = np.random.default_rng(seed)
    img = rng.normal(-40.0, 2.0, size=(n_mel, n_time))
    for h in range(1, 8):
        band = int(max(1, h * n_mel * 0.06))
        y = min(n_mel - 1, int(h * 3))
        mod = 1.0 + 0.3 * np.sin(np.linspace(0, 12 * np.pi, n_time) * h / 3)
        img[y:y + band, :] += (30.0 / h) * mod
    return img


def synth_depth(h: int = 240, w: int = 320, seed: int = 0) -> np.ndarray:
    """合成深度图（地平面 + 目标块）。"""
    rng = np.random.default_rng(seed)
    yy = np.linspace(0, 1, h)[:, None]
    img = 1.0 - yy + 0.05 * rng.normal(0, 1, size=(h, w))
    return np.clip(img, 0, 1)


def synth_edge(h: int = 240, w: int = 320, seed: int = 0) -> np.ndarray:
    rng = np.random.default_rng(seed)
    base = np.zeros((h, w))
    base[h // 3:2 * h // 3, w // 3:2 * w // 3] = 1.0
    return np.clip(base + 0.1 * rng.normal(0, 1, size=(h, w)), 0, 1)
