# -*- coding: utf-8 -*-
"""Capture a clean UE scene for the physical-world page.

This bridge deliberately does not load targets or sensors. It only moves the
external overview camera and publishes the raw Scene image, so perception
overlays can never leak into the physical-world view.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import sys
import time
from datetime import datetime

import numpy as np

if __package__ in (None, ""):
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from ue_runtime.optical_capture import _import_airsim, _response_array  # noqa: E402
from ue_runtime.build_settings import OVERVIEW_CAMERA_NAME, overview_camera_geometry  # noqa: E402
from simgen.scene import Scene  # noqa: E402


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="milliseconds")


def _replace_with_retry(temp: str, path: str, attempts: int = 24) -> bool:
    """Windows may briefly lock the previous JPEG while the browser reads it."""
    for attempt in range(attempts):
        try:
            os.replace(temp, path)
            return True
        except PermissionError:
            if attempt + 1 < attempts:
                time.sleep(0.04 + attempt * 0.01)
    try:
        os.remove(temp)
    except OSError:
        pass
    return False


def _write(path: str, value: dict) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    temp = path + ".tmp"
    with open(temp, "w", encoding="utf-8") as handle:
        json.dump(value, handle, ensure_ascii=False, indent=2)
    _replace_with_retry(temp, path)


def _read(path: str, default: dict) -> dict:
    try:
        with open(path, "r", encoding="utf-8") as handle:
            value = json.load(handle)
        return value if isinstance(value, dict) else default
    except (OSError, ValueError):
        return default


class PhysicalPublisher:
    def __init__(self, scene: Scene, out_dir: str, status_path: str,
                 control_path: str, physical_control_path: str) -> None:
        try:
            import cv2
        except Exception as exc:
            raise RuntimeError("物理世界画面需要 opencv-python") from exc
        self.cv2 = cv2
        self.airsim = _import_airsim()
        self.scene = scene
        self.out_dir = os.path.abspath(out_dir)
        self.status_path = os.path.abspath(status_path)
        self.control_path = os.path.abspath(control_path)
        self.physical_control_path = os.path.abspath(physical_control_path)
        self.geometry = overview_camera_geometry(scene)
        self.client = self.airsim.MultirotorClient(ip="127.0.0.1", port=41451)
        self.client.confirmConnection()
        self.offset = self._world_offset()

    def _world_offset(self) -> np.ndarray:
        for name in ("AirSimOrigin", "BeijingCesiumWorldTerrain"):
            try:
                p = self.client.simGetObjectPose(name).position
                result = np.array([p.x_val, p.y_val, p.z_val], dtype=float)
                if np.all(np.isfinite(result)):
                    return result
            except Exception:
                pass
        return np.zeros(3, dtype=float)

    def _camera(self, view: str) -> dict:
        if view not in ("top", "north", "east", "south"):
            raise ValueError(f"未知物理世界视角：{view}")
        base = self.geometry
        height = float(base["height_m"])
        north = float(base["center_north_m"])
        east = float(base["center_east_m"])
        yaw = -90.0
        pitch = -90.0
        if view != "top":
            pitch = -56.0
            distance = height * 0.82
            # Camera positions use Cesium-adapted AirSim axes: [east, -north, up].
            if view == "north":
                y = -north - distance; x = east; yaw = 90.0
            elif view == "south":
                y = -north + distance; x = east; yaw = -90.0
            elif view == "east":
                x = east + distance; y = -north; yaw = 180.0
            else:
                x = east; y = -north
            position = [x, y, -height * 0.72]
        else:
            position = [east, -north, -height]
        return {"position": self.offset + np.asarray(position, dtype=float),
                "pitch": pitch, "yaw": yaw, "height": height,
                "zoom_percent": 100.0}

    def _capture(self, view: str) -> dict:
        camera = self._camera(view)
        pose = self.airsim.Pose(
            self.airsim.Vector3r(*(float(v) for v in camera["position"])),
            self.airsim.to_quaternion(math.radians(camera["pitch"]), 0.0,
                                       math.radians(camera["yaw"])),
        )
        self.client.simSetCameraPose(OVERVIEW_CAMERA_NAME, pose, external=True)
        responses = self.client.simGetImages([
            self.airsim.ImageRequest(OVERVIEW_CAMERA_NAME,
                                     self.airsim.ImageType.Scene, False, False)
        ], external=True)
        image = _response_array(responses[0]) if responses else None
        if image is None:
            raise RuntimeError("AirSim 尚未返回物理场景画面")
        if image.ndim == 2:
            image = self.cv2.cvtColor(image, self.cv2.COLOR_GRAY2BGR)
        ok, encoded = self.cv2.imencode(".jpg", image, [self.cv2.IMWRITE_JPEG_QUALITY, 90])
        if not ok:
            raise RuntimeError("物理场景 JPEG 编码失败")
        path = os.path.join(self.out_dir, "sensor_physical", f"{view}.jpg")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        temp = path + ".tmp"
        encoded.tofile(temp)
        replaced = _replace_with_retry(temp, path)
        # Keep the old endpoint as a top-view alias for existing bookmarks.
        if view == "top" and replaced:
            alias = os.path.join(self.out_dir, "sensor_physical", "visible.jpg")
            alias_temp = alias + ".tmp"
            encoded.tofile(alias_temp)
            _replace_with_retry(alias_temp, alias)
        captured_at = _now() if replaced else ""
        return {"ready": replaced, "error": "物理场景截图写入失败，已保留上一张截图" if not replaced else "",
                "last_frame": captured_at,
                "visible_url": f"/api/ue/frame/physical/{view}.jpg",
                "view": view, "zoom_steps": 0,
                "zoom_percent": camera["zoom_percent"],
                "height_m": round(camera["height"], 1),
                "width": self.geometry["width"], "height": self.geometry["height"]}

    def run(self) -> None:
        physical = {"ready": False, "visible_url": "/api/ue/frame/physical/top.jpg",
                    "views": {}}
        _write(self.status_path, {"ok": True, "state": "running",
                                  "projectname": self.scene.projectname,
                                  "mode": "physical", "physical": physical,
                                  "display_only": True})
        try:
            # The physical world is static in this page. Capture each fixed
            # camera once after AirSim is ready, then leave the UE process
            # alive without replacing image files on every polling cycle.
            capture_id = None
            while True:
                if _read(self.control_path, {}).get("stop"):
                    break
                capture_control = _read(self.physical_control_path, {})
                requested_id = capture_control.get("capture_id", 1)
                if requested_id != capture_id:
                    views = {view: self._capture(view)
                             for view in ("top", "north", "east", "south")}
                    capture_id = requested_id
                    physical = {
                        "ready": all(item.get("ready") for item in views.values()),
                        "error": "; ".join(
                            f"{view}: {item['error']}" for view, item in views.items()
                            if item.get("error")),
                        "captured_at": _now(),
                        "capture_id": capture_id,
                        "visible_url": views["top"]["visible_url"],
                        "views": views,
                        "width": self.geometry["width"],
                        "height": self.geometry["height"],
                        "height_m": self.geometry["height_m"],
                    }
                    _write(self.status_path, {"ok": physical["ready"], "state": "running",
                                              "projectname": self.scene.projectname,
                                              "mode": "physical", "physical": physical,
                                              "display_only": True, "updated_at": _now()})
                time.sleep(0.5)
        except Exception as exc:
            _write(self.status_path, {"ok": False, "state": "failed", "error": str(exc),
                                      "projectname": self.scene.projectname,
                                      "mode": "physical",
                                      "physical": {**physical, "error": str(exc)}})
            raise


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--scene", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--status", required=True)
    parser.add_argument("--control", required=True)
    parser.add_argument("--physical-control", required=True)
    args = parser.parse_args()
    PhysicalPublisher(Scene.load(os.path.abspath(args.scene)), args.out,
                      args.status, args.control, args.physical_control).run()


if __name__ == "__main__":
    main()
