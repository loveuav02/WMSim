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
import math
import os
from typing import Any, Dict, Optional

# 直接运行本文件时的路径兜底
if __package__ in (None, ""):
    import sys
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from simgen.scene import Scene  # noqa: E402

# Microsoft AirSim 1.8.1 ImageType 编号。Infrared=7，5 是 Segmentation。
IMAGE_TYPE = {"Scene": 0, "Infrared": 7}

OVERVIEW_CAMERA_NAME = "SceneOverview"
OVERVIEW_WIDTH = 1920
OVERVIEW_HEIGHT = 1080
OVERVIEW_HFOV_DEG = 90.0

DEFAULT_OUT = os.path.join(os.path.expanduser("~"), "Documents", "AirSim", "settings.json")


def _to_cesium_airsim_ned(ned):
    """Map geographic NED to UE/Cesium East-South-Down axes.

    AirSim maps its NED X/Y directly to UE X/Y. Cesium 1.24 maps local
    coordinates to UE as East/South/Up, so the bridge sends [E, -N, D].
    """
    return [float(ned[1]), -float(ned[0]), float(ned[2])]


def _capture_settings(opt, camera_pixels: int) -> list[Dict[str, Any]]:
    if opt is None:
        w, h, hfov = camera_pixels, int(camera_pixels * 9 / 16), 90.0
    else:
        w, h = opt.resolution
        hfov = float(opt.hfov_deg)
    return [
        {"ImageType": IMAGE_TYPE["Scene"], "Width": int(w), "Height": int(h),
         "FOV_Degrees": float(hfov)},
        {"ImageType": IMAGE_TYPE["Infrared"], "Width": int(w), "Height": int(h),
         "FOV_Degrees": float(hfov)},
    ]


def overview_camera_geometry(scene: Scene) -> Dict[str, Any]:
    """Return the lowest top-down view that contains all scenario content."""
    frame = scene.frame()
    north = []
    east = []
    for sensor in scene.sensors:
        ned = frame.geodetic_to_ned(*sensor.position)
        north.append(float(ned[0]))
        east.append(float(ned[1]))
    for target in scene.targets:
        for waypoint in target.waypoints:
            ned = frame.geodetic_to_ned(*waypoint)
            north.append(float(ned[0]))
            east.append(float(ned[1]))

    if not north:
        north = [-float(scene.area_km) * 500.0, float(scene.area_km) * 500.0]
        east = [-float(scene.area_km) * 500.0, float(scene.area_km) * 500.0]

    north_min, north_max = min(north), max(north)
    east_min, east_max = min(east), max(east)
    center_north = (north_min + north_max) / 2.0
    center_east = (east_min + east_max) / 2.0
    # A small margin keeps labels and moving targets away from the frame edge.
    # The 1 km minimum prevents an impractically low camera for tiny test scenes.
    half_east = max(500.0, (east_max - east_min) * 0.5 * 1.10)
    half_north = max(500.0, (north_max - north_min) * 0.5 * 1.10)
    vfov_deg = math.degrees(2.0 * math.atan(
        math.tan(math.radians(OVERVIEW_HFOV_DEG) / 2.0)
        * OVERVIEW_HEIGHT / OVERVIEW_WIDTH))
    height_m = max(
        600.0,
        half_east / math.tan(math.radians(OVERVIEW_HFOV_DEG) / 2.0),
        half_north / math.tan(math.radians(vfov_deg) / 2.0),
    ) * 1.04
    return {
        "width": OVERVIEW_WIDTH,
        "height": OVERVIEW_HEIGHT,
        "hfov_deg": OVERVIEW_HFOV_DEG,
        "vfov_deg": round(vfov_deg, 3),
        "height_m": round(height_m, 3),
        "center_north_m": round(center_north, 3),
        "center_east_m": round(center_east, 3),
        "content_width_m": round(east_max - east_min, 3),
        "content_height_m": round(north_max - north_min, 3),
        "fit_mode": "scenario_content",
        "ground_width_m": round(
            2.0 * height_m * math.tan(math.radians(OVERVIEW_HFOV_DEG) / 2.0), 3),
        "ground_height_m": round(
            2.0 * height_m * math.tan(math.radians(vfov_deg) / 2.0), 3),
    }


def build_settings(scene: Scene, camera_pixels: int = 1920) -> Dict[str, Any]:
    """由场景对象生成 settings 字典。"""
    lon0, lat0, alt0 = scene.center

    # ---- 光学传感器 -> 相机默认参数 ----
    optics = scene.sensors_of("optical")
    capture = _capture_settings(optics[0] if optics else None, camera_pixels)

    # 地面光学站必须用 ExternalCameras。simSetCameraPose(external=True) 的位姿
    # 是 AirSim 世界 NED，不会随无人机机体移动。
    frame = scene.frame()
    external_cameras: Dict[str, Any] = {}
    for opt in optics:
        ned = _to_cesium_airsim_ned(frame.geodetic_to_ned(*opt.position))
        external_cameras[f"Optical_{opt.id}"] = {
            "X": round(float(ned[0]), 3),
            "Y": round(float(ned[1]), 3),
            "Z": round(float(ned[2]), 3),
            "Pitch": float(opt.boresight_el_deg),
            "Roll": 0.0,
            "Yaw": float(opt.boresight_az_deg) - 90.0,
            "CaptureSettings": _capture_settings(opt, camera_pixels),
        }

    overview = overview_camera_geometry(scene)
    external_cameras[OVERVIEW_CAMERA_NAME] = {
        "X": float(overview["center_east_m"]),
        "Y": -float(overview["center_north_m"]),
        "Z": -float(overview["height_m"]),
        "Pitch": -90.0,
        "Roll": 0.0,
        # Cesium-adapted AirSim axes are East/South/Down. Yaw -90 keeps
        # geographic north at the top and east at the right of the image.
        "Yaw": -90.0,
        "CaptureSettings": [{
            "ImageType": IMAGE_TYPE["Scene"],
            "Width": int(overview["width"]),
            "Height": int(overview["height"]),
            "FOV_Degrees": float(overview["hfov_deg"]),
        }],
    }

    # ---- 目标 -> 载具 ----
    vehicles: Dict[str, Any] = {}
    for i, t in enumerate(scene.targets, start=1):
        name = f"UAV{i}"
        wp0 = t.waypoints[0] if t.waypoints else scene.center
        # 载具初始位置用局部 NED（相对原点）
        ned = _to_cesium_airsim_ned(frame.geodetic_to_ned(*wp0))
        vehicles[name] = {
            "VehicleType": "SimpleFlight",
            "AutoCreate": True,
            "X": round(float(ned[0]), 3),
            "Y": round(float(ned[1]), 3),
            "Z": round(float(ned[2]), 3),
            "DefaultVehicleState": "Armed",
        }

    settings = {
        "SeeDocsAt": "https://microsoft.github.io/AirSim/settings/",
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
        "ExternalCameras": external_cameras,
        "Vehicles": vehicles,
    }
    return settings


def build_bridge_meta(scene: Scene) -> Dict[str, Any]:
    """给 optical_capture.py 用的元数据：相机内外参、RTSP 地址、传感器站址。"""
    frame = scene.frame()
    meta = {"projectname": scene.projectname, "batch": scene.batch,
            "origin": scene.center,
            "origin_ned_hint": "AirSim UE axes adapted to Cesium: [E, -N, D]",
            "sensors": [], "targets": []}
    for s in scene.sensors:
        ned = _to_cesium_airsim_ned(frame.geodetic_to_ned(*s.position))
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
        meta["targets"].append({
            "id": t.id, "model": t.model, "class_cn": t.class_cn,
            "ue_vehicle_type": "SimpleFlight",
            "waypoints": t.waypoints,
            "speed_mps": t.speed_mps,
            "max_accel": t.max_accel,
            "start_offset_s": t.start_offset_s,
            "optical_size_m": list(t.optical.size_m),
        })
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
