# -*- coding: utf-8 -*-
"""Publish every GUI-configured AirSim optical view for the web console.

The process is display-only: it reads UE RGB/infrared images and writes a
small pair of rolling JPEG files per optical sensor.  It never replaces the
truth optical input used by the current fusion pipeline.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import sys
import time
from datetime import datetime
from typing import Any, Dict, List

import numpy as np

if __package__ in (None, ""):
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from ue_runtime.optical_capture import OpticalBridge, _response_array  # noqa: E402
from ue_runtime.build_settings import (  # noqa: E402
    OVERVIEW_CAMERA_NAME, overview_camera_geometry)
from simgen.scene import Scene  # noqa: E402


OVERVIEW_ZOOM_STEP = 1.2
OVERVIEW_MIN_ZOOM_STEPS = -12
OVERVIEW_MAX_ZOOM_STEPS = 12


def _iso_now() -> str:
    # 帧版本需保留毫秒，否则 2Hz 及以上的传感器在网页端
    # 会因同一秒内 URL 不变而少刷新一帧。
    return datetime.now().astimezone().isoformat(timespec="milliseconds")


def _safe_token(value: Any) -> str:
    token = re.sub(r"[^0-9A-Za-z_-]+", "_", str(value)).strip("_")
    return token or "optical"


def _replace_with_retry(temp: str, path: str) -> None:
    for attempt in range(8):
        try:
            os.replace(temp, path)
            return
        except PermissionError:
            if attempt == 7:
                raise
            time.sleep(0.025 * (attempt + 1))


def _atomic_json(path: str, value: Dict[str, Any]) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    temp = path + ".tmp"
    with open(temp, "w", encoding="utf-8") as handle:
        json.dump(value, handle, ensure_ascii=False, indent=2)
    _replace_with_retry(temp, path)


def _atomic_jpeg(cv2, path: str, image: np.ndarray) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    ok, encoded = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, 88])
    if not ok:
        raise RuntimeError(f"JPEG 编码失败: {path}")
    temp = path + ".tmp"
    encoded.tofile(temp)
    _replace_with_retry(temp, path)


def _draw_views(cv2, rgb_resp, ir_resp, detections: List[Dict[str, Any]],
                sensor_name: str, timestamp: str) -> tuple[np.ndarray, np.ndarray]:
    rgb = _response_array(rgb_resp)
    infrared = _response_array(ir_resp)
    if rgb is None or infrared is None:
        raise RuntimeError("AirSim 返回了空光学帧")
    rgb = rgb.copy()
    if rgb.ndim == 2:
        rgb = cv2.cvtColor(rgb, cv2.COLOR_GRAY2BGR)

    if infrared.ndim == 3:
        gray = infrared[:, :, 0].copy()
    else:
        gray = infrared.copy()
    lo, hi = int(gray.min()), int(gray.max())
    if hi > lo:
        gray = ((gray.astype(np.float32) - lo) * (255.0 / (hi - lo))).astype(np.uint8)
    else:
        gray = np.zeros_like(gray, dtype=np.uint8)
    infrared_view = cv2.applyColorMap(gray, cv2.COLORMAP_INFERNO)
    if infrared_view.shape[:2] != rgb.shape[:2]:
        infrared_view = cv2.resize(infrared_view, (rgb.shape[1], rgb.shape[0]))

    for detection in detections:
        x1, y1, x2, y2 = (int(round(v)) for v in detection["bbox"])
        cx = int(round(detection["location"][0]))
        cy = int(round(detection["location"][1]))
        half = max(18, abs(x2 - x1) // 2, abs(y2 - y1) // 2)
        p1 = (max(0, cx - half), max(0, cy - half))
        p2 = (min(rgb.shape[1] - 1, cx + half),
              min(rgb.shape[0] - 1, cy + half))
        label = (f"UAV{detection['id']}  "
                 f"{detection['range_m'] / 1000.0:.2f} km")
        for image, color in ((rgb, (30, 240, 50)),
                             (infrared_view, (255, 255, 255))):
            cv2.rectangle(image, p1, p2, color, 2, cv2.LINE_AA)
            cv2.putText(image, label, (p1[0], max(24, p1[1] - 8)),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.65, color, 2,
                        cv2.LINE_AA)

    cv2.putText(rgb, f"{sensor_name}  VISIBLE  {timestamp}", (18, 34),
                cv2.FONT_HERSHEY_SIMPLEX, 0.72, (30, 220, 60), 2,
                cv2.LINE_AA)
    cv2.putText(infrared_view,
                f"{sensor_name}  INFRARED  targets={len(detections)}",
                (18, 34), cv2.FONT_HERSHEY_SIMPLEX, 0.72,
                (255, 255, 255), 2, cv2.LINE_AA)
    return rgb, infrared_view


class GuiOpticalPublisher:
    def __init__(self, scene: Scene, out_dir: str, status_path: str):
        try:
            import cv2
        except Exception as exc:
            raise RuntimeError("GUI 光学视角需要 opencv-python") from exc
        self.cv2 = cv2
        self.scene = scene
        self.out_dir = os.path.abspath(out_dir)
        self.status_path = os.path.abspath(status_path)
        self.started_at = _iso_now()
        self.bridges: List[OpticalBridge] = []
        self.rows: Dict[str, Dict[str, Any]] = {}
        self.overview_base_geometry = overview_camera_geometry(scene)
        self.overview_geometry = dict(self.overview_base_geometry)
        self.overview_control_path = os.path.join(
            os.path.dirname(self.status_path), "overview_control.json")
        self.overview_zoom_steps = 0
        self.overview_pan_e = 0.0
        self.overview_pan_n = 0.0
        self.overview_yaw_deg = 0.0
        self.overview_tilt_deg = 0.0
        self.overview_trails: Dict[int, List[np.ndarray]] = {}
        self.overview_targets: List[Dict[str, Any]] = []
        self.overview = {
            "camera": OVERVIEW_CAMERA_NAME,
            "ready": False,
            "error": "",
            "visible_url": "/api/ue/frame/overview/visible.jpg",
            **self.overview_geometry,
            "zoom_steps": 0,
            "zoom_percent": 100.0,
            "targets": [],
        }

        optics = scene.sensors_of("optical")
        if not optics:
            raise ValueError("当前 GUI 想定没有配置光学传感器")
        for opt in optics:
            token = _safe_token(opt.id)
            sensor_dir = os.path.join(self.out_dir, f"sensor_{token}")
            bridge = OpticalBridge(
                scene, sensor_id=str(opt.id), out_dir=sensor_dir,
                cv2=cv2, display=False, camera_height_offset_m=0.0)
            self.bridges.append(bridge)
            self.rows[str(opt.id)] = {
                "id": str(opt.id), "token": token, "kind": "optical", "name": opt.name,
                "camera": bridge.camera,
                "position": [float(v) for v in opt.position],
                "resolution": [int(v) for v in opt.resolution],
                "hfov_deg": float(opt.hfov_deg),
                "fov_el_deg": float(opt.fov_el_deg),
                "range_km": float(opt.range_km),
                "update_hz": float(opt.update_hz),
                "boresight_az_deg": float(opt.boresight_az_deg),
                "boresight_el_deg": float(opt.boresight_el_deg),
                "auto_track": True,
                "track_id": opt.track_id,
                "visible_url": f"/api/ue/frame/{token}/visible.jpg",
                "infrared_url": f"/api/ue/frame/{token}/infrared.jpg",
                "ready": False,
            }

        frame = scene.frame()
        self.overview_sensors = []
        for sensor in scene.sensors:
            ned = frame.geodetic_to_ned(*sensor.position)
            self.overview_sensors.append({
                "id": str(sensor.id), "kind": sensor.kind,
                "name": sensor.name or f"{sensor.kind}_{sensor.id}",
                "range_km": float(sensor.range_km),
                "ned": np.asarray(ned, dtype=float),
            })

    def _sync_overview_zoom(self) -> None:
        """Apply the latest UI zoom + WASD pan + Q/E yaw + Z/C tilt."""
        try:
            with open(self.overview_control_path, "r", encoding="utf-8") as handle:
                control = json.load(handle)
            requested = int(control.get("zoom_steps", 0))
            pan_e = float(control.get("pan_east_m", 0.0) or 0.0)
            pan_n = float(control.get("pan_north_m", 0.0) or 0.0)
            yaw_deg = float(control.get("view_yaw_deg", 0.0) or 0.0)
            tilt_deg = float(control.get("view_tilt_deg", 0.0) or 0.0)
        except (FileNotFoundError, json.JSONDecodeError, OSError, TypeError, ValueError):
            requested, pan_e, pan_n = 0, 0.0, 0.0
            yaw_deg, tilt_deg = 0.0, 0.0
        requested = max(OVERVIEW_MIN_ZOOM_STEPS,
                        min(OVERVIEW_MAX_ZOOM_STEPS, requested))
        pan_e = max(-3000.0, min(3000.0, pan_e))
        pan_n = max(-3000.0, min(3000.0, pan_n))
        yaw_deg = (yaw_deg + 180.0) % 360.0 - 180.0
        tilt_deg = max(0.0, min(60.0, tilt_deg))
        base_height = float(self.overview_base_geometry["height_m"])
        zoom_ratio = OVERVIEW_ZOOM_STEP ** requested
        height_m = base_height / zoom_ratio
        actual_zoom_ratio = base_height / height_m
        if (requested == self.overview_zoom_steps
                and math.isclose(pan_e, self.overview_pan_e, abs_tol=1e-6)
                and math.isclose(pan_n, self.overview_pan_n, abs_tol=1e-6)
                and math.isclose(yaw_deg, self.overview_yaw_deg, abs_tol=1e-6)
                and math.isclose(tilt_deg, self.overview_tilt_deg, abs_tol=1e-6)
                and math.isclose(height_m, float(self.overview_geometry["height_m"]),
                                 rel_tol=1e-9)):
            return

        self.overview_zoom_steps = requested
        self.overview_pan_e, self.overview_pan_n = pan_e, pan_n
        self.overview_yaw_deg, self.overview_tilt_deg = yaw_deg, tilt_deg
        hfov = math.radians(float(self.overview_base_geometry["hfov_deg"]))
        vfov = math.radians(float(self.overview_base_geometry["vfov_deg"]))
        self.overview_geometry.update({
            "height_m": round(height_m, 3),
            "ground_width_m": round(2.0 * height_m * math.tan(hfov / 2.0), 3),
            "ground_height_m": round(2.0 * height_m * math.tan(vfov / 2.0), 3),
            "center_east_m": round(float(
                self.overview_base_geometry["center_east_m"]) + pan_e, 3),
            "center_north_m": round(float(
                self.overview_base_geometry["center_north_m"]) + pan_n, 3),
        })
        manual = bool(requested) or bool(pan_e) or bool(pan_n) or bool(yaw_deg) or bool(tilt_deg)
        self.overview.update({
            "height_m": self.overview_geometry["height_m"],
            "ground_width_m": self.overview_geometry["ground_width_m"],
            "ground_height_m": self.overview_geometry["ground_height_m"],
            "center_east_m": self.overview_geometry["center_east_m"],
            "center_north_m": self.overview_geometry["center_north_m"],
            "zoom_steps": requested,
            "zoom_percent": round(100.0 * actual_zoom_ratio, 1),
            "view_yaw_deg": round(yaw_deg, 1),
            "view_tilt_deg": round(tilt_deg, 1),
            "fit_mode": "manual_view" if manual else "scenario_content",
        })

    def _cine_lock_active(self) -> bool:
        """电影录制脚本通过控制文件声明独占俯视相机。"""
        try:
            with open(self.overview_control_path, "r", encoding="utf-8") as handle:
                return bool(json.load(handle).get("cine_lock"))
        except (FileNotFoundError, json.JSONDecodeError, OSError, ValueError):
            return False

    def _status(self, state: str = "running", error: str = "") -> Dict[str, Any]:
        return {
            "ok": state == "running", "state": state, "error": error,
            "projectname": self.scene.projectname,
            "city": "北京", "started_at": self.started_at,
            "updated_at": _iso_now(),
            "sensor_count": len(self.bridges),
            "target_count": len(self.scene.targets),
            "sensors": list(self.rows.values()),
            "overview": {**self.overview, "targets": self.overview_targets},
            "display_only": True,
            "fusion_optical_source": "truth",
        }

    def _overview_pixel(self, ned: np.ndarray, width: int,
                        height: int) -> tuple[int, int]:
        ground_w = float(self.overview_geometry["ground_width_m"])
        ground_h = float(self.overview_geometry["ground_height_m"])
        center_e = float(self.overview_geometry["center_east_m"])
        center_n = float(self.overview_geometry["center_north_m"])
        # 视图旋转 ψ(正=画面内容逆时针): 屏幕坐标随相机 yaw 一起旋转, 保持图钉贴合地面。
        yaw = math.radians(self.overview_yaw_deg)
        cos_y, sin_y = math.cos(yaw), math.sin(yaw)
        u = float(ned[1]) - center_e          # 东向偏移 -> 未旋转屏 x
        v = center_n - float(ned[0])         # 北向偏移 -> 未旋转屏 -y(北=上)
        x = width / 2.0 + (u * cos_y + v * sin_y) / ground_w * width
        y = height / 2.0 + (v * cos_y - u * sin_y) / ground_h * height
        return int(round(x)), int(round(y))

    def _draw_overview(self, image: np.ndarray,
                       targets: Dict[int, np.ndarray]) -> np.ndarray:
        cv2 = self.cv2
        view = image.copy()
        if view.ndim == 2:
            view = cv2.cvtColor(view, cv2.COLOR_GRAY2BGR)
        height, width = view.shape[:2]
        ground_w = float(self.overview_geometry["ground_width_m"])
        meters_per_px = ground_w / max(1, width)

        # 斜视模式: 俯视叠加图层不再成立, 仅保留标题栏 (无人机模型仍在 UE 画面中)。
        if self.overview_tilt_deg > 0.5:
            header = view.copy()
            cv2.rectangle(header, (0, 0), (width, 54), (7, 16, 27), -1)
            cv2.addWeighted(header, 0.78, view, 0.22, 0.0, view)
            cv2.putText(view,
                        f"UE OBLIQUE VIEW  |  {self.scene.projectname}  |  "
                        f"yaw {self.overview_yaw_deg:+.0f} deg  tilt {self.overview_tilt_deg:.0f} deg",
                        (18, 35), cv2.FONT_HERSHEY_SIMPLEX, 0.72,
                        (235, 244, 251), 2, cv2.LINE_AA)
            self.overview_targets = []
            return view
        sensor_colors = {
            "active_radar": (245, 168, 45),
            "passive_radar": (184, 96, 226),
            "optical": (58, 205, 102),
            "acoustic": (69, 198, 236),
        }
        sensor_codes = {
            "active_radar": "RADAR", "passive_radar": "PASSIVE",
            "optical": "OPTICAL", "acoustic": "ACOUSTIC",
        }

        # Detection envelopes are translucent so the UE scene remains legible.
        range_layer = view.copy()
        for sensor in self.overview_sensors:
            center = self._overview_pixel(sensor["ned"], width, height)
            radius = int(round(sensor["range_km"] * 1000.0 / meters_per_px))
            if radius < max(width, height) * 4:
                cv2.circle(range_layer, center, max(1, radius),
                           sensor_colors.get(sensor["kind"], (190, 190, 190)),
                           2, cv2.LINE_AA)
        cv2.addWeighted(range_layer, 0.36, view, 0.64, 0.0, view)

        # Keep a short rolling trail so movement reads clearly from the top view.
        for target_id, ned in targets.items():
            trail = self.overview_trails.setdefault(int(target_id), [])
            if not trail or float(np.linalg.norm(ned - trail[-1])) >= 0.25:
                trail.append(np.asarray(ned, dtype=float).copy())
                del trail[:-180]
            points = np.asarray([
                self._overview_pixel(row, width, height) for row in trail
            ], dtype=np.int32)
            if len(points) >= 2:
                cv2.polylines(view, [points], False, (40, 90, 245),
                              3, cv2.LINE_AA)

        for sensor in self.overview_sensors:
            x, y = self._overview_pixel(sensor["ned"], width, height)
            if not (0 <= x < width and 0 <= y < height):
                continue
            color = sensor_colors.get(sensor["kind"], (210, 210, 210))
            cv2.circle(view, (x, y), 8, (15, 23, 34), -1, cv2.LINE_AA)
            cv2.circle(view, (x, y), 6, color, -1, cv2.LINE_AA)
            label = f"{sensor_codes.get(sensor['kind'], 'SENSOR')} {sensor['id']}"
            cv2.putText(view, label, (x + 11, y - 8),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.48, (255, 255, 255),
                        2, cv2.LINE_AA)

        target_specs = {int(target.id): target for target in self.scene.targets}
        target_rows = []
        for target_id, ned in targets.items():
            x, y = self._overview_pixel(ned, width, height)
            spec = target_specs.get(int(target_id))
            altitude_m = float(self.scene.center[2]) - float(ned[2])
            target_rows.append({
                "id": int(target_id),
                "name": spec.name if spec else f"UAV{target_id}",
                "model": spec.model if spec else "quadrotor",
                "north_m": round(float(ned[0]), 1),
                "east_m": round(float(ned[1]), 1),
                "altitude_m": round(altitude_m, 1),
                "speed_mps": float(spec.speed_mps) if spec else None,
            })
            if not (0 <= x < width and 0 <= y < height):
                continue
            cv2.circle(view, (x, y), 11, (255, 255, 255), -1, cv2.LINE_AA)
            cv2.circle(view, (x, y), 8, (35, 48, 228), -1, cv2.LINE_AA)
            cv2.putText(view, f"UAV{target_id}  ALT {altitude_m:.0f}m",
                        (x + 14, y + 5), cv2.FONT_HERSHEY_SIMPLEX, 0.58,
                        (255, 255, 255), 2, cv2.LINE_AA)
        self.overview_targets = target_rows

        # Stable orientation and scale cues make the frame usable like a map.
        header = view.copy()
        cv2.rectangle(header, (0, 0), (width, 54), (7, 16, 27), -1)
        cv2.addWeighted(header, 0.78, view, 0.22, 0.0, view)
        coverage_km = float(self.overview_geometry["ground_width_m"]) / 1000.0
        cv2.putText(view,
                    f"UE SCENE OVERVIEW  |  {self.scene.projectname}  |  {coverage_km:.1f} km",
                    (18, 35), cv2.FONT_HERSHEY_SIMPLEX, 0.72,
                    (235, 244, 251), 2, cv2.LINE_AA)
        north_x, north_y = width - 58, 92
        yaw_rad = math.radians(self.overview_yaw_deg)
        dir_x, dir_y = -math.sin(yaw_rad), -math.cos(yaw_rad)
        tip = (north_x, north_y)
        base = (int(round(north_x - 42 * dir_x)), int(round(north_y - 42 * dir_y)))
        cv2.arrowedLine(view, base, tip, (255, 255, 255), 3, cv2.LINE_AA,
                        tipLength=0.28)
        cv2.putText(view, "N",
                    (int(round(north_x + 10 * dir_x - 7)),
                     int(round(north_y + 10 * dir_y - 9))),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.72, (255, 255, 255),
                    2, cv2.LINE_AA)

        desired = ground_w * 0.16
        steps = (100, 200, 500, 1000, 2000, 5000, 10000, 20000, 50000)
        scale_m = max((step for step in steps if step <= desired), default=100)
        scale_px = int(round(scale_m / meters_per_px))
        x0, y0 = 24, height - 26
        cv2.line(view, (x0, y0), (x0 + scale_px, y0),
                 (255, 255, 255), 4, cv2.LINE_AA)
        cv2.line(view, (x0, y0 - 6), (x0, y0 + 6),
                 (255, 255, 255), 2, cv2.LINE_AA)
        cv2.line(view, (x0 + scale_px, y0 - 6), (x0 + scale_px, y0 + 6),
                 (255, 255, 255), 2, cv2.LINE_AA)
        scale_label = f"{scale_m / 1000:g} km" if scale_m >= 1000 else f"{scale_m} m"
        cv2.putText(view, scale_label, (x0, y0 - 11),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.52, (255, 255, 255),
                    2, cv2.LINE_AA)
        return view

    def _capture_overview(self, targets: Dict[int, np.ndarray]) -> None:
        self._sync_overview_zoom()
        bridge = self.bridges[0]
        airsim = bridge.airsim
        height_m = float(self.overview_geometry["height_m"])
        center_e = float(self.overview_geometry["center_east_m"])
        center_n = float(self.overview_geometry["center_north_m"])
        world_position = bridge.world_offset_ned + np.array(
            [center_e, -center_n, -height_m], dtype=float)
        pose = airsim.Pose(
            airsim.Vector3r(*(float(v) for v in world_position)),
            airsim.to_quaternion(math.radians(-90.0 + self.overview_tilt_deg),
                                 0.0,
                                 math.radians(-90.0 + self.overview_yaw_deg)),
        )
        bridge.client.simSetCameraPose(OVERVIEW_CAMERA_NAME, pose, external=True)
        responses = bridge.client.simGetImages([
            airsim.ImageRequest(OVERVIEW_CAMERA_NAME, airsim.ImageType.Scene,
                                False, False)
        ], external=True)
        image = _response_array(responses[0]) if responses else None
        if image is None:
            raise RuntimeError("AirSim 顶视相机尚未返回画面")
        view = self._draw_overview(image, targets)
        path = os.path.join(self.out_dir, "sensor_overview", "visible.jpg")
        _atomic_jpeg(self.cv2, path, view)
        self.overview.update({
            "ready": True, "error": "", "last_frame": _iso_now(),
        })

    def _choose_target(self, bridge: OpticalBridge,
                       targets: Dict[int, np.ndarray]) -> tuple[int, np.ndarray]:
        requested = bridge.opt.track_id
        if requested is not None and int(requested) in targets:
            return int(requested), targets[int(requested)]
        return min(targets.items(),
                   key=lambda item: float(np.linalg.norm(
                       item[1] - bridge.cam_geo_ned)))

    def run(self) -> None:
        due = {str(b.opt.id): 0.0 for b in self.bridges}
        overview_due = 0.0
        target_specs = {int(t.id): t for t in self.scene.targets}
        _atomic_json(self.status_path, self._status("running"))
        try:
            while True:
                now = time.monotonic()
                if self._cine_lock_active():
                    # 电影录制期间让出 GPU: 跳过全部相机采集, 只保持状态心跳
                    # (四旋翼航迹由 drive_targets 独立进程继续驱动)
                    time.sleep(0.5)
                    _atomic_json(self.status_path, self._status("running"))
                    continue
                captured = False
                overview_targets: Dict[int, np.ndarray] = {}
                for bridge in self.bridges:
                    sensor_id = str(bridge.opt.id)
                    if now + 1e-6 < due[sensor_id]:
                        continue
                    targets = bridge.live_targets()
                    if not targets:
                        raise RuntimeError("UE 中没有可跟踪的四旋翼")
                    if not overview_targets:
                        overview_targets = targets
                    target_id, target_ned = self._choose_target(bridge, targets)
                    pitch_deg, yaw_deg = bridge.point_at(target_ned)
                    responses = bridge.capture_ready(timeout_s=8.0)
                    detections = bridge.project_targets(
                        targets, pitch_deg, yaw_deg)
                    timestamp = datetime.now().strftime("%H:%M:%S.%f")[:-3]
                    rgb, infrared = _draw_views(
                        self.cv2, responses[0], responses[1], detections,
                        bridge.opt.name or f"Optical_{sensor_id}", timestamp)

                    token = self.rows[sensor_id]["token"]
                    sensor_dir = os.path.join(self.out_dir, f"sensor_{token}")
                    _atomic_jpeg(self.cv2, os.path.join(sensor_dir, "visible.jpg"), rgb)
                    _atomic_jpeg(self.cv2, os.path.join(sensor_dir, "infrared.jpg"), infrared)

                    distance_m = float(np.linalg.norm(
                        target_ned - bridge.cam_geo_ned))
                    target = target_specs.get(int(target_id))
                    self.rows[sensor_id].update({
                        "ready": True, "last_frame": _iso_now(),
                        "tracking_target": {
                            "id": int(target_id),
                            "name": target.name if target else f"UAV{target_id}",
                            "model": target.model if target else "quadrotor",
                            "speed_mps": float(target.speed_mps) if target else None,
                            "max_accel": float(target.max_accel) if target else None,
                            "start_offset_s": (float(target.start_offset_s)
                                               if target else None),
                            "waypoint_count": (len(target.waypoints)
                                               if target else None),
                            "size_m": ([float(v) for v in target.optical.size_m]
                                       if target else None),
                            "range_m": round(distance_m, 2),
                        },
                        "detections": len(detections),
                    })
                    hz = max(0.2, float(bridge.opt.update_hz))
                    due[sensor_id] = time.monotonic() + 1.0 / hz
                    captured = True
                    _atomic_json(self.status_path, self._status("running"))
                if now + 1e-6 >= overview_due:
                    if self._cine_lock_active():
                        # 电影录制期间外部脚本独占俯视相机, 跳过采集避免位姿冲突
                        overview_due = time.monotonic() + 1.0
                    else:
                        if not overview_targets:
                            overview_targets = self.bridges[0].live_targets()
                        try:
                            self._capture_overview(overview_targets)
                        except Exception as exc:
                            self.overview["error"] = str(exc)
                            self.overview["ready"] = False
                        overview_due = time.monotonic() + 0.5
                        captured = True
                        _atomic_json(self.status_path, self._status("running"))
                if not captured:
                    time.sleep(0.01)
        except KeyboardInterrupt:
            _atomic_json(self.status_path, self._status("stopped"))
        except Exception as exc:
            _atomic_json(self.status_path, self._status("failed", str(exc)))
            raise


def main() -> None:
    parser = argparse.ArgumentParser(
        description="将 GUI 配置的全部 UE 光学第一视角发布到网页")
    parser.add_argument("--scene", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--status", required=True)
    args = parser.parse_args()
    scene = Scene.load(args.scene)
    GuiOpticalPublisher(scene, args.out, args.status).run()


if __name__ == "__main__":
    main()
