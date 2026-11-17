# -*- coding: utf-8 -*-
"""
airsim_bridge/optical_capture.py —— 光学（可见光/深度/红外/分割）数据采集
================================================================
这是把你现有 airsim_project/test.py 升级后的版本。相比原版解决了 6 个问题：

  1. 相机不再跟着无人机乱动：地面相机位姿显式固定，元数据里如实记录
  2. pitch 语义修正（AirSim 里相机 Pitch 正负取决于挂载，本脚本统一按"向下为负"）
  3. 每帧同时输出四模态：可见光 Scene / 深度 DepthPlanar / 红外 Infrared / 分割 Segmentation
  4. 顺手用 Detection API（拿不到就退化为几何投影）生成目标像素框，直接对上 AA03 接口
  5. 统一时间戳 + 经纬高（经 geo.LocalFrame 换算，与 simgen 完全一致）
  6. 每帧元数据直接写成 AA03 消息（messages.build_optical），不再需要手工拼 JSON

用法（需先启动 UE + AirSim）：
    python -m simgen.airsim_bridge.optical_capture --scene configs/scene_beijing_10km_multimodal.yaml \
        --camera 0 --seconds 20 --out output/ue_optical

说明：RTSP 推流不在 Python 侧做（那需要 UE 的 MediaOutput/PixelStreaming），
本脚本把 stream_url 写进元数据，帧图另存并登记，供下游取图/取流二选一。
"""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
import time
from typing import Any, Dict, List, Optional

import numpy as np

if __package__ in (None, ""):
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from simgen.clock import SimClock, now_ts17          # noqa: E402
from simgen.geo import LocalFrame, enu_to_az_el      # noqa: E402
from simgen.messages import build_optical            # noqa: E402
from simgen.scene import Scene                       # noqa: E402

# AirSim 图像类型
TRY_IMPORT_MSG = ("未找到 cosysairsim/airsim 模块。请先激活你的 AirSim Python 环境：\n"
                  "  pip install cosysairsim   （或使用 UE 插件自带的 PythonClient）")


def _import_airsim():
    try:
        import cosysairsim as airsim          # Cosys-AirSim（推荐）
        return airsim
    except Exception:
        pass
    try:
        import airsim                          # 原版 AirSim
        return airsim
    except Exception as e:
        raise RuntimeError(TRY_IMPORT_MSG) from e


def _euler_to_quat(airsim, pitch_deg: float, yaw_deg: float, roll_deg: float = 0.0):
    """按 AirSim 惯用的 Z-Y-X 顺序把欧拉角转四元数（pitch 向下为负）。"""
    cr, sr = math.cos(math.radians(roll_deg) / 2), math.sin(math.radians(roll_deg) / 2)
    cp, sp = math.cos(math.radians(pitch_deg) / 2), math.sin(math.radians(pitch_deg) / 2)
    cy, sy = math.cos(math.radians(yaw_deg) / 2), math.sin(math.radians(yaw_deg) / 2)
    w = cr * cp * cy + sr * sp * sy
    x = sr * cp * cy - cr * sp * sy
    y = cr * sp * cy + sr * cp * sy
    z = cr * cp * sy - sr * sp * cy
    q = airsim.Quaternionr(0, 0, 0, 0)
    q.w_val, q.x_val, q.y_val, q.z_val = w, x, y, z
    return q


def _save_image(airsim, resp, path: str, cv2=None) -> bool:
    if resp.height == 0 or resp.width == 0:
        return False
    if cv2 is not None:
        img1d = np.frombuffer(resp.image_data_uint8, dtype=np.uint8)
        img = img1d.reshape(resp.height, resp.width, 3)
        cv2.imwrite(path, img)
        return True
    # 没装 opencv 时退化为 .npy（下游可自行处理）
    arr = np.frombuffer(resp.image_data_uint8, dtype=np.uint8)
    np.save(path.replace(".png", ".npy"), arr.reshape(resp.height, resp.width, 3))
    return True


class OpticalBridge:
    """连接 AirSim，按固定相机位姿采集四模态数据并输出 AA03 消息。"""

    def __init__(self, scene: Scene, camera: str = "0", out_dir: str = "output/ue_optical",
                 cv2=None):
        self.scene = scene
        self.airsim = _import_airsim()
        self.frame = LocalFrame(*scene.center)
        self.camera = camera
        self.out_dir = out_dir
        self.cv2 = cv2
        os.makedirs(out_dir, exist_ok=True)

        self.optics = scene.sensors_of("optical")
        if not self.optics:
            raise ValueError("场景里没有 optical 传感器，无法采集光学数据")
        self.opt = self.optics[0]

        self.client = self.airsim.MultirotorClient()
        self.client.confirmConnection()
        self.client.enableApiControl(True)
        self.client.armDisarm(True)

    # ---------------- 相机位姿 ----------------
    def set_camera(self, ned_pos, pitch_deg: float, yaw_deg: float) -> None:
        a = self.airsim
        pos = a.Vector3r(float(ned_pos[0]), float(ned_pos[1]), float(ned_pos[2]))
        q = _euler_to_quat(a, pitch_deg, yaw_deg)
        self.client.simSetCameraPose(str(self.camera), a.Pose(pos, q))

    def point_camera_at(self, target_ned) -> None:
        """把相机指向 NED 目标（地面站跟踪用）。"""
        p = self.opt.position
        cam_ned = self.frame.geodetic_to_ned(*p)
        d = np.asarray(target_ned, dtype=float) - cam_ned
        # NED -> ENU 求方位/俯仰
        az, el, _ = enu_to_az_el(np.array([d[1], d[0], -d[2]]))
        self.set_camera(cam_ned, pitch_deg=-el, yaw_deg=az)

    # ---------------- 目标像素框 ----------------
    def detections_via_api(self) -> Optional[List[Dict[str, Any]]]:
        """优先用 AirSim Detection API 拿目标框；不可用则返回 None。"""
        a = self.airsim
        try:
            req = a.ImageRequest(str(self.camera), a.ImageType.Scene, False, False)
            dets = self.client.simGetDetections(req)
        except Exception:
            return None
        if not dets:
            return None
        out = []
        for d in dets:
            box = getattr(d, "box2D", None)
            out.append({
                "class": getattr(d, "name", "unknown"),
                "location": [
                    float(getattr(box, "min", 0.5) + getattr(box, "max", 0.5)) / 2.0
                    if box is not None else 0.0,
                    float((getattr(box, "min", 0.0) + getattr(box, "max", 0.0)) / 2.0
                          + (getattr(box, "max", 0.0) - getattr(box, "min", 0.0)) / 2.0)
                    if box is not None else 0.0,
                ],
                "bbox": [float(getattr(box, "min", 0.0)), float(getattr(box, "min", 0.0)),
                         float(getattr(box, "max", 0.0)), float(getattr(box, "max", 0.0))]
                if box is not None else [],
            })
        return out or None

    def detections_via_projection(self, cam_ned, pitch_deg, yaw_deg) -> List[Dict[str, Any]]:
        """退路：自己把目标 3D 位置投影到像素（与 simgen.sensors.optical 同一套几何）。"""
        a = self.airsim
        w, h = self.opt.resolution
        f_px = (w / 2.0) / math.tan(math.radians(self.opt.hfov_deg) / 2.0)
        out = []
        for t in self.scene.targets:
            wp0 = t.waypoints[0] if t.waypoints else self.scene.center
            tgt_ned = self.frame.geodetic_to_ned(*wp0)
            d = tgt_ned - cam_ned                      # NED
            enu = np.array([d[1], d[0], -d[2]])        # -> ENU
            az, el, rng = enu_to_az_el(enu)
            # 相机朝向 ENU
            a_ = math.radians(yaw_deg)
            e_ = math.radians(-pitch_deg)
            fwd = np.array([math.cos(e_) * math.sin(a_), math.cos(e_) * math.cos(a_), math.sin(e_)])
            up = np.array([0.0, 0.0, 1.0])
            if abs(float(np.dot(fwd, up))) > 0.999:
                up = np.array([1.0, 0.0, 0.0])
            right = np.cross(fwd, up)
            right /= (np.linalg.norm(right) + 1e-12)
            upv = np.cross(right, fwd)
            zc = float(np.dot(enu, fwd))
            if zc <= 1.0:
                continue
            xc, yc = float(np.dot(enu, right)), float(np.dot(enu, upv))
            x_px = w / 2.0 + f_px * xc / zc
            y_px = h / 2.0 - f_px * yc / zc
            size = t.optical.size_m if t.optical else [1.5, 1.5, 0.5]
            hp = size[2] / zc * f_px
            wp = size[0] / zc * f_px
            out.append({
                "location": [x_px, y_px],
                "id": int(t.id), "class": t.model,
                "direction": [math.degrees(math.atan2(yc, math.hypot(xc, zc))),
                              math.degrees(math.atan2(xc, zc))],
                "bbox": [x_px - wp / 2, y_px - hp / 2, x_px + wp / 2, y_px + hp / 2],
                "width_px": wp, "height_px": hp, "range_m": zc,
                "prob": min(0.99, 1.0 - math.exp(-max(hp, 0.0) / 6.0)),
            })
        return out

    # ---------------- 主循环 ----------------
    def run(self, seconds: float = 20.0, interval: float = 0.5,
            publish=None) -> Dict[str, Any]:
        a = self.airsim
        clk = SimClock(now_ts17(), step_ms=int(interval * 1000),
                       steps=int(seconds / interval) or 1)
        cam_ned = self.frame.geodetic_to_ned(*self.opt.position)
        frames = 0
        msgs = []
        ack = "Detection API" if self.detections_via_api() is not None else "几何投影"

        goals = {t.id: self.frame.geodetic_to_ned(*(t.waypoints[0] if t.waypoints
                                                   else self.scene.center))
                 for t in self.scene.targets}
        first_id = list(goals)[0]
        self.point_camera_at(goals[first_id])
        print(f"[Bridge] 目标框来源: {ack}；相机={self.camera}；输出={self.out_dir}")

        for idx, tsim, epoch, ts17 in clk:
            # 云台跟踪第一个目标（真实系统里由跟踪算法给）
            self.point_camera_at(goals[first_id])

            resp = self.client.simGetImages([
                a.ImageRequest(str(self.camera), a.ImageType.Scene, False, False),
                a.ImageRequest(str(self.camera), a.ImageType.DepthPlanar, True, False),
                a.ImageRequest(str(self.camera), a.ImageType.Infrared, False, False),
                a.ImageRequest(str(self.camera), a.ImageType.Segmentation, False, False),
            ])
            frame_dir = os.path.join(self.out_dir, f"frame_{ts17}")
            os.makedirs(frame_dir, exist_ok=True)
            names = ["rgb.png", "depth.png", "infrared.png", "segmentation.png"]
            saved = []
            for r, n in zip(resp, names):
                if _save_image(a, r, os.path.join(frame_dir, n), self.cv2):
                    saved.append(n)

            dets = self.detections_via_api()
            if dets is None:
                dets = self.detections_via_projection(cam_ned, 0.0, 0.0)

            # 每帧元数据（相机内外参 + 目标框），老师要求的"附相机元数据"
            meta = {
                "timestamp": ts17, "epoch": epoch, "sim_time_s": tsim,
                "camera_id": str(self.camera),
                "camera_lonlat": self.opt.position,
                "camera_ned": [float(v) for v in cam_ned],
                "resolution": self.opt.resolution,
                "hfov_deg": self.opt.hfov_deg,
                "focal_mm": self.opt.focal_mm,
                "stream_url": self.opt.stream_url,
                "images": saved,
                "targets": dets,
                "detector": ack,
            }
            with open(os.path.join(frame_dir, "metadata.json"), "w", encoding="utf-8") as f:
                json.dump(meta, f, ensure_ascii=False, indent=2)

            # 直接产出符合接口的 AA03 消息
            msg = build_optical(self.scene.projectname, self.scene.batch, epoch,
                                self.opt.id,
                                targets=[{k: v for k, v in d.items()
                                          if k in ("location", "id", "class", "direction",
                                                   "bbox", "width_px", "height_px",
                                                   "range_m", "prob")} for d in dets],
                                image_ids=[f"{ts17}_AA03_{self.opt.id}_T{d.get('id','?')}"
                                           for d in dets],
                                file_urls=[os.path.join(frame_dir, "rgb.png")] * len(dets),
                                record_id=str(idx))
            msgs.append(msg)
            if publish:
                publish(msg)
            frames += 1
            print(f"  帧{idx+1:>3} {ts17} 目标数={len(dets)} 图像={saved}")

        # 汇总
        out_jsonl = os.path.join(self.out_dir, "AA03_ue.jsonl")
        with open(out_jsonl, "w", encoding="utf-8") as f:
            for m in msgs:
                f.write(json.dumps(m, ensure_ascii=False) + "\n")
        print(f"[Bridge] 完成，共 {frames} 帧，消息: {out_jsonl}")
        return {"frames": frames, "out": out_jsonl, "detector": ack}


def main():
    ap = argparse.ArgumentParser(description="AirSim 光学数据采集 -> AA03 接口消息")
    ap.add_argument("--scene", required=True, help="场景 YAML")
    ap.add_argument("--camera", default="0")
    ap.add_argument("--seconds", type=float, default=20.0)
    ap.add_argument("--interval", type=float, default=0.5)
    ap.add_argument("--out", default=None)
    args = ap.parse_args()

    scene = Scene.load(args.scene)
    out = args.out or os.path.join("output", f"ue_optical_{scene.projectname}")
    try:
        import cv2
    except Exception:
        cv2 = None
        print("[提示] 未安装 opencv-python，图像将存为 .npy")
    bridge = OpticalBridge(scene, camera=args.camera, out_dir=out, cv2=cv2)
    bridge.run(seconds=args.seconds, interval=args.interval)


if __name__ == "__main__":
    main()
