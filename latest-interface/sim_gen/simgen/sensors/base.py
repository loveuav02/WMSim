# -*- coding: utf-8 -*-
"""
sensors/base.py —— 传感器基类
================================================================
所有模态共享的流程：

    目标真值状态(经纬高/速度)
        │
        ├─ 1. 可探测性判定：距离 ≤ range、落在视场内
        ├─ 2. 发现概率 Pd：随距离衰减，边缘概率低（可产生"漏检"）
        ├─ 3. 量测生成：在真值上叠加该模态特有的噪声与偏差
        └─ 4. 组装成接口 JSON（交给 messages.py）

老师的要求"不搞物理仿真，真值 + 加噪"在这里落地：
- 主动/被动/声学：直接对真值位置加噪声（主动雷达高度方向误差明显更大）
- 光学：真值几何投影到像素平面，再叠加像素噪声

子类只需实现 _pd() 和 _measure()，其余复用。
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

import numpy as np

from ..geo import LocalFrame, az_el_to_enu, enu_to_az_el, enu_to_ned, format_lonlat_string
from ..scene import SensorSpec


@dataclass
class TargetState:
    """某一时刻某目标的真值状态。"""
    target_id: int
    class_cn: str
    model: str
    lon: float
    lat: float
    alt: float
    enu: np.ndarray          # 相对场景原点的 ENU 位置 (m)
    enu_vel: np.ndarray      # ENU 速度 (m/s)
    enu_acc: np.ndarray      # ENU 加速度 (m/s^2)
    heading_az: float
    heading_el: float
    rcs_m2: float = 0.05
    emitter: Any = None
    acoustic: Any = None
    optical: Any = None
    threat: Any = None
    team: int = 0
    visible: bool = True     # 是否已起飞/在场景内


@dataclass
class Detection:
    """一次成功探测的通用描述（子类可扩展 extra）。"""
    target_id: int
    class_cn: str
    model: str
    range_m: float
    az_deg: float
    el_deg: float
    rel_enu: np.ndarray
    extra: Dict[str, Any] = field(default_factory=dict)


class SensorModel:
    """传感器基类。"""

    kind = "base"

    def __init__(self, spec: SensorSpec, frame: LocalFrame):
        self.spec = spec
        self.frame = frame
        # 传感器自身在场景原点坐标系下的 ENU 位置
        self.enu_pos = frame.geodetic_to_enu(*spec.position)

    # ---------- 子类需要实现的接口 ----------
    def _pd(self, rng_m: float) -> float:
        """发现概率：距离越远越低。"""
        raise NotImplementedError

    def _measure(self, st: TargetState, det: Detection,
                 rng: np.random.Generator) -> Dict[str, Any]:
        """把一次探测变成 target_info 里的一项。"""
        raise NotImplementedError

    def msg_code(self) -> str:
        raise NotImplementedError

    def build_message(self, projectname: str, batch: str, epoch: int,
                      detections: List[Detection], record_id: str = "0",
                      **kw) -> Dict[str, Any]:
        raise NotImplementedError

    # ---------- 公共逻辑 ----------
    def _fov_ok(self, az: float, el: float) -> bool:
        s = self.spec
        if s.fov_az_deg >= 360.0 or s.fov_el_deg >= 180.0:
            return True
        daz = abs(((az - s.boresight_az_deg + 180.0) % 360.0) - 180.0)
        if daz > s.fov_az_deg / 2.0:
            return False
        if abs(el - s.boresight_el_deg) > s.fov_el_deg / 2.0:
            return False
        return True

    def scan(self, states: List[TargetState],
             rng: np.random.Generator) -> List[Detection]:
        """对一批目标状态做一次扫描，返回成功探测列表。"""
        out: List[Detection] = []
        max_rng = self.spec.range_km * 1000.0
        for st in states:
            if not st.visible:
                continue
            rel = st.enu - self.enu_pos
            az, el, rng_m = enu_to_az_el(rel)
            if rng_m > max_rng or rng_m < 1e-6:
                continue
            if not self._fov_ok(az, el):
                continue
            pd = float(np.clip(self._pd(rng_m), 0.0, 1.0))
            if rng.random() > pd:                     # 漏检
                continue
            out.append(Detection(st.target_id, st.class_cn, st.model,
                                 rng_m, az, el, rel))
        return out

    def false_alarms(self, rng: np.random.Generator,
                     n_max: int = 3) -> List[Detection]:
        """按虚警概率生成鬼目标（随机方位/距离）。"""
        pfa = self.spec.pfa
        if pfa <= 0:
            return []
        n = int(rng.poisson(min(pfa, 0.5)))
        n = min(n, n_max)
        out = []
        for i in range(n):
            r = float(rng.uniform(0.05, 1.0)) * self.spec.range_km * 1000.0
            az = float(rng.uniform(0, 360))
            el = float(rng.uniform(-10, 45))
            rel = az_el_to_enu(az, el, r)
            out.append(Detection(-1, "虚警", "false_alarm", r, az, el, rel,
                                 extra={"false_alarm": True}))
        return out

    def _noisy_geodetic(self, st: TargetState, rng: np.random.Generator,
                        az_sigma=None, el_sigma=None, rng_sigma=None,
                        alt_scale=None):
        """通用"真值+加噪"：返回 (lon, lat, alt) 与 (e,n,u) 含噪 ENU。

        高度方向误差按 alt_sigma_scale 放大——这是老师明确要求的
        （主动雷达高度方向误差要明显大于水平方向）。
        """
        s = self.spec
        az_s, el_s, rg_s = enu_to_az_el(st.enu - self.enu_pos)
        s_az = (s.sigma_az_deg if az_sigma is None else az_sigma)
        s_el = (s.sigma_el_deg if el_sigma is None else el_sigma)
        s_rg = (s.sigma_range_m if rng_sigma is None else rng_sigma)
        sc = (s.alt_sigma_scale if alt_scale is None else alt_scale)

        az_m = az_s + rng.normal(0.0, s_az)
        el_m = el_s + rng.normal(0.0, s_el)
        rg_m = rg_s + rng.normal(0.0, s_rg)

        hor = rg_m * math.cos(math.radians(el_m))
        e = hor * math.sin(math.radians(az_m))
        n = hor * math.cos(math.radians(az_m))
        u_true = st.enu[2]
        sigma_u = sc * max(s_rg, rg_s * math.radians(s_el))
        u = u_true + rng.normal(0.0, sigma_u)

        # e/n 是站心视线偏移, 转场景 ENU 必须叠加站址; u 已是绝对高度不叠加
        enu = np.array([self.enu_pos[0] + e, self.enu_pos[1] + n, u], dtype=float)
        lon, lat, alt = self.frame.enu_to_geodetic(*enu)
        return (lon, lat, alt), enu

    def name(self) -> str:
        return self.spec.name or self.spec.kind


# ============================ 工厂 ============================

_REGISTRY = {}


def register(cls):
    _REGISTRY[cls.kind] = cls
    return cls


def make_sensor(spec: SensorSpec, frame: LocalFrame) -> SensorModel:
    from . import active_radar, passive_radar, optical, acoustic  # noqa: F401
    if spec.kind not in _REGISTRY:
        raise ValueError(f"未知传感器类型 {spec.kind!r}，可选: {list(_REGISTRY)}")
    return _REGISTRY[spec.kind](spec, frame)
