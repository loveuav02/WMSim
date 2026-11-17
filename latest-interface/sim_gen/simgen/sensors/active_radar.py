# -*- coding: utf-8 -*-
"""
sensors/active_radar.py —— AA01 主动雷达
================================================================
模型：站址已知，量测 = 真值 + 噪声
- 量测形式：距离/方位/俯仰 + RCS，重组成经纬高
- 高度方向误差按 alt_sigma_scale 放大（老师要求：高度明显更差）
- RCS 带起伏（Swerling 类指数起伏）
- 发现概率随距离衰减：近距离 pd_max，边缘 pd_min -> 自然产生漏检
- 按 update_hz 输出（老师要求雷达 1Hz）
- 输出中间特征：距离-多普勒(RD)图
"""

from __future__ import annotations

import math
from typing import Any, Dict, List

import numpy as np

from ..geo import az_el_to_enu, enu_to_az_el
from ..imgio import synth_rd_map, write_png_colormap
from ..messages import build_active_radar
from ..scene import SENSOR_CODE
from .base import Detection, SensorModel, TargetState, register


@register
class ActiveRadar(SensorModel):
    kind = "active_radar"

    def msg_code(self) -> str:
        return SENSOR_CODE[self.kind]

    # ---- 发现概率：线性衰减到边缘概率 ----
    def _pd(self, rng_m: float) -> float:
        s = self.spec
        rmax = s.range_km * 1000.0
        f = np.clip(rng_m / rmax, 0.0, 1.0)
        return s.pd_max * (1.0 - f) + s.pd_min * f

    # ---- 量测 ----
    def _measure(self, st: TargetState, det: Detection,
                 rng: np.random.Generator) -> Dict[str, Any]:
        (lon, lat, alt), enu = self._noisy_geodetic(st, rng)

        # RCS 起伏（指数分布，均值为真值）
        rcs = max(1e-4, float(rng.exponential(max(st.rcs_m2, 1e-4))))

        # 速度：目标 3D 速度 (ENU) + 少量噪声
        vel = st.enu_vel + rng.normal(0.0, 0.2, size=3)

        return {
            "rcs": rcs,
            "location": [lon, lat, alt],
            "id": f"{st.target_id:02d}",
            "class": st.class_cn,
            "speed": [float(vel[0]), float(vel[1]), float(vel[2])],
            # 以下为扩展字段（不影响接口，便于自查/融合参考）
            "_range_m": det.range_m,
            "_az": det.az_deg,
            "_el": det.el_deg,
        }

    # ---- 特征图：RD 图 ----
    def feature_image(self, detections: List[Detection], path: str,
                      seed: int = 0) -> str:
        rmax = self.spec.range_km * 1000.0
        peaks = []
        for d in detections:
            ri = int(np.clip(d.range_m / rmax, 0, 1) * 255)
            di = int(np.clip(d.extra.get("doppler", 64) / 512.0, 0, 1) * 127)
            peaks.append((ri, di, 8.0))
        img = synth_rd_map(256, 128, peaks=peaks, seed=seed)
        return write_png_colormap(path, img, cmap="jet")

    def build_message(self, projectname: str, batch: str, epoch: int,
                      detections: List[Detection], record_id: str = "0",
                      **kw) -> Dict[str, Any]:
        targets = []
        for d in detections:
            st = kw["state_map"][d.target_id] if "state_map" in kw and d.target_id >= 0 else None
            if d.target_id < 0:      # 虚警：造一个鬼目标
                az, el = d.az_deg, d.el_deg
                rel = az_el_to_enu(az, el, d.range_m)
                lon, lat, alt = self.frame.enu_to_geodetic(*rel)
                targets.append({
                    "rcs": float(abs(np.random.normal(5.0, 2.0))),
                    "location": [lon, lat, alt],
                    "id": "FF",
                    "class": "未知",
                    "speed": [0.0, 0.0, 0.0],
                })
            else:
                targets.append(kw["measured"][d.target_id])
        return build_active_radar(projectname, batch, epoch, self.spec.id,
                                  targets, record_id=record_id)
