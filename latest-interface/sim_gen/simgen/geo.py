# -*- coding: utf-8 -*-
"""
geo.py —— 地理坐标转换工具
================================================================
这一层是所有传感器/目标数据的地基：UE(AirSim) 内部用 NED 米制坐标，
而对外接口（拓尔思 JSON）一律用 经纬高（WGS84）。两套坐标必须严格互转，
否则融合系统那边对不上。

坐标系约定
----------
WGS84   : (lon 经度°, lat 纬度°, alt 椭球高 m)
ECEF    : 地心地固直角坐标 (X, Y, Z) m
ENU     : 以场景原点为心的 东-北-天 局部坐标 (e, n, u) m
NED     : AirSim/UE 使用的 北-东-地 局部坐标 (x=n, y=e, z=d) m
          x 向北、y 向东、z 向下（所以高度 = -z）

实现方式：WGS84 <-> ECEF 用标准大地公式（精确），
ECEF <-> ENU/NED 用原点处的基向量旋转（精确），
不使用"等距圆柱"近似，因此 100km 量级也不会有明显偏差。
"""

from __future__ import annotations

import math
from typing import Tuple

import numpy as np

# ---- WGS84 椭球参数 ----
WGS84_A = 6378137.0                      # 长半轴 (m)
WGS84_F = 1.0 / 298.257223563            # 扁率
WGS84_B = WGS84_A * (1.0 - WGS84_F)      # 短半轴 (m)
WGS84_E2 = WGS84_F * (2.0 - WGS84_F)     # 第一偏心率平方


def geodetic_to_ecef(lon_deg: float, lat_deg: float, alt_m: float) -> np.ndarray:
    """经纬高(WGS84) -> ECEF。"""
    lon = math.radians(lon_deg)
    lat = math.radians(lat_deg)
    sin_lat, cos_lat = math.sin(lat), math.cos(lat)
    sin_lon, cos_lon = math.sin(lon), math.cos(lon)
    n = WGS84_A / math.sqrt(1.0 - WGS84_E2 * sin_lat * sin_lat)   # 卯酉圈曲率半径
    x = (n + alt_m) * cos_lat * cos_lon
    y = (n + alt_m) * cos_lat * sin_lon
    z = (n * (1.0 - WGS84_E2) + alt_m) * sin_lat
    return np.array([x, y, z], dtype=float)


def ecef_to_geodetic(x: float, y: float, z: float,
                     max_iter: int = 8, tol: float = 1e-9) -> Tuple[float, float, float]:
    """ECEF -> 经纬高(WGS84)。Bowring 迭代法，收敛快。"""
    lon = math.atan2(y, x)
    p = math.hypot(x, y)
    if p < 1e-9:                      # 极点附近
        lat = math.copysign(math.pi / 2.0, z)
        alt = abs(z) - WGS84_B
        return math.degrees(lon), math.degrees(lat), alt

    lat = math.atan2(z, p * (1.0 - WGS84_E2))
    for _ in range(max_iter):
        sin_lat = math.sin(lat)
        n = WGS84_A / math.sqrt(1.0 - WGS84_E2 * sin_lat * sin_lat)
        alt = p / math.cos(lat) - n
        new_lat = math.atan2(z, p * (1.0 - WGS84_E2 * n / (n + alt)))
        if abs(new_lat - lat) < tol:
            lat = new_lat
            break
        lat = new_lat
    sin_lat = math.sin(lat)
    n = WGS84_A / math.sqrt(1.0 - WGS84_E2 * sin_lat * sin_lat)
    alt = p / math.cos(lat) - n
    return math.degrees(lon), math.degrees(lat), alt


class LocalFrame:
    """以某点(lon0,lat0,alt0)为原点的局部切平面坐标系。

    场景里所有传感器/目标都放在同一个 LocalFrame 下（原点一般取
    UE 的 OriginGeopoint），这样 AirSim 的 NED 坐标和经纬高就能一一对应。
    """

    def __init__(self, lon0: float, lat0: float, alt0: float):
        self.lon0 = float(lon0)
        self.lat0 = float(lat0)
        self.alt0 = float(alt0)
        self.ecef0 = geodetic_to_ecef(lon0, lat0, alt0)

        lon = math.radians(lon0)
        lat = math.radians(lat0)
        slat, clat = math.sin(lat), math.cos(lat)
        slon, clon = math.sin(lon), math.cos(lon)
        # 行向量 = ENU 三个基向量在 ECEF 中的表示
        self._R_ecef2enu = np.array([
            [-slon,          clon,        0.0],
            [-slat * clon,  -slat * slon, clat],
            [clat * clon,    clat * slon, slat],
        ], dtype=float)
        self._R_enu2ecef = self._R_ecef2enu.T

    # ---- 经纬高 <-> NED ----
    def geodetic_to_ned(self, lon: float, lat: float, alt: float) -> np.ndarray:
        """经纬高 -> NED 米制 (x北, y东, z地)。"""
        enu = self._R_ecef2enu @ (geodetic_to_ecef(lon, lat, alt) - self.ecef0)
        return np.array([enu[1], enu[0], -enu[2]], dtype=float)   # ENU -> NED

    def ned_to_geodetic(self, x: float, y: float, z: float) -> Tuple[float, float, float]:
        """NED 米制 -> 经纬高。"""
        enu = np.array([y, x, -z], dtype=float)                    # NED -> ENU
        ecef = self.ecef0 + self._R_enu2ecef @ enu
        return ecef_to_geodetic(ecef[0], ecef[1], ecef[2])

    def geodetic_to_enu(self, lon: float, lat: float, alt: float) -> np.ndarray:
        enu = self._R_ecef2enu @ (geodetic_to_ecef(lon, lat, alt) - self.ecef0)
        return enu

    def enu_to_geodetic(self, e: float, n: float, u: float) -> Tuple[float, float, float]:
        ecef = self.ecef0 + self._R_enu2ecef @ np.array([e, n, u], dtype=float)
        return ecef_to_geodetic(ecef[0], ecef[1], ecef[2])


# ============================ 常用小工具 ============================

def parse_lonlat_string(s: str) -> Tuple[float, float, float]:
    """解析接口里的 "lon,lat,alt" 字符串。"""
    parts = [p.strip() for p in str(s).split(",")]
    if len(parts) < 2:
        raise ValueError(f"位置字符串格式错误: {s!r}，应为 '经度,纬度[,高度]'")
    lon, lat = float(parts[0]), float(parts[1])
    alt = float(parts[2]) if len(parts) > 2 else 0.0
    return lon, lat, alt


def format_lonlat_string(lon: float, lat: float, alt: float = None,
                         ndigits: int = 10) -> str:
    """把经纬高格式化成接口里的 "lon,lat,alt" 字符串。"""
    if alt is None:
        return f"{lon:.{ndigits}f},{lat:.{ndigits}f}"
    return f"{lon:.{ndigits}f},{lat:.{ndigits}f},{alt:.1f}"


def enu_to_az_el(enu: np.ndarray) -> Tuple[float, float, float]:
    """ENU 向量 -> (方位角az°, 俯仰角el°, 斜距m)。

    方位角：正北为 0°，顺时针（东=90°）。俯仰角：水平为 0°，向上为正。
    """
    e, n, u = float(enu[0]), float(enu[1]), float(enu[2])
    rng = math.sqrt(e * e + n * n + u * u)
    az = math.degrees(math.atan2(e, n)) % 360.0
    hor = math.hypot(e, n)
    el = math.degrees(math.atan2(u, hor))
    return az, el, rng


def az_el_to_enu(az_deg: float, el_deg: float, rng: float) -> np.ndarray:
    """(方位角az°, 俯仰角el°, 斜距m) -> ENU 向量。"""
    az = math.radians(az_deg)
    el = math.radians(el_deg)
    hor = rng * math.cos(el)
    return np.array([hor * math.sin(az), hor * math.cos(az), rng * math.sin(el)], dtype=float)


def enu_to_ned(enu: np.ndarray) -> np.ndarray:
    return np.array([enu[1], enu[0], -enu[2]], dtype=float)


def ned_to_enu(ned: np.ndarray) -> np.ndarray:
    return np.array([ned[1], ned[0], -ned[2]], dtype=float)
