# -*- coding: utf-8 -*-
"""
airsim_bridge/build_settings.py —— 场景配置 -> AirSim settings.json
================================================================
把 configs/*.yaml 里的场景直接翻译成 UE/AirSim 的 settings.json：
  scene.center        -> OriginGeopoint     （最关键：原点必须一致）
  scene.targets       -> Vehicles（每目标一个载具）
  optical 传感器      -> CameraDefaults（分辨率/视场/图像类型）
  光学 stream_url     -> 记录到 bridge_meta.json（RTSP 由 UE 侧推流）

用法：
    python -m simgen.airsim_bridge.build_settings configs/scene_beijing_10km_multimodal.yaml
或：
    from simgen.airsim_bridge.build_settings import build_settings
    build_settings(scene, out_path=r"C:\\Users\\你\\Documents\\AirSim\\settings.json")
"""

from __future__ import annotations

import json
import os
from typing import Any, Dict, Optional

# 直接运行本文件时的路径兜底
if __package__ in (None, ""):
    import sys
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from simgen.scene import Scene  # noqa: E402

# AirSim ImageType 编号
IMAGE_TYPE = {"Scene": 0, "DepthPlanar": 1, "DepthVis": 2, "Segmentation": 3, "Infrared": 5}

DEFAULT_OUT = os.path.join(os.path.expanduser("~"), "Documents", "AirSim", "settings.json")


def build_settings(scene: Scene, camera_pixels: int = 1920) -> Dict[str, Any]:
    """由场景对象生成 settings 字典。"""
    lon0, lat0, alt0 = scene.center

    # ---- 光学传感器 -> 相机默认参数 ----
    optics = scene.sensors_of("optical")
    if optics:
        opt = optics[0]
        w, h = opt.resolution
        capture = [
            {"ImageType": IMAGE_TYPE["Scene"], "Width": w, "Height": h, "FOV_Degrees": opt.hfov_deg},
            {"ImageType": IMAGE_TYPE["DepthPlanar"], "Width": w, "Height": h, "FOV_Degrees": opt.hfov_deg},
            {"ImageType": IMAGE_TYPE["Segmentation"], "Width": w, "Height": h, "FOV_Degrees": opt.hfov_deg},
            {"ImageType": IMAGE_TYPE["Infrared"], "Width": w, "Height": h, "FOV_Degrees": opt.hfov_deg},
        ]
    else:
        capture = [{"ImageType": 0, "Width": camera_pixels, "Height": int(camera_pixels * 9 / 16),
                    "FOV_Degrees": 90.0}]

    # ---- 目标 -> 载具 ----
    vehicles: Dict[str, Any] = {}
    for i, t in enumerate(scene.targets, start=1):
        name = f"UAV{i}"
        wp0 = t.waypoints[0] if t.waypoints else scene.center
        # 载具初始位置用局部 NED（相对原点）
        frame = scene.frame()
        ned = frame.geodetic_to_ned(*wp0)
        vehicles[name] = {
            "VehicleType": "SimpleFlight",
            "AutoCreate": True,
            "X": round(float(ned[0]), 3),
            "Y": round(float(ned[1]), 3),
            "Z": round(float(ned[2]), 3),
            "DefaultVehicleState": "Armed",
            "_meta": {"target_id": t.id, "model": t.model, "class_cn": t.class_cn,
                      "speed_mps": t.speed_mps, "waypoints_lonlat": t.waypoints},
        }

    settings = {
        "SeeDocsAt": "https://cosys-lab.github.io/Cosys-AirSim/settings/",
        "SettingsVersion": 2.0,
        "SimMode": "Multirotor",
        "OriginGeopoint": {
            "Latitude": float(lat0),
            "Longitude": float(lon0),
            "Altitude": float(alt0),
        },
        "ClockSpeed": 1.0,
        "ApiServerPort": 41451,
        "LocalHostIp": "127.0.0.1",
        "CameraDefaults": {"CaptureSettings": capture},
        "Vehicles": vehicles,
    }
    return settings


def build_bridge_meta(scene: Scene) -> Dict[str, Any]:
    """给 optical_capture.py 用的元数据：相机内外参、RTSP 地址、传感器站址。"""
    frame = scene.frame()
    meta = {"projectname": scene.projectname, "batch": scene.batch,
            "origin": scene.center, "origin_ned_hint": "AirSim NED 原点 = scene.center",
            "sensors": [], "targets": []}
    for s in scene.sensors:
        ned = frame.geodetic_to_ned(*s.position)
        meta["sensors"].append({
            "id": s.id, "kind": s.kind, "code": s.code, "name": s.name,
            "lonlat": s.position, "ned": [float(v) for v in ned],
            "range_km": s.range_km,
            "resolution": s.resolution if s.kind == "optical" else None,
            "hfov_deg": s.hfov_deg if s.kind == "optical" else None,
            "stream_url": s.stream_url if s.kind == "optical" else None,
            "update_hz": s.update_hz,
        })
    for t in scene.targets:
        meta["targets"].append({"id": t.id, "model": t.model, "class_cn": t.class_cn,
                                "waypoints": t.waypoints, "speed_mps": t.speed_mps})
    return meta


def write_settings(scene: Scene, out_path: str = DEFAULT_OUT) -> str:
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    settings = build_settings(scene)
    # 备份已有 settings
    if os.path.exists(out_path):
        bak = out_path + ".bak"
        try:
            with open(out_path, "r", encoding="utf-8") as f:
                old = f.read()
            with open(bak, "w", encoding="utf-8") as f:
                f.write(old)
        except Exception:
            pass
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(settings, f, ensure_ascii=False, indent=2)
    meta_path = os.path.join(os.path.dirname(os.path.abspath(out_path)), "bridge_meta.json")
    with open(meta_path, "w", encoding="utf-8") as f:
        json.dump(build_bridge_meta(scene), f, ensure_ascii=False, indent=2)
    return out_path


def main():
    import argparse
    ap = argparse.ArgumentParser(description="场景配置 -> AirSim settings.json")
    ap.add_argument("config", help="场景 YAML 路径")
    ap.add_argument("--out", default=DEFAULT_OUT, help="settings.json 输出路径")
    args = ap.parse_args()

    scene = Scene.load(args.config)
    p = write_settings(scene, args.out)
    print(f"[OK] 已写入 AirSim 配置: {p}")
    print(f"[OK] 桥接元数据: {os.path.join(os.path.dirname(p), 'bridge_meta.json')}")
    print("[提示] 重启 UE 项目后生效；OriginGeopoint 必须与场景 center 一致。")


if __name__ == "__main__":
    main()
