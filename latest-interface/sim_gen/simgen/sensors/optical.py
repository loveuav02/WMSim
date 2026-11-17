# -*- coding: utf-8 -*-
"""
sensors/optical.py —— AA03 光学（可见光/深度/红外）
================================================================
模型：真正的几何投影（不是简单加噪），因为光学是我们组的强项，要经得起看。

流程：
1. 相机位姿 = 站址 + 光轴朝向(boresight_az/el)。可设 track_id 让云台跟踪某目标。
2. 目标 ENU 位置 -> 相机坐标系(f前/r右/u上) -> 透视投影到像素坐标(x_px, y_px)
3. 视场(FOV) + 最小成像尺寸门限决定能否探测（目标太小则看不见 -> 漏检）
4. 输出 direction=[俯仰,偏航]（目标相对载荷朝向）+ 像素框，符合 8.14 文档
5. 中间特征：深度图 / 边缘图；视频流则输出 RTSP 地址元数据

像素噪声按成像尺寸自适应：目标越大，中心定位越稳（越小噪声）。
"""

from __future__ import annotations

import math
from typing import Any, Dict, List, Optional

import numpy as np

from ..geo import az_el_to_enu, enu_to_az_el
from ..imgio import synth_depth, synth_edge, write_png_gray
from ..messages import build_optical
from ..scene import SENSOR_CODE
from .base import Detection, SensorModel, TargetState, register


def _unit(v: np.ndarray) -> np.ndarray:
    n = np.linalg.norm(v)
    return v / n if n > 1e-12 else np.array([1.0, 0.0, 0.0])


@register
class OpticalSensor(SensorModel):
    kind = "optical"

    def msg_code(self) -> str:
        return SENSOR_CODE[self.kind]

    def __init__(self, spec, frame):
        super().__init__(spec, frame)
        self._track_id: Optional[int] = spec.__dict__.get("track_id")
        if not hasattr(self.spec, "min_px"):
            object.__setattr__(self.spec, "min_px", 3.0)

    @property
    def resolution(self):
        w, h = self.spec.resolution
        return int(w), int(h)

    def focal_px(self) -> float:
        w, _ = self.resolution
        return (w / 2.0) / math.tan(math.radians(self.spec.hfov_deg) / 2.0)

    # ---- 光轴朝向：默认固定，若跟踪则指向目标 ----
    def _boresight(self) -> tuple:
        return self.spec.boresight_az_deg, self.spec.boresight_el_deg

    def _basis(self, az: float, el: float):
        f = _unit(az_el_to_enu(az, el, 1.0))
        up = np.array([0.0, 0.0, 1.0])
        if abs(float(np.dot(f, up))) > 0.999:
            up = np.array([1.0, 0.0, 0.0])
        r = _unit(np.cross(f, up))
        u = np.cross(r, f)
        return f, r, u

    def project(self, enu_target: np.ndarray, az: float, el: float) -> Optional[Dict[str, float]]:
        f, r, u = self._basis(az, el)
        v = enu_target - self.enu_pos
        zc = float(np.dot(v, f))
        if zc <= 1.0:
            return None
        xc = float(np.dot(v, r))
        yc = float(np.dot(v, u))
        W, H = self.resolution
        fpx = self.focal_px()
        x_px = W / 2.0 + fpx * xc / zc
        y_px = H / 2.0 - fpx * yc / zc
        yaw = math.degrees(math.atan2(xc, zc))     # 相对载荷的偏航
        pitch = math.degrees(math.atan2(yc, math.hypot(xc, zc)))  # 相对载荷的俯仰
        return {"x_px": x_px, "y_px": y_px, "z_c": zc,
                "yaw": yaw, "pitch": pitch, "f_px": fpx}

    # ---- 发现概率：按目标在像面上的像素高度 ----
    def _pd_px(self, height_px: float) -> float:
        mine = getattr(self.spec, "min_px", 3.0)
        if height_px < mine:
            return 0.0
        return float(np.clip(1.0 - math.exp(-height_px / (mine * 3.0)), 0.05, 0.99))

    def _pd(self, rng_m: float) -> float:
        # 与像素尺寸相关，此处给上界；实际门限在 scan_optical 里按像素算
        return self.spec.pd_max

    def _measure(self, st: TargetState, det: Detection,
                 rng: np.random.Generator) -> Dict[str, Any]:
        raise NotImplementedError("光学请用 measure_one()")

    # ---- 光学专用单目标量测 ----
    def measure_one(self, st: TargetState, az: float, el: float,
                    rng: np.random.Generator) -> Optional[Dict[str, Any]]:
        proj = self.project(st.enu, az, el)
        if proj is None:
            return None
        W, H = self.resolution
        if not (-0.2 * W <= proj["x_px"] <= 1.2 * W and -0.2 * H <= proj["y_px"] <= 1.2 * H):
            return None

        size = st.optical.size_m if st.optical else [1.5, 1.5, 0.5]
        width_px = size[0] / max(proj["z_c"], 1e-3) * proj["f_px"]
        height_px = size[2] / max(proj["z_c"], 1e-3) * proj["f_px"]
        pd = self._pd_px(height_px)
        if rng.random() > pd:
            return None

        # 像素噪声：成像越大越稳
        sig_px = float(np.clip(12.0 / max(height_px, 1.0), 0.5, 8.0))
        x_px = proj["x_px"] + rng.normal(0.0, sig_px)
        y_px = proj["y_px"] + rng.normal(0.0, sig_px)
        bw = max(2.0, height_px)
        bbox = [x_px - width_px / 2.0, y_px - height_px / 2.0,
                x_px + width_px / 2.0, y_px + height_px / 2.0]

        return {
            "location": [float(x_px), float(y_px)],
            "id": int(st.target_id),
            "class": st.model,
            "direction": [float(proj["pitch"]), float(proj["yaw"])],
            # 扩展字段：老师在会上强调光学要带相机/目标元数据，供融合与标注使用。
            # 这些字段为"扩展"（接口文档未强制），联调时与泽汉确认是否保留。
            "bbox": [float(v) for v in bbox],          # [x1,y1,x2,y2] 像素
            "width_px": float(width_px),
            "height_px": float(height_px),
            "range_m": float(proj["z_c"]),             # 相机到目标斜距
            "prob": float(pd),                         # 检测置信度
            # 以下为内部中间量，净化时会被剔除
            "_cam_az": float(az), "_cam_el": float(el),
        }

    # ---- 特征图：深度图 + 边缘图 ----
    def feature_images(self, out_dir: str, seed: int = 0) -> List[str]:
        import os
        W, H = self.resolution
        h, w = max(64, H // 4), max(64, W // 4)
        p1 = os.path.join(out_dir, "depth.png")
        p2 = os.path.join(out_dir, "edge.png")
        write_png_gray(p1, synth_depth(h, w, seed=seed))
        write_png_gray(p2, synth_edge(h, w, seed=seed))
        return [p1, p2]

    def build_message(self, projectname: str, batch: str, epoch: int,
                      detections: List[Detection], record_id: str = "0",
                      **kw) -> Dict[str, Any]:
        targets = [m for m in kw.get("measured_list", []) if m]
        return build_optical(projectname, batch, epoch, self.spec.id, targets,
                             image_ids=kw.get("image_ids", []),
                             file_urls=kw.get("file_urls", []),
                             preview_urls=kw.get("preview_urls", []),
                             record_id=record_id)
