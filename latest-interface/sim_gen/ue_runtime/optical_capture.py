# -*- coding: utf-8 -*-
"""Capture RGB and infrared frames from a fixed AirSim optical station."""
from __future__ import annotations

import argparse
import json
import math
import os
import sys
import time
from typing import Any, Dict, List

import numpy as np

if __package__ in (None, ""):
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from simgen.clock import SimClock, now_ts17  # noqa: E402
from simgen.geo import LocalFrame, enu_to_az_el  # noqa: E402
from simgen.messages import build_optical  # noqa: E402
from simgen.scene import Scene  # noqa: E402


def _import_airsim():
    try:
        import airsim
        return airsim
    except Exception:
        pass
    try:
        import cosysairsim as airsim
        return airsim
    except Exception as exc:
        raise RuntimeError(
            "AirSim Python 客户端未安装。UE4.27 请执行: pip install airsim==1.8.1"
        ) from exc


def _euler_to_quat(airsim, pitch_deg: float, yaw_deg: float):
    return airsim.to_quaternion(math.radians(pitch_deg), 0.0, math.radians(yaw_deg))


def _response_array(resp) -> np.ndarray | None:
    if not resp or resp.width <= 0 or resp.height <= 0:
        return None
    raw = np.frombuffer(resp.image_data_uint8, dtype=np.uint8)
    pixels = int(resp.width) * int(resp.height)
    if raw.size == pixels:
        return raw.reshape(resp.height, resp.width)
    if raw.size == pixels * 3:
        return raw.reshape(resp.height, resp.width, 3)
    if raw.size == pixels * 4:
        return raw.reshape(resp.height, resp.width, 4)[:, :, :3]
    return None


def _to_cesium_airsim_ned(ned: np.ndarray) -> np.ndarray:
    """Convert geographic NED to the UE axes used by Cesium (East/South/Up)."""
    return np.array([ned[1], -ned[0], ned[2]], dtype=float)


def _from_cesium_airsim_ned(ned: np.ndarray) -> np.ndarray:
    """Convert AirSim's Cesium-adapted axes back to geographic NED."""
    return np.array([-ned[1], ned[0], ned[2]], dtype=float)


def _save_image(resp, path: str, cv2=None) -> str | None:
    image = _response_array(resp)
    if image is None:
        return None
    if cv2 is not None:
        # cv2.imwrite cannot reliably open non-ASCII Windows paths. Encode the
        # image first and let NumPy write the bytes through its Unicode-aware
        # file handling instead.
        extension = os.path.splitext(path)[1] or ".png"
        ok, encoded = cv2.imencode(extension, image)
        if not ok:
            return None
        try:
            encoded.tofile(path)
        except OSError:
            return None
        return os.path.basename(path)
    npy_path = os.path.splitext(path)[0] + ".npy"
    np.save(npy_path, image)
    return os.path.basename(npy_path)


class OpticalBridge:
    """AirSim external-camera bridge for RGB/IR and AA03 output."""

    def __init__(self, scene: Scene, camera: str | None = None,
                 out_dir: str = "output/ue_optical", message_out: str | None = None,
                 cv2=None, display: bool = False, display_scale: float = 0.5,
                 camera_height_offset_m: float = 0.0,
                 sensor_id: str | None = None):
        self.scene = scene
        self.airsim = _import_airsim()
        self.frame = LocalFrame(*scene.center)
        self.out_dir = os.path.abspath(out_dir)
        self.cv2 = cv2
        self.display = bool(display)
        self.display_scale = max(0.1, min(float(display_scale), 1.0))
        if self.display and self.cv2 is None:
            raise RuntimeError("实时画面需要 OpenCV，请执行: pip install opencv-python")
        os.makedirs(self.out_dir, exist_ok=True)

        optics = scene.sensors_of("optical")
        if not optics:
            raise ValueError("场景里没有 optical 传感器")
        if sensor_id is None:
            self.opt = optics[0]
        else:
            self.opt = next(
                (opt for opt in optics if str(opt.id) == str(sensor_id)), None)
            if self.opt is None:
                available = ", ".join(str(opt.id) for opt in optics)
                raise ValueError(
                    f"找不到光学传感器 {sensor_id}，可用 ID: {available}")
        self.message_out = message_out or os.path.join(self.out_dir, "AA03_ue.jsonl")
        self.camera = camera or f"Optical_{self.opt.id}"
        self.hfov_deg = float(self.opt.hfov_deg)
        width, height = (int(v) for v in self.opt.resolution)
        self.vfov_deg = 2.0 * math.degrees(math.atan(
            math.tan(math.radians(self.hfov_deg) / 2.0) * height / width))
        # Scene sensor coordinates describe a ground site.  Put the UE-only
        # camera on a short optical mast so Cesium terrain cannot enclose and
        # occlude the SceneCapture component after nearby tiles finish loading.
        # This offset is visual only; the truth/fusion sensor position remains
        # exactly the one stored in the scenario.
        self.camera_height_offset_m = max(0.0, float(camera_height_offset_m))
        self.cam_geo_ned = self.frame.geodetic_to_ned(*self.opt.position)
        self.cam_geo_ned[2] -= self.camera_height_offset_m
        self.cam_ned = _to_cesium_airsim_ned(self.cam_geo_ned)
        self.target_spawn_ned: Dict[int, np.ndarray] = {}
        for target in scene.targets:
            wp0 = target.waypoints[0] if target.waypoints else scene.center
            self.target_spawn_ned[target.id] = _to_cesium_airsim_ned(
                self.frame.geodetic_to_ned(*wp0))

        self.client = self.airsim.MultirotorClient(ip="127.0.0.1", port=41451)
        self.client.confirmConnection()
        self.world_offset_ned = self._detect_world_offset()
        self._configure_infrared_ids()

    def _detect_world_offset(self) -> np.ndarray:
        """Find the Cesium world offset introduced by Unreal world rebasing."""
        for actor_name in ("AirSimOrigin", "BeijingCesiumWorldTerrain"):
            try:
                position = self.client.simGetObjectPose(actor_name).position
                offset = np.array(
                    [position.x_val, position.y_val, position.z_val], dtype=float)
                if np.all(np.isfinite(offset)):
                    return offset
            except Exception:
                pass

        # Generic AirSim fallback: a freshly spawned external camera contains
        # the world offset plus its configured scene-local position.
        try:
            position = self.client.simGetCameraInfo(
                self.camera, external=True).pose.position
            offset = (np.array(
                [position.x_val, position.y_val, position.z_val], dtype=float)
                      - self.cam_ned)
            if np.all(np.isfinite(offset)):
                return offset
        except Exception:
            pass
        return np.zeros(3, dtype=float)

    def _configure_infrared_ids(self) -> None:
        """Make quadrotors bright in AirSim's semantic infrared renderer."""
        try:
            background_ok = self.client.simSetSegmentationObjectID(r".*", 20, True)
            target_ok = self.client.simSetSegmentationObjectID(
                r"^UAV[0-9]+$", 240, True)

            # AirSim 1.8.1 lower-cases owner names internally in the getter,
            # so the lookup must also be lower-case.  Verifying every vehicle
            # keeps a failed semantic/infrared setup visible to the operator.
            ids = {
                f"UAV{index}": self.client.simGetSegmentationObjectID(
                    f"uav{index}")
                for index, _ in enumerate(self.scene.targets, start=1)
            }
            invalid = {name: object_id for name, object_id in ids.items()
                       if object_id != 240}
            if not background_ok or not target_ok or invalid:
                raise RuntimeError(
                    "红外语义标记失败: "
                    f"background={background_ok}, targets={target_ok}, ids={ids}"
                )
            print(f"[AirSim] 红外语义标记已核验: 背景=20, 四旋翼={ids}")
        except Exception as exc:
            raise RuntimeError("无法配置 AirSim 红外目标标记") from exc

    def set_camera(self, pitch_deg: float, yaw_deg: float) -> None:
        a = self.airsim
        world_position = self.world_offset_ned + self.cam_ned
        pos = a.Vector3r(*(float(v) for v in world_position))
        pose = a.Pose(pos, _euler_to_quat(a, pitch_deg, yaw_deg))
        self.client.simSetCameraPose(self.camera, pose, external=True)

    def live_targets(self) -> Dict[int, np.ndarray]:
        states: Dict[int, np.ndarray] = {}
        for index, target in enumerate(self.scene.targets, start=1):
            try:
                p = self.client.getMultirotorState(
                    vehicle_name=f"UAV{index}").kinematics_estimated.position
                world_ned = (np.array([p.x_val, p.y_val, p.z_val], dtype=float)
                             + self.target_spawn_ned[target.id])
                states[target.id] = _from_cesium_airsim_ned(
                    world_ned)
            except Exception:
                wp = target.waypoints[0] if target.waypoints else self.scene.center
                states[target.id] = self.frame.geodetic_to_ned(*wp)
        return states

    def point_at(self, target_ned: np.ndarray) -> tuple[float, float]:
        delta = np.asarray(target_ned, dtype=float) - self.cam_geo_ned
        az, el, _ = enu_to_az_el(np.array([delta[1], delta[0], -delta[2]]))
        target_el = float(el)
        camera_el = target_el
        if 0.0 < target_el <= self.vfov_deg:
            camera_el = target_el / 2.0
        self.set_camera(camera_el, float(az) - 90.0)
        return camera_el, float(az)

    def project_targets(self, targets: Dict[int, np.ndarray], pitch_deg: float,
                        yaw_deg: float) -> List[Dict[str, Any]]:
        w, h = (int(v) for v in self.opt.resolution)
        focal_px = (w / 2.0) / math.tan(math.radians(self.hfov_deg) / 2.0)
        az = math.radians(yaw_deg)
        el = math.radians(pitch_deg)
        forward = np.array([
            math.cos(el) * math.sin(az),
            math.cos(el) * math.cos(az),
            math.sin(el),
        ])
        up = np.array([0.0, 0.0, 1.0])
        right = np.cross(forward, up)
        if np.linalg.norm(right) < 1e-9:
            right = np.array([1.0, 0.0, 0.0])
        right /= np.linalg.norm(right)
        camera_up = np.cross(right, forward)

        detections: List[Dict[str, Any]] = []
        specs = {target.id: target for target in self.scene.targets}
        for target_id, target_ned in targets.items():
            delta_ned = target_ned - self.cam_geo_ned
            delta_enu = np.array([delta_ned[1], delta_ned[0], -delta_ned[2]])
            depth = float(np.dot(delta_enu, forward))
            if depth <= 1.0:
                continue
            x_cam = float(np.dot(delta_enu, right))
            y_cam = float(np.dot(delta_enu, camera_up))
            x_px = w / 2.0 + focal_px * x_cam / depth
            y_px = h / 2.0 - focal_px * y_cam / depth
            if x_px < 0 or x_px >= w or y_px < 0 or y_px >= h:
                continue
            spec = specs[target_id]
            size = spec.optical.size_m
            width_px = max(1.0, float(size[0]) * focal_px / depth)
            height_px = max(1.0, float(size[2]) * focal_px / depth)
            target_az, target_el, _ = enu_to_az_el(delta_enu)
            detections.append({
                "location": [x_px, y_px],
                "id": int(target_id),
                "class": spec.model,
                "direction": [float(target_el), float(target_az)],
                "bbox": [x_px - width_px / 2.0, y_px - height_px / 2.0,
                         x_px + width_px / 2.0, y_px + height_px / 2.0],
                "width_px": width_px,
                "height_px": height_px,
                "range_m": float(np.linalg.norm(delta_ned)),
                "prob": min(0.99, 1.0 - math.exp(-height_px / 6.0)),
            })
        return detections

    def capture(self):
        a = self.airsim
        return self.client.simGetImages([
            a.ImageRequest(self.camera, a.ImageType.Scene, False, False),
            a.ImageRequest(self.camera, a.ImageType.Infrared, False, False),
        ], external=True)

    def capture_ready(self, timeout_s: float = 15.0):
        """Wait for both render targets to become ready after UE startup/pose changes."""
        deadline = time.monotonic() + max(0.1, float(timeout_s))
        last_status = "AirSim 未返回图像响应"
        while True:
            responses = self.capture()
            if len(responses) == 2:
                rgb = _response_array(responses[0])
                infrared = _response_array(responses[1])
                if rgb is not None and infrared is not None:
                    return responses
                last_status = (
                    f"RGB={responses[0].width}x{responses[0].height}/"
                    f"{len(responses[0].image_data_uint8)} bytes, "
                    f"IR={responses[1].width}x{responses[1].height}/"
                    f"{len(responses[1].image_data_uint8)} bytes"
                )
            else:
                last_status = f"AirSim 仅返回 {len(responses)} 路图像"
            if time.monotonic() >= deadline:
                raise RuntimeError(
                    f"外部相机 {self.camera} 在 {timeout_s:.1f}s 内未就绪：{last_status}"
                )
            time.sleep(0.25)

    def show(self, rgb_resp, ir_resp, timestamp: str,
             detections: List[Dict[str, Any]]) -> bool:
        """显示可见光/红外双路画面；返回 False 表示用户要求退出。"""
        if not self.display:
            return True
        cv2 = self.cv2
        rgb = _response_array(rgb_resp)
        infrared = _response_array(ir_resp)
        if rgb is None or infrared is None:
            return True
        # np.frombuffer exposes AirSim's response bytes as read-only memory;
        # the display overlay needs writable arrays for labels and boxes.
        rgb = rgb.copy()
        infrared = infrared.copy()
        if infrared.ndim == 3:
            infrared = cv2.cvtColor(infrared, cv2.COLOR_BGR2GRAY)
        infrared = cv2.normalize(infrared, None, 0, 255, cv2.NORM_MINMAX)
        infrared = cv2.applyColorMap(infrared.astype(np.uint8), cv2.COLORMAP_INFERNO)
        if rgb.ndim == 2:
            rgb = cv2.cvtColor(rgb, cv2.COLOR_GRAY2BGR)
        if infrared.shape[:2] != rgb.shape[:2]:
            infrared = cv2.resize(infrared, (rgb.shape[1], rgb.shape[0]))
        for detection in detections:
            x1, y1, x2, y2 = (int(round(v)) for v in detection["bbox"])
            x1, x2 = max(0, x1), min(rgb.shape[1] - 1, x2)
            y1, y2 = max(0, y1), min(rgb.shape[0] - 1, y2)
            # Keep long-range targets visible even when their physical box is
            # only a few pixels wide.
            cx, cy = (x1 + x2) // 2, (y1 + y2) // 2
            half = max(18, (x2 - x1) // 2, (y2 - y1) // 2)
            box1 = (max(0, cx - half), max(0, cy - half))
            box2 = (min(rgb.shape[1] - 1, cx + half),
                    min(rgb.shape[0] - 1, cy + half))
            label = (f"UAV{detection['id']}  "
                     f"{detection['range_m'] / 1000.0:.2f} km")
            for image, color in ((rgb, (30, 240, 50)),
                                 (infrared, (255, 255, 255))):
                cv2.rectangle(image, box1, box2, color, 2, cv2.LINE_AA)
                cv2.putText(image, label, (box1[0], max(24, box1[1] - 8)),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.65, color, 2,
                            cv2.LINE_AA)
        cv2.putText(rgb, f"VISIBLE  {timestamp}", (18, 34),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.8, (50, 230, 80), 2, cv2.LINE_AA)
        cv2.putText(infrared, f"INFRARED  targets={len(detections)}", (18, 34),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.8, (255, 255, 255), 2, cv2.LINE_AA)
        pair = np.hstack((rgb, infrared))
        if self.display_scale != 1.0:
            pair = cv2.resize(pair, None, fx=self.display_scale,
                              fy=self.display_scale, interpolation=cv2.INTER_AREA)
        cv2.imshow("AirSim Optical Sensor - Visible | Infrared", pair)
        key = cv2.waitKey(1) & 0xFF
        return key not in (27, ord("q"), ord("Q"))

    def run(self, seconds: float = 20.0, interval: float = 0.5) -> Dict[str, Any]:
        steps = max(1, int(math.ceil(seconds / interval)))
        clock = SimClock(self.scene.start_time,
                         step_ms=max(1, int(interval * 1000)), steps=steps)
        messages: List[Dict[str, Any]] = []

        for idx, sim_time, epoch, ts17 in clock:
            tick_start = time.monotonic()
            targets = self.live_targets()
            first_target = next(iter(targets.values()))
            pitch_deg, yaw_deg = self.point_at(first_target)
            responses = self.capture_ready()

            frame_dir = os.path.join(self.out_dir, f"frame_{ts17}")
            os.makedirs(frame_dir, exist_ok=True)
            rgb_name = _save_image(responses[0], os.path.join(frame_dir, "rgb.png"), self.cv2)
            ir_name = _save_image(responses[1], os.path.join(frame_dir, "infrared.png"), self.cv2)
            if not rgb_name or not ir_name:
                raise RuntimeError(
                    f"外部相机 {self.camera} 图像解码或保存失败："
                    f"visible={rgb_name!r}, infrared={ir_name!r}"
                )

            detections = self.project_targets(targets, pitch_deg, yaw_deg)
            if not self.show(responses[0], responses[1], ts17, detections):
                print("[AirSim] 实时画面已关闭")
                break
            metadata = {
                "timestamp": ts17,
                "epoch": epoch,
                "sim_time_s": sim_time,
                "camera_id": self.camera,
                "camera_lonlat": self.opt.position,
                "camera_ned": [float(v) for v in self.cam_ned],
                "camera_height_offset_m": self.camera_height_offset_m,
                "camera_pitch_deg": pitch_deg,
                "camera_yaw_deg": yaw_deg,
                "resolution": self.opt.resolution,
                "hfov_deg": self.opt.hfov_deg,
                "images": {"visible": rgb_name, "infrared": ir_name},
                "infrared_model": "AirSim semantic infrared (stencil intensity)",
                "targets": detections,
            }
            with open(os.path.join(frame_dir, "metadata.json"), "w", encoding="utf-8") as handle:
                json.dump(metadata, handle, ensure_ascii=False, indent=2)

            rgb_path = os.path.join(frame_dir, rgb_name)
            message = build_optical(
                self.scene.projectname, self.scene.batch, epoch, self.opt.id,
                targets=detections,
                image_ids=[f"{ts17}_AA03_{self.opt.id}_T{d['id']}" for d in detections],
                file_urls=[rgb_path] * len(detections),
                record_id=str(idx),
            )
            messages.append(message)
            print(f"[AirSim] {ts17} RGB/IR 完成，画面内目标 {len(detections)} 个")

            remaining = interval - (time.monotonic() - tick_start)
            if remaining > 0 and idx + 1 < steps:
                time.sleep(remaining)

        output = os.path.abspath(self.message_out)
        os.makedirs(os.path.dirname(output), exist_ok=True)
        with open(output, "w", encoding="utf-8") as handle:
            for message in messages:
                handle.write(json.dumps(message, ensure_ascii=False) + "\n")
        if self.display:
            self.cv2.destroyAllWindows()
        return {"frames": len(messages), "out": output, "camera": self.camera}


def main():
    parser = argparse.ArgumentParser(description="AirSim RGB/IR -> AA03")
    parser.add_argument("--scene", required=True, help="场景 YAML")
    parser.add_argument("--camera", default=None, help="外部相机名，默认 Optical_<sensor id>")
    parser.add_argument("--sensor-id", default=None,
                        help="指定 GUI 场景中的光学传感器 ID，默认取第一台")
    parser.add_argument("--seconds", type=float, default=20.0)
    parser.add_argument("--interval", type=float, default=0.5)
    parser.add_argument("--out", default=None)
    parser.add_argument("--message-out", default=None,
                        help="AA03 jsonl 输出路径（建议指向融合输入 messages 目录）")
    parser.add_argument("--display", action="store_true",
                        help="实时显示可见光/红外双画面（Q 或 Esc 退出）")
    parser.add_argument("--display-scale", type=float, default=0.5,
                        help="实时窗口缩放比例，默认 0.5")
    parser.add_argument("--camera-height-offset", type=float, default=0.0,
                        help="兼容旧场景的额外架高（米）；GUI 新场景应直接配置真实高度")
    args = parser.parse_args()

    scene = Scene.load(args.scene)
    base = os.path.join("output", scene.projectname, str(scene.batch))
    output = args.out or os.path.join(base, "features", f"AA03_{scene.sensors_of('optical')[0].id}_ue")
    message_out = args.message_out or os.path.join(
        base, "messages", f"AA03_{scene.sensors_of('optical')[0].id}.jsonl")
    try:
        import cv2
    except Exception:
        cv2 = None
    result = OpticalBridge(scene, camera=args.camera, out_dir=output,
                           message_out=message_out, cv2=cv2,
                           display=args.display,
                           display_scale=args.display_scale,
                           camera_height_offset_m=args.camera_height_offset,
                           sensor_id=args.sensor_id).run(
        seconds=args.seconds, interval=args.interval)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
