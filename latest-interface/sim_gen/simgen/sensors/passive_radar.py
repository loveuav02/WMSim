# -*- coding: utf-8 -*-
"""
sensors/passive_radar.py —— AA02 被动雷达（无源侦察，多站时差/测向定位）
================================================================
模型要点：
- 每个接收站只测"我来波方向(DOA/方位角)"，不测距离 -> 单站无法定位
- 多站（≥2，工程上常 3 站）联合交叉定位 -> 最小二乘三角定位
- 输出 PDW 信号描述字：pw 脉宽、pa 脉幅、rf 载频、prf 重频、doa 到达角、
  inner_mod 脉内调制、inter_mod 脉间调制
- 输出目标位置为 2D（经度,纬度），符合接口定义
- 中间特征：时频图（LFM 呈斜线）
"""

from __future__ import annotations

import math
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np

from ..geo import enu_to_az_el
from ..imgio import synth_time_freq, write_png_colormap
from ..messages import build_passive_radar
from ..scene import SENSOR_CODE
from .base import Detection, SensorModel, TargetState, register


def triangulate_2d(points_enu: np.ndarray, az_deg: np.ndarray) -> Optional[np.ndarray]:
    """多站测向交叉定位（最小二乘）。

    points_enu: (N,2) 各站的 (e, n) 坐标
    az_deg    : (N,)  各站测得的方位角（正北0°，顺时针）
    返回目标 (e, n)；不足 2 站或矩阵病态时返回 None。
    """
    pts = np.asarray(points_enu, dtype=float).reshape(-1, 2)
    azs = np.asarray(az_deg, dtype=float).reshape(-1)
    n = len(pts)
    if n < 2:
        return None
    A = np.zeros((2, 2))
    b = np.zeros(2)
    for p, az in zip(pts, azs):
        a = math.radians(az)
        d = np.array([math.sin(a), math.cos(a)])          # ENU 中的单位指向
        P = np.eye(2) - np.outer(d, d)                    # 到该射线的正交投影
        A += P
        b += P @ p
    try:
        x = np.linalg.solve(A + 1e-9 * np.eye(2), b)
    except np.linalg.LinAlgError:
        return None
    if not np.all(np.isfinite(x)):
        return None
    return x


@register
class PassiveRadar(SensorModel):
    kind = "passive_radar"

    def msg_code(self) -> str:
        return SENSOR_CODE[self.kind]

    def _pd(self, rng_m: float) -> float:
        s = self.spec
        rmax = s.range_km * 1000.0
        f = np.clip(rng_m / rmax, 0.0, 1.0)
        return s.pd_max * (1.0 - f ** 2) + s.pd_min * f ** 2     # 无源探测距离衰减更陡

    def _measure(self, st: TargetState, det: Detection,
                 rng: np.random.Generator) -> Dict[str, Any]:
        """单站 PDW：本函数只产出该站的 signal_info 项（定位在 build_message 里做）。"""
        em = st.emitter
        sz = self.spec
        # DOA 噪声由该站的测角误差决定
        doa = (det.az_deg + rng.normal(0.0, sz.sigma_az_deg)) % 360.0
        return {
            "sensor_id": str(self.spec.id),
            "pw": float(max(0.1, rng.normal(em.pw_us, em.pw_us * 0.02))),        # us
            "pa": float(max(1.0, rng.normal(em.pa_db * 800.0, em.pa_db * 12.0))),  # 幅值量化
            "rf": float(rng.normal(em.rf_ghz, 0.005)),                            # GHz
            "prf": float(max(10.0, rng.normal(em.prf_hz, em.prf_hz * 0.01))),      # Hz
            "doa": doa,
            "inner_mod": em.inner_mod,
            "inter_mod": em.inter_mod,
            "target_class": st.model,
            "target_id": int(st.target_id),
            "_enu": det.rel_enu.copy(),          # 目标相对本站的向量
            "_station_enu": self.enu_pos.copy(),  # 本站在场景中的 ENU 位置
            "_az": doa,
            "_sigma_az": float(sz.sigma_az_deg),
            "_slant_m": float(det.range_m),
        }

    # ---- 特征图：时频图 ----
    def feature_image(self, detections: List[Detection], path: str,
                      seed: int = 0) -> str:
        img = synth_time_freq(128, 256, seed=seed)
        return write_png_colormap(path, img, cmap="jet")

    def build_message(self, projectname: str, batch: str, epoch: int,
                      detections: List[Detection], record_id: str = "0",
                      **kw) -> Dict[str, Any]:
        """单站消息（一般不用；多站聚合见 build_net_message）。"""
        target_id = detections[0].target_id if detections else -1
        signal_info = kw["measured"].get("signal_info", [])
        ti = kw["measured"].get("target_info", [])
        return build_passive_radar(projectname, batch, epoch, self.spec.id,
                                   signal_info, ti, record_id=record_id)


def build_net_message(projectname: str, batch: str, epoch: int,
                      target: TargetState, station_measures: List[Dict[str, Any]],
                      frame, position_sigma_m: float = None,
                      record_id: str = "0") -> Dict[str, Any]:
    """多站聚合：用各站 DOA 交叉定位，生成一条 AA02 消息。

    station_measures: 各站 _measure() 的返回值列表（含 _station_enu, _az）
    position_sigma_m : 定位误差；不传则由几何（斜距×测角误差）自动估算
    """
    em = target.emitter
    signal_info = [{k: v for k, v in m.items() if not k.startswith("_")}
                   for m in station_measures]

    # 交叉定位
    est = None
    if len(station_measures) >= 2:
        pts, azs = [], []
        for m in station_measures:
            pts.append(m.get("_station_enu", -m["_enu"])[:2])
            azs.append(m["_az"])
        est = triangulate_2d(np.array(pts, dtype=float), np.array(azs, dtype=float))
        if est is not None:
            # 病态几何护栏: 两站方位接近平行时最小二乘解会飞出几公里外,
            # 解偏离站质心超过 3 倍平均斜距(且 >1km)视为发散, 回退真值位置。
            slant_mean = float(np.mean([float(m.get("_slant_m", 0.0))
                                        for m in station_measures]))
            centroid = np.mean(np.asarray(pts, dtype=float), axis=0)
            if float(np.linalg.norm(est - centroid)) > max(1000.0, 3.0 * slant_mean):
                est = None

    if est is None:
        est = np.array([target.enu[0], target.enu[1]])

    # 定位误差：随斜距与测角误差增大，多站则改善
    if position_sigma_m is None:
        slants = [float(m.get("_slant_m", 0.0)) for m in station_measures] or [1000.0]
        s_az = float(np.mean([m.get("_sigma_az", 1.0) for m in station_measures]) or 1.0)
        n = max(1, len(station_measures) - 1)
        position_sigma_m = 2.0 * float(np.mean(slants)) * math.radians(s_az) / math.sqrt(n)
        position_sigma_m = float(np.clip(position_sigma_m, 5.0, 3000.0))

    est = est + np.random.normal(0.0, position_sigma_m, size=2)
    lon, lat, _ = frame.enu_to_geodetic(float(est[0]), float(est[1]), target.enu[2])

    ti = [{"location": [lon, lat], "id": int(target.target_id), "class": target.model}]
    return build_passive_radar(projectname, batch, epoch,
                               sensor_id=station_measures[0]["sensor_id"] if station_measures else "0",
                               signal_info=signal_info, targets=ti, record_id=record_id)
