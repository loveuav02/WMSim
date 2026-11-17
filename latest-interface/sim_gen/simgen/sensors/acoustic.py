# -*- coding: utf-8 -*-
"""
sensors/acoustic.py —— AA04 声学（声阵列测向 + 定位）
================================================================
模型：
- 目标声源声压级 SPL，按球面扩散衰减：SPL_rx = SPL_src - 20*log10(r)
- 阵列测向得到 俯仰/偏航（相对阵列中心）
- 定位：多阵列交叉定位（复用被动雷达的 triangulate_2d），
  单阵列则退化为"真值 + 较大噪声"（声学定位精度本就远低于雷达）
- 低频穿透强、精度低，所以位置噪声设得比雷达大一个量级
- 中间特征：梅尔谱图
"""

from __future__ import annotations

import math
from typing import Any, Dict, List, Optional

import numpy as np

from ..geo import az_el_to_enu, enu_to_az_el
from ..imgio import synth_mel, write_png_colormap
from ..messages import build_acoustic
from ..scene import SENSOR_CODE
from .base import Detection, SensorModel, TargetState, register


@register
class AcousticSensor(SensorModel):
    kind = "acoustic"

    def msg_code(self) -> str:
        return SENSOR_CODE[self.kind]

    @property
    def sigma_pos_m(self) -> float:
        return float(getattr(self.spec, "sigma_range_m", 50.0)) * 4.0

    # ---- 发现概率：由接收信噪比决定 ----
    def _pd(self, rng_m: float) -> float:
        return self.spec.pd_max

    def snr_db(self, spl_src_db: float, rng_m: float,
               atm_db_per_km: float = None) -> float:
        """接收信噪比：球面扩散 + 大气吸收 + 阵列增益 - 本底噪声。"""
        r = max(rng_m, 1.0)
        atm = self.spec.atm_db_per_km if atm_db_per_km is None else atm_db_per_km
        spl_rx = (spl_src_db - 20.0 * math.log10(r) - atm * (r / 1000.0)
                  + self.spec.array_gain_db)
        return spl_rx - self.spec.noise_floor_db

    def pd_of(self, st: TargetState) -> float:
        r = float(np.linalg.norm(st.enu - self.enu_pos))
        spl = st.acoustic.spl_db if st.acoustic else 70.0
        snr = self.snr_db(spl, r)
        # 逻辑斯谛：SNR 越高概率越大
        p = 1.0 / (1.0 + math.exp(-(snr - 0.0) / 3.0))
        return float(np.clip(p, 0.02, 0.98))

    def measure_one(self, st: TargetState, rng: np.random.Generator) -> Optional[Dict[str, Any]]:
        rel = st.enu - self.enu_pos
        r = float(np.linalg.norm(rel))
        if r > self.spec.range_km * 1000.0:
            return None
        pd = self.pd_of(st)
        if rng.random() > pd:
            return None

        az, el, _ = enu_to_az_el(rel)
        # 声学测向误差比雷达大
        az_m = (az + rng.normal(0.0, max(self.spec.sigma_az_deg, 1.5))) % 360.0
        el_m = el + rng.normal(0.0, max(self.spec.sigma_el_deg, 1.5))

        # 位置：真值 + 较大噪声（多阵列交叉定位在 generator 里做）
        pos = st.enu + rng.normal(0.0, self.sigma_pos_m, size=3)
        lon, lat, alt = self.frame.enu_to_geodetic(*pos)

        return {
            "location": [float(lon), float(lat), float(alt)],
            "id": int(st.target_id),
            "class": st.model,
            "direction": [float(el_m), float(az_m)],   # 接口定义：[俯仰, 偏航]
            # 内部中间量（净化时剔除）
            "_enu_est": [float(pos[0]), float(pos[1]), float(pos[2])],
            "_az": az_m, "_el": el_m,
            "_snr_db": float(self.snr_db(st.acoustic.spl_db if st.acoustic else 70.0, r)),
        }

    def _measure(self, st: TargetState, det: Detection,
                 rng: np.random.Generator) -> Dict[str, Any]:
        return self.measure_one(st, rng) or {}

    # ---- 特征图：梅尔谱 ----
    def feature_image(self, path: str, f0: float = 120.0, seed: int = 0) -> str:
        return write_png_colormap(path, synth_mel(f0=f0, seed=seed), cmap="jet")

    def build_message(self, projectname: str, batch: str, epoch: int,
                      detections: List[Detection], record_id: str = "0",
                      **kw) -> Dict[str, Any]:
        targets = [m for m in kw.get("measured_list", []) if m]
        return build_acoustic(projectname, batch, epoch, self.spec.id, targets,
                              image_ids=kw.get("image_ids", []),
                              file_urls=kw.get("file_urls", []),
                              preview_urls=kw.get("preview_urls", []),
                              record_id=record_id)
