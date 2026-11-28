# -*- coding: utf-8 -*-
"""UE views and algorithm data added alongside the latest data generator."""
from __future__ import annotations
import json
import copy
import math
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
CONFIG_DIR = os.path.join(ROOT, "configs")
PYEXE = sys.executable


def _to_yaml(obj):
    try:
        import yaml
    except ImportError:
        # JSON is a valid YAML subset and keeps the GUI usable when it is
        # launched by a base Python without PyYAML.
        return json.dumps(obj, ensure_ascii=False, indent=2)
    return yaml.safe_dump(obj, allow_unicode=True, sort_keys=False)


# ---------------------------------------------------------------- UE 北京光学第一视角
UE_GUI_ROOT = os.path.join(ROOT, "output", "ue_gui_live")
UE_GUI_SCENE = os.path.join(CONFIG_DIR, "_ue_gui_beijing_current.yaml")
UE_GUI_STATUS = os.path.join(UE_GUI_ROOT, "status.json")
UE_GUI_CONTROL = os.path.join(UE_GUI_ROOT, "control.json")
UE_GUI_OVERVIEW_CONTROL = os.path.join(UE_GUI_ROOT, "overview_control.json")
UE_GUI_PHYSICAL_CONTROL = os.path.join(UE_GUI_ROOT, "physical_control.json")
UE_GUI_LIVE_SCENE = os.path.join(UE_GUI_ROOT, "live_scene.json")
UE_LIVE_CAMERA_COUNT = 16
UE_GUI_LOG = os.path.join(UE_GUI_ROOT, "runtime.log")
UE_GUI_SCRIPT = os.path.join(ROOT, "scripts", "run_ue_gui_runtime.py")
UE_RUNTIME_LOCK = threading.Lock()
UE_RUNTIME_PROCESS = None
UE_RUNTIME_LOG_HANDLE = None


def _ue_quadrotor_target(target: dict) -> bool:
    text = " ".join(str(target.get(k, "")) for k in
                    ("name", "class_cn", "model", "airframe", "type")).lower()
    # Reject explicitly unsupported airframes even if labelled as a UAV.
    if any(word in text for word in ("固定翼", "直升机", "巡飞弹", "导弹", "六旋翼",
                                    "八旋翼", "fixed", "helicopter", "missile",
                                    "hexacopter", "octocopter", "ch4")):
        return False
    vehicle_type = str(target.get("ue_vehicle_type", ""))
    if vehicle_type:
        return vehicle_type == "SimpleFlight"
    # "无人机" alone is not specific enough: this project also labels its
    # fixed-wing CH4 target as a UAV.  Admit explicit multirotor labels and the
    # known GUI quadrotor presets only; unknown aircraft stay out of UE.
    model = str(target.get("model", "")).strip().lower().replace("-", "_").replace(" ", "")
    explicit_quad = any(word in text for word in
                        ("四旋翼", "多旋翼", "quadrotor", "quadcopter",
                         "multirotor", "multi_rotor"))
    known_gui_quad = model in {"dji_m300", "dji_mavic3", "generic_uav", "quadrotor_uav"}
    # The default GUI preset is named simply “无人机”; treat that as the
    # supported quadrotor unless the explicit unsupported-airframe guard above
    # has already rejected it.
    plain_uav = str(target.get("class_cn", "")).strip() in ("无人机", "四旋翼无人机")
    return explicit_quad or known_gui_quad or plain_uav


def _ue_scene_only(obj: dict):
    """Filter a private copy; never remove targets from the saved scenario."""
    scene = copy.deepcopy(obj.get("scene", obj) or {})
    targets = scene.get("targets") or []
    kept = [target for target in targets if _ue_quadrotor_target(target)]
    omitted = [target.get("id") for target in targets if not _ue_quadrotor_target(target)]
    scene["targets"] = kept
    # 保留全部传感器: 俯视图叠加层标注所有站的位置, UE 只为光电站建实时画面。
    scene["sensors"] = list(scene.get("sensors") or [])
    ids = {str(target.get("id")) for target in kept}
    for sensor in scene.get("sensors") or []:
        if sensor.get("kind") == "optical" and str(sensor.get("track_id")) not in ids:
            sensor["track_id"] = None
    return scene, omitted


def _ue_physical_only(obj: dict):
    """Build the physical-world scene copy: environment only, no actors."""
    scene = copy.deepcopy(obj.get("scene", obj) or {})
    omitted = [target.get("id") for target in scene.get("targets") or []]
    scene["targets"] = []
    scene["sensors"] = []
    return scene, omitted


def _check_ue_beijing(obj: dict):
    """Validate the exact GUI fields consumed by the available Beijing maps."""
    sc = obj.get("scene", obj) or {}
    errs = []
    center = sc.get("center") or []
    if len(center) != 3:
        errs.append("北京 UE 场景中心必须是 [经度, 纬度, 高度]")
        return errs
    try:
        lon, lat, ground_alt = (float(v) for v in center)
    except (TypeError, ValueError):
        return ["北京 UE 场景中心坐标不是有效数字"]
    supported_centers = ((116.397, 39.909), (116.3441426, 39.9817256))
    if not any(abs(lon - preset_lon) <= 0.02 and abs(lat - preset_lat) <= 0.02
               for preset_lon, preset_lat in supported_centers):
        errs.append("当前 UE 支持天安门和北航海淀校区两个北京预设")

    optics = [s for s in (sc.get("sensors") or []) if s.get("kind") == "optical"]
    if not optics and (sc.get("targets") or []):
        errs.append("有四旋翼目标时至少配置 1 台光学传感器")
    if len(optics) > UE_LIVE_CAMERA_COUNT:
        errs.append(f"实时 UE 光学视角最多同时支持 {UE_LIVE_CAMERA_COUNT} 台；其他传感器不受影响")
    seen = set()
    seen_tokens = set()
    for sensor in optics:
        sensor_id = str(sensor.get("id", ""))
        if not sensor_id or sensor_id in seen:
            errs.append(f"光学传感器 ID 必须唯一，当前值：{sensor_id or '空'}")
        seen.add(sensor_id)
        token = re.sub(r"[^0-9A-Za-z_-]+", "_", sensor_id).strip("_")
        if not token or token in seen_tokens:
            errs.append(f"光学传感器 {sensor_id or '?'} 的 ID 无法生成唯一 UE 相机名")
        seen_tokens.add(token)
        position = sensor.get("position") or []
        if len(position) != 3:
            errs.append(f"光学传感器 {sensor_id} 缺少经纬高位置")
            continue
        try:
            sensor_alt = float(position[2])
        except (TypeError, ValueError):
            errs.append(f"光学传感器 {sensor_id} 高度不是有效数字")
            continue
        # Ground sites remain unchanged in the generator. The visual bridge
        # lifts only the UE camera onto a 20m mast above the local ground.
        resolution = sensor.get("resolution") or []
        try:
            resolution_ok = (len(resolution) == 2
                             and all(int(v) > 0 for v in resolution))
        except (TypeError, ValueError):
            resolution_ok = False
        if not resolution_ok:
            errs.append(f"光学传感器 {sensor_id} 分辨率配置无效")
        try:
            hfov = float(sensor.get("hfov_deg", 0) or 0)
            update_hz = float(sensor.get("update_hz", 0) or 0)
        except (TypeError, ValueError):
            hfov, update_hz = 0.0, 0.0
        if not 0 < hfov < 180:
            errs.append(f"光学传感器 {sensor_id} 水平视场角必须大于 0")
        if update_hz <= 0:
            errs.append(f"光学传感器 {sensor_id} 更新率必须大于 0")

    targets = sc.get("targets") or []
    target_ids = [str(target.get("id")) for target in targets]
    if len(target_ids) != len(set(target_ids)):
        errs.append("四旋翼目标 ID 必须唯一")
    for target in targets:
        if not _ue_quadrotor_target(target):
            errs.append(
                f"目标 {target.get('id', '?')}（{target.get('name', '')}）不是四旋翼；"
                "北京 UE 入口当前只接受无人机目标")
        if len(target.get("waypoints") or []) < 2:
            errs.append(f"四旋翼目标 {target.get('id', '?')} 至少需要 2 个航点")
        size = (target.get("optical") or {}).get("size_m") or []
        try:
            size_ok = len(size) == 3 and all(float(v) > 0 for v in size)
        except (TypeError, ValueError):
            size_ok = False
        if not size_ok:
            errs.append(f"四旋翼目标 {target.get('id', '?')} 尺寸必须是三个正数")
        try:
            if float(target.get("speed_mps", 0)) <= 0:
                errs.append(f"四旋翼目标 {target.get('id', '?')} 速度必须大于 0")
            if float(target.get("max_accel", 0)) <= 0:
                errs.append(f"四旋翼目标 {target.get('id', '?')} 最大加速度必须大于 0")
        except (TypeError, ValueError):
            errs.append(f"四旋翼目标 {target.get('id', '?')} 速度或加速度不是有效数字")
    return errs


def _ue_read_status() -> dict:
    try:
        with open(UE_GUI_STATUS, "r", encoding="utf-8") as handle:
            status = json.load(handle)
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        status = {"ok": False, "state": "stopped", "sensors": []}
    process = UE_RUNTIME_PROCESS
    status["runtime_alive"] = bool(process and process.poll() is None)
    if not status["runtime_alive"] and status.get("state") in ("queued", "starting", "running"):
        status.update(ok=False, state="stopped", error="UE 服务已停止，请重新启动场景")
    status["log_url"] = "/api/ue/log"
    return status


def _ue_write_control(stop: bool) -> None:
    os.makedirs(UE_GUI_ROOT, exist_ok=True)
    temp = UE_GUI_CONTROL + ".tmp"
    with open(temp, "w", encoding="utf-8") as handle:
        json.dump({"stop": bool(stop), "updated_at": time.time()}, handle)
    os.replace(temp, UE_GUI_CONTROL)


def _ue_atomic_json(path: str, data: dict) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    temp = path + ".tmp"
    with open(temp, "w", encoding="utf-8") as handle:
        json.dump(data, handle, ensure_ascii=False, indent=2, allow_nan=False)
    os.replace(temp, path)


def _ue_physical_view(obj: dict) -> dict:
    view = str(obj.get("view", "top"))
    if view not in ("top", "north", "east", "south"):
        return {"ok": False, "msg": "未知观察角度"}
    try:
        zoom = max(-12, min(12, int(obj.get("zoom_steps", 0))))
    except (TypeError, ValueError, OverflowError):
        return {"ok": False, "msg": "镜头高度参数无效"}
    with UE_RUNTIME_LOCK:
        try:
            with open(UE_GUI_PHYSICAL_CONTROL, "r", encoding="utf-8") as handle:
                control = json.load(handle)
            capture_id = int(control.get("capture_id", 1))
        except (FileNotFoundError, json.JSONDecodeError, OSError, TypeError, ValueError):
            capture_id = 1
        # Kept for old clients; the physical page now renders fixed snapshots.
        _ue_atomic_json(UE_GUI_PHYSICAL_CONTROL, {
            "capture_id": capture_id, "view": view, "zoom_steps": zoom,
        })
    return {"ok": True, "view": view, "zoom_steps": zoom}


def _ue_physical_capture() -> dict:
    """Request one new four-view snapshot without changing the UE scene."""
    with UE_RUNTIME_LOCK:
        try:
            with open(UE_GUI_PHYSICAL_CONTROL, "r", encoding="utf-8") as handle:
                control = json.load(handle)
        except (FileNotFoundError, json.JSONDecodeError, OSError):
            control = {}
        try:
            capture_id = int(control.get("capture_id", 0)) + 1
        except (TypeError, ValueError):
            capture_id = 1
        _ue_atomic_json(UE_GUI_PHYSICAL_CONTROL, {
            "capture_id": capture_id, "updated_at": time.time(),
        })
    return {"ok": True, "capture_id": capture_id,
            "msg": "已请求重新采集四个物理世界视角"}


def _ue_sync_scene(obj: dict) -> dict:
    """Stage an optical/quadrotor-only copy; runtime consumes it without restart."""
    scene, omitted = _ue_scene_only(obj)
    errs = _check_ue_beijing({"scene": scene})
    if errs:
        return {"ok": False, "msg": "\n".join(errs)}
    revision = str(time.time_ns())
    runtime_alive = False
    with UE_RUNTIME_LOCK:
        if UE_RUNTIME_PROCESS and UE_RUNTIME_PROCESS.poll() is None:
            runtime_alive = True
            try:
                with open(UE_GUI_SCENE, "r", encoding="utf-8") as handle:
                    origin = json.load(handle)["scene"]["center"]
                if any(abs(float(a)-float(b)) > 1e-7 for a, b in zip(origin, scene["center"])):
                    return {"ok": False, "msg": "场景原点已改变，请停止 UE 后重新启动；地图布设和数据生成仍可继续"}
            except (OSError, ValueError, KeyError):
                return {"ok": False, "msg": "无法读取当前 UE 场景原点，请重启 UE"}
        _ue_atomic_json(UE_GUI_LIVE_SCENE, {"scene": scene, "revision": revision,
                                          "skipped_target_ids": omitted})
        if not runtime_alive:
            _ue_atomic_json(UE_GUI_STATUS, {
                "ok": False, "state": "staged", "city": "北京",
                "projectname": scene.get("projectname", "当前想定"),
                "sensor_count": len(scene.get("sensors") or []),
                "target_count": len(scene.get("targets") or []),
                "sensors": _ue_sensor_status_stubs(scene),
                "skipped_target_ids": omitted, "runtime_alive": False,
                "error": "", "display_only": True,
                "fusion_optical_source": "truth",
            })
    return {"ok": True, "revision": revision, "state": "queued" if runtime_alive else "staged",
            "target_count": len(scene.get("targets", [])),
            "sensor_count": len(scene.get("sensors", [])), "skipped_target_ids": omitted}


def _ue_sensor_status_stubs(scene: dict) -> list[dict]:
    """Describe configured optical feeds before UE has produced its first frame."""
    stubs = []
    for sensor in scene.get("sensors") or []:
        if sensor.get("kind") != "optical":
            continue
        sensor_id = str(sensor.get("id", ""))
        token = re.sub(r"[^0-9A-Za-z_-]+", "_", sensor_id).strip("_")
        if not token:
            continue
        stubs.append({
            "id": sensor_id, "token": token, "kind": "optical",
            "name": sensor.get("name") or f"光电传感器 {sensor_id}",
            "position": sensor.get("position"), "ready": False,
            "last_frame": None,
            "visible_url": f"/api/ue/frame/{token}/visible.jpg",
            "infrared_url": f"/api/ue/frame/{token}/infrared.jpg",
        })
    return stubs


def _ue_write_overview_zoom(zoom_steps: int, pan_east_m: float = 0.0,
                            pan_north_m: float = 0.0, view_yaw_deg: float = 0.0,
                            view_tilt_deg: float = 0.0) -> None:
    """上帝视角控制: 缩放档位 + WASD 平移(米) + Q/E 旋转(°) + Z/C 俯仰(°)。"""
    os.makedirs(UE_GUI_ROOT, exist_ok=True)
    temp = UE_GUI_OVERVIEW_CONTROL + ".tmp"
    with open(temp, "w", encoding="utf-8") as handle:
        json.dump({"zoom_steps": int(zoom_steps),
                   "pan_east_m": round(float(pan_east_m), 1),
                   "pan_north_m": round(float(pan_north_m), 1),
                   "view_yaw_deg": round(float(view_yaw_deg), 1),
                   "view_tilt_deg": round(float(view_tilt_deg), 1),
                   "updated_at": time.time()}, handle)
    os.replace(temp, UE_GUI_OVERVIEW_CONTROL)


def _ue_zoom_overview(obj: dict) -> dict:
    """Queue a bounded mouse-wheel zoom for the running overview camera."""
    try:
        raw = float(obj.get("steps", 0))
        if not math.isfinite(raw):
            raise ValueError("nonfinite zoom")
        delta = int(raw)
    except (TypeError, ValueError, OverflowError):
        return {"ok": False, "msg": "缩放步进不是有效数字"}
    if delta == 0:
        return {"ok": True}
    delta = max(-6, min(6, delta))
    with UE_RUNTIME_LOCK:
        pan_e, pan_n = 0.0, 0.0
        yaw_deg, tilt_deg = 0.0, 0.0
        try:
            with open(UE_GUI_OVERVIEW_CONTROL, "r", encoding="utf-8") as handle:
                control = json.load(handle)
            current = int(control.get("zoom_steps", 0))
            pan_e = float(control.get("pan_east_m", 0.0) or 0.0)
            pan_n = float(control.get("pan_north_m", 0.0) or 0.0)
            yaw_deg = float(control.get("view_yaw_deg", 0.0) or 0.0)
            tilt_deg = float(control.get("view_tilt_deg", 0.0) or 0.0)
        except (FileNotFoundError, json.JSONDecodeError, OSError, TypeError, ValueError):
            current = 0
        zoom_steps = max(-12, min(12, current + delta))
        _ue_write_overview_zoom(zoom_steps, pan_e, pan_n, yaw_deg, tilt_deg)
    return {"ok": True, "zoom_steps": zoom_steps}


def _ue_overview_pan(obj: dict) -> dict:
    """上帝视角相机控制: 米级平移(WASD) / 旋转(Q,E) / 俯仰(Z,C); reset 复位姿态保留缩放。"""
    def _delta(key: str) -> float:
        try:
            value = float(obj.get(key) or 0.0)
            return value if math.isfinite(value) else 0.0
        except (TypeError, ValueError, OverflowError):
            return 0.0

    reset = bool(obj.get("reset"))
    de, dn = _delta("de"), _delta("dn")
    dyaw, dtilt = _delta("dyaw"), _delta("dtilt")
    bound = 3000.0
    with UE_RUNTIME_LOCK:
        zoom_steps, pan_e, pan_n = 0, 0.0, 0.0
        yaw_deg, tilt_deg = 0.0, 0.0
        try:
            with open(UE_GUI_OVERVIEW_CONTROL, "r", encoding="utf-8") as handle:
                control = json.load(handle)
            zoom_steps = int(control.get("zoom_steps", 0) or 0)
            pan_e = float(control.get("pan_east_m", 0.0) or 0.0)
            pan_n = float(control.get("pan_north_m", 0.0) or 0.0)
            yaw_deg = float(control.get("view_yaw_deg", 0.0) or 0.0)
            tilt_deg = float(control.get("view_tilt_deg", 0.0) or 0.0)
        except (FileNotFoundError, json.JSONDecodeError, OSError, TypeError, ValueError):
            pass
        if reset:
            pan_e, pan_n = 0.0, 0.0
            yaw_deg, tilt_deg = 0.0, 0.0
        else:
            pan_e += de
            pan_n += dn
            yaw_deg = (yaw_deg + dyaw + 180.0) % 360.0 - 180.0
            tilt_deg = max(0.0, min(60.0, tilt_deg + dtilt))
        pan_e = max(-bound, min(bound, pan_e))
        pan_n = max(-bound, min(bound, pan_n))
        _ue_write_overview_zoom(zoom_steps, pan_e, pan_n, yaw_deg, tilt_deg)
    return {"ok": True, "zoom_steps": zoom_steps,
            "pan_east_m": pan_e, "pan_north_m": pan_n,
            "view_yaw_deg": yaw_deg, "view_tilt_deg": tilt_deg}


def _ue_stop_runtime(wait_s: float = 30.0) -> dict:
    global UE_RUNTIME_PROCESS, UE_RUNTIME_LOG_HANDLE
    process = UE_RUNTIME_PROCESS
    _ue_write_control(True)
    if process and process.poll() is None:
        try:
            process.wait(timeout=wait_s)
        except subprocess.TimeoutExpired:
            process.terminate()
            try:
                process.wait(timeout=5.0)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5.0)
    UE_RUNTIME_PROCESS = None
    if UE_RUNTIME_LOG_HANDLE is not None:
        try:
            UE_RUNTIME_LOG_HANDLE.close()
        except Exception:
            pass
        UE_RUNTIME_LOG_HANDLE = None
    return {"ok": True, "state": "stopped"}


def _ue_start_runtime(obj: dict) -> dict:
    global UE_RUNTIME_PROCESS, UE_RUNTIME_LOG_HANDLE
    mode = str(obj.get("mode", "perception"))
    if mode == "physical" and not obj.get("scene"):
        try:
            with open(UE_GUI_LIVE_SCENE, "r", encoding="utf-8") as handle:
                obj = json.load(handle)
        except (OSError, ValueError):
            obj = {"scene": {"projectname": "北京城区", "center": [116.397, 39.909, 50],
                             "area_km": 10, "duration_s": 60, "step_ms": 1000,
                             "targets": [], "sensors": []}}
    if mode == "physical":
        scene, omitted = _ue_physical_only(obj)
    else:
        scene, omitted = _ue_scene_only(obj)
    obj = {"scene": scene}
    errs = [] if mode == "physical" else _check_ue_beijing(obj)
    if mode == "perception" and not scene.get("targets"):
        # Non-quadrotor targets stay in the generator, but an UE perception
        # stream cannot track a vehicle that has no UE model.
        with UE_RUNTIME_LOCK:
            _ue_stop_runtime(wait_s=0)
        _ue_atomic_json(UE_GUI_STATUS, {
            "ok": True, "state": "no_targets", "city": "北京",
            "projectname": scene.get("projectname", "当前想定"),
            "sensor_count": len(scene.get("sensors") or []), "target_count": 0,
            "skipped_target_ids": omitted, "sensors": [],
            "overview": {"ready": False, "targets": []},
            "physical": {"ready": False}, "display_only": True,
            "fusion_optical_source": "truth",
        })
        return {"ok": True, "state": "no_targets", "target_count": 0,
                "skipped_target_ids": omitted,
                "msg": "当前想定没有四旋翼无人机，UE 不生成其他目标；数据生成与算法评估继续使用完整想定。"}
    if errs:
        return {"ok": False, "msg": "\n".join("❌ " + err for err in errs)}
    if not os.path.isfile(UE_GUI_SCRIPT):
        return {"ok": False, "msg": f"UE GUI 启动脚本不存在：{UE_GUI_SCRIPT}"}

    with UE_RUNTIME_LOCK:
        if UE_RUNTIME_PROCESS and UE_RUNTIME_PROCESS.poll() is None:
            return {"ok": False, "msg": "UE 已在运行，请先停止当前 UE，再启动所选想定。"}
        _ue_stop_runtime(wait_s=0)
        os.makedirs(CONFIG_DIR, exist_ok=True)
        os.makedirs(UE_GUI_ROOT, exist_ok=True)
        # JSON is valid YAML and can also be read by the lightweight GUI host.
        _ue_atomic_json(UE_GUI_SCENE, obj)
        _ue_atomic_json(UE_GUI_LIVE_SCENE, {**obj, "revision": str(time.time_ns()),
                                          "skipped_target_ids": omitted})
        _ue_write_control(False)
        _ue_write_overview_zoom(0)
        _ue_atomic_json(UE_GUI_PHYSICAL_CONTROL,
                        {"capture_id": 1, "view": "top", "zoom_steps": 0})
        with open(UE_GUI_STATUS, "w", encoding="utf-8") as handle:
            json.dump({"ok": False, "state": "queued", "city": "北京",
                       "projectname": scene.get("projectname", "当前想定"),
                       "sensors": _ue_sensor_status_stubs(scene),
                       "sensor_count": len(scene.get("sensors") or []),
                       "target_count": len(scene["targets"]),
                       "skipped_target_ids": omitted}, handle,
                      ensure_ascii=False, indent=2)
        UE_RUNTIME_LOG_HANDLE = open(UE_GUI_LOG, "w", encoding="utf-8")
        command = [
            _fusion_pyexe(), UE_GUI_SCRIPT,
            "--scene", UE_GUI_SCENE,
            "--out", UE_GUI_ROOT,
            "--status", UE_GUI_STATUS,
            "--control", UE_GUI_CONTROL, "--live-scene", UE_GUI_LIVE_SCENE,
            "--mode", mode,
        ]
        flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        UE_RUNTIME_PROCESS = subprocess.Popen(
            command, cwd=ROOT, stdout=UE_RUNTIME_LOG_HANDLE,
            stderr=subprocess.STDOUT, creationflags=flags,
            env={**os.environ, "PYTHONIOENCODING": "utf-8",
                 "PYTHONUNBUFFERED": "1"})
        return {
            "ok": True, "state": "starting", "url": "/physical",
            "sensor_count": len(scene.get("sensors") or []),
            "target_count": len(scene["targets"]), "skipped_target_ids": omitted,
            "msg": "正在启动 UE 场景，光学与四旋翼布设将实时同步",
        }


def _ue_log_tail(lines: int = 80) -> str:
    try:
        with open(UE_GUI_LOG, "r", encoding="utf-8", errors="replace") as handle:
            return "".join(handle.readlines()[-lines:])
    except OSError:
        return ""


# ---------------------------------------------------------------- 多模态态势融合链路
# 处理链: 0927 项目 主动/被动雷达(electric CI+D-S) + 光学(AA03重建) + 声学(AA04 DOA滤波)
#         -> situation_fusion 三模态态势级融合 -> scene_evaluation.json (结果页/评估页取数)
FUSION_PROJECT = os.environ.get("SIMGEN_FUSION_PROJECT", r"D:\0927\0927")
SCENE_EVAL_JSON = os.path.join(FUSION_PROJECT, "scene_pipeline", "output", "json",
                               "scene_evaluation.json")
ACTIVE_SITUATION_JSON = os.path.join(ROOT, "output", "_active_situation.json")
SITUATION_JSON = os.path.join(FUSION_PROJECT, "situation_fusion", "output", "json")
SITUATION_FIGS = os.path.join(FUSION_PROJECT, "situation_fusion", "output", "figures")
SITUATION_FIG_NAMES = ("situation_overview.png", "confidence_curves.png",
                       "threat_identity.png")
# 各单模态算法评估图 (scene_pipeline 生成: eval_active/passive/optical/acoustic.png)
MODALITY_FIGS = os.path.join(FUSION_PROJECT, "scene_pipeline", "output",
                             "figures_modality")
MODALITY_FIG_NAMES = ("eval_active.png", "eval_passive.png",
                      "eval_optical.png", "eval_acoustic.png")

# ---------------------------------------------------------------- Cesium 三维静态托管
CESIUM_ROOT = os.environ.get("SIMGEN_CESIUM_ROOT", r"D:\0927\Cesium-1.93\Cesium-1.93")
CESIUM_TYPES = {
    ".html": "text/html; charset=utf-8", ".js": "application/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8", ".json": "application/json; charset=utf-8",
    ".glb": "model/gltf-binary", ".gltf": "model/gltf+json",
    ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
    ".gif": "image/gif", ".svg": "image/svg+xml", ".ico": "image/x-icon",
    ".ttf": "font/ttf", ".woff": "font/woff", ".woff2": "font/woff2",
    ".bin": "application/octet-stream", ".ktx2": "application/octet-stream",
    ".czml": "application/json; charset=utf-8", ".mp4": "video/mp4",
    ".webm": "video/webm", ".obj": "text/plain; charset=utf-8",
    ".mtl": "text/plain; charset=utf-8", ".glsl": "text/plain; charset=utf-8",
}


def _fusion_pyexe() -> str:
    """重算态势融合用解释器: 优先 airsim_env（numpy+matplotlib 齐备）。"""
    cand = r"C:\miniconda3\envs\airsim_env\python.exe"
    if os.path.isfile(cand):
        return cand
    return PYEXE


def _yaml_to_scene_json(yaml_path: str, json_path: str) -> bool:
    """想定 YAML -> 场景 JSON（融合链路 --scene-json 需要完整传感器规格）。"""
    try:
        import yaml                                     # noqa: F401
        with open(yaml_path, "r", encoding="utf-8") as f:
            data = yaml.safe_load(f)
    except ImportError:
        code = ("import sys, yaml, json;"
                "d = yaml.safe_load(open(sys.argv[1], encoding='utf-8'));"
                "json.dump(d, open(sys.argv[2], 'w', encoding='utf-8'),"
                " ensure_ascii=False)")
        try:
            subprocess.run([PYEXE, "-c", code, yaml_path, json_path],
                           capture_output=True, timeout=60)
        except Exception:
            return False
        return os.path.isfile(json_path)
    except Exception:
        return False
    try:
        with open(json_path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
        return True
    except Exception:
        return False


def _latest_sim_dir(name: str):
    """定位想定最新一次仿真的产物目录 output/<name>/<batch>（含 messages/）。"""
    base = os.path.join(ROOT, "output", name)
    try:
        sims = [os.path.join(base, d) for d in os.listdir(base)
                if os.path.isdir(os.path.join(base, d))]
    except FileNotFoundError:
        return None
    sims = [d for d in sims if os.path.isdir(os.path.join(d, "messages"))]
    if not sims:
        return None
    return max(sims, key=os.path.getmtime)


def _run_scene_fusion(sim_dir: str, scene_json: str,
                      optical_source: str = "truth"):
    """调用 0927 场景融合编排器: AA01~AA04 -> 两级融合 -> scene_evaluation.json。"""
    try:
        p = subprocess.run(
            [_fusion_pyexe(),
             os.path.join(FUSION_PROJECT, "scene_pipeline", "run_scene_fusion.py"),
             "--sim-dir", sim_dir, "--scene-json", scene_json,
             "--optical-source", optical_source],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=600, env={**os.environ, "PYTHONIOENCODING": "utf-8"})
    except subprocess.TimeoutExpired:
        return False, "融合重算超时（>10 分钟）"
    except Exception as e:
        return False, f"融合启动失败：{e}"
    tail = "\n".join((p.stdout or "").splitlines()[-30:])
    if p.stderr:
        tail += "\n--- stderr ---\n" + "\n".join(p.stderr.splitlines()[-10:])
    return p.returncode == 0, tail


def _set_active_situation(name: str, batch: str = "0", scene_json: str | None = None,
                          sim_dir: str | None = None, evaluation_json: str | None = None,
                          status: str = "saved", error: str | None = None) -> dict:
    """Persist the scenario selected in the perception world for decision views."""
    safe_name = (str(name or "").strip().replace("/", "_").replace("\\", "_")
                 or "demo_scene")
    state = {
        "name": safe_name,
        "batch": str(batch or "0"),
        "status": status,
        "scene_json": os.path.abspath(scene_json) if scene_json else None,
        "sim_dir": os.path.abspath(sim_dir) if sim_dir else None,
        "evaluation_json": os.path.abspath(evaluation_json) if evaluation_json else None,
        "error": error,
        "updated_at": time.time(),
    }
    os.makedirs(os.path.dirname(ACTIVE_SITUATION_JSON), exist_ok=True)
    temp_path = ACTIVE_SITUATION_JSON + ".tmp"
    with open(temp_path, "w", encoding="utf-8") as handle:
        json.dump(state, handle, ensure_ascii=False, indent=2)
    os.replace(temp_path, ACTIVE_SITUATION_JSON)
    return state


def _get_active_situation() -> dict | None:
    try:
        with open(ACTIVE_SITUATION_JSON, "r", encoding="utf-8") as handle:
            state = json.load(handle)
    except (OSError, ValueError, TypeError):
        return None
    return state if isinstance(state, dict) and state.get("name") else None


def _ue_start_active_situation() -> dict:
    """Start or refresh the UE stream for the scenario selected by perception."""
    active = _get_active_situation()
    if not active:
        return {"ok": False, "msg": "尚未选择活动想定，请先在感知世界保存想定。"}
    scene_json = active.get("scene_json")
    if not scene_json or not os.path.isfile(scene_json):
        return {"ok": False, "msg": f"找不到想定「{active.get('name')}」的场景配置。"}
    try:
        with open(scene_json, "r", encoding="utf-8") as handle:
            obj = json.load(handle)
    except Exception as exc:
        return {"ok": False, "msg": f"当前想定读取失败：{exc}"}

    scene, _ = _ue_scene_only(obj)
    current = _ue_read_status()
    if current.get("runtime_alive") and current.get("projectname") == scene.get("projectname"):
        synced = _ue_sync_scene({"scene": scene})
        return {**synced, "already_running": True,
                "msg": "当前想定 UE 已运行，已同步最新光电与四旋翼布设。"}
    if current.get("runtime_alive"):
        with UE_RUNTIME_LOCK:
            _ue_stop_runtime()
    result = _ue_start_runtime({"mode": "perception", "scene": scene})
    result["scene_name"] = scene.get("projectname")
    return result


def _archive_situation_result(name: str, batch: str, sim_dir: str,
                              scene_json: str):
    """Copy the global fusion output into this scenario and publish it atomically."""
    if not os.path.isfile(SCENE_EVAL_JSON):
        return False, "融合流程未生成 scene_evaluation.json"
    try:
        with open(SCENE_EVAL_JSON, "r", encoding="utf-8") as handle:
            evaluation = json.load(handle)
        actual_name = str((evaluation.get("cesium") or {}).get("scene_name") or "")
        if actual_name != name:
            return False, (f"融合产物场景为「{actual_name or '未知'}」，"
                           f"与当前想定「{name}」不一致，已拒绝发布旧结果")
        os.makedirs(sim_dir, exist_ok=True)
        destination = os.path.join(sim_dir, "scene_evaluation.json")
        temp_path = destination + ".tmp"
        shutil.copy2(SCENE_EVAL_JSON, temp_path)
        os.replace(temp_path, destination)
        _set_active_situation(name, batch, scene_json=scene_json, sim_dir=sim_dir,
                              evaluation_json=destination, status="ready")
        return True, destination
    except Exception as exc:
        return False, f"保存当前想定融合产物失败：{exc}"


def _situation_summary() -> dict:
    """聚合态势融合 JSON -> 结果页摘要（目标表 + 全局指标）。"""
    try:
        with open(os.path.join(SITUATION_JSON, "global_situation.json"), "r", encoding="utf-8") as f:
            records = json.load(f)
        with open(os.path.join(SITUATION_JSON, "fusion_metrics.json"), "r", encoding="utf-8") as f:
            metrics = json.load(f)
    except FileNotFoundError as e:
        return {"ok": False, "msg": f"未找到融合产物（{e.filename}），请先运行想定并完成多模态融合。"}

    per = {}
    for r in records:
        ti = r["target_info"]
        gid = str(ti["target_id"])
        d = per.setdefault(gid, {
            "gid": ti["target_id"], "class_best": ti["identity"]["class_best"],
            "sources": sorted(set(ti["identity"]["sources"])),
            "conf": [], "threat": [], "radar": [], "optical": [], "acoustic": [],
            "n": 0, "last_pos": None, "last_t": None, "matched": 0, "doa": []})
        sv = ti["situation_vector"]
        d["sources"] = sorted(set(d["sources"]) | set(ti["identity"]["sources"]))
        d["conf"].append(ti["identity"]["confidence"])
        d["threat"].append(ti["threat_score"])
        d["radar"].append(sv["radar_confidence"])
        d["optical"].append(sv["optical_confidence"])
        d["acoustic"].append(sv["acoustic_confidence"])
        d["matched"] += 1 if ti["association"]["radar_optical_matched"] else 0
        d["n"] += 1
        d["last_pos"] = [round(v, 1) for v in ti["fused"]["position_ned"]]
        d["last_t"] = round(r["sim_time"], 1)
        if ti["association"]["doa_consistency_deg"]:
            d["doa"].append(ti["association"]["doa_consistency_deg"]["az_residual_deg"])

    def _mean(xs):
        return round(sum(xs) / len(xs), 4) if xs else 0.0

    targets = []
    for gid, d in sorted(per.items(), key=lambda kv: int(kv[1]["gid"])
                          if str(kv[1]["gid"]).isdigit() else 10**9):
        targets.append({
            "gid": d["gid"], "class_best": d["class_best"], "records": d["n"],
            "sources": "+".join(d["sources"]) or "—",
            "fused_conf": _mean(d["conf"]),
            "radar_conf": _mean(d["radar"]), "optical_conf": _mean(d["optical"]),
            "acoustic_conf": _mean(d["acoustic"]),
            "threat": _mean(d["threat"]),
            "matched_ratio": round(d["matched"] / d["n"], 2),
            "doa_az_rms": round((sum(x * x for x in d["doa"]) / len(d["doa"])) ** 0.5, 2) if d["doa"] else None,
            "last_pos": d["last_pos"], "last_t": d["last_t"],
        })
    return {"ok": True, "metrics": metrics, "targets": targets,
            "figs": [n for n in SITUATION_FIG_NAMES
                     if os.path.isfile(os.path.join(SITUATION_FIGS, n))],
            "modality_figs": [n for n in MODALITY_FIG_NAMES
                              if os.path.isfile(os.path.join(MODALITY_FIGS, n))]}


def _situation_modalities() -> dict:
    """算法结果多视图数据: 单模态轨迹 + 融合态势 + 平滑航迹 + 效果评估, 一次拉全。"""
    try:
        with open(SCENE_EVAL_JSON, "r", encoding="utf-8") as f:
            ev = json.load(f)
    except FileNotFoundError:
        return {"ok": False, "msg": "未找到效果评估产物 scene_evaluation.json，请先运行想定（自动融合）。"}
    except Exception as e:
        return {"ok": False, "msg": f"效果评估产物读取失败: {e}"}
    return {"ok": True, "eval": ev, "summary": _situation_summary()}


def _situation_cesium(scene_name: str | None = None) -> dict:
    """Cesium 三维态势数据: 场景布设 + 真值/融合航迹 (WGS84 经纬高, 即取即用)。"""
    active = _get_active_situation()
    if not active:
        return {"ok": False, "msg": "尚未选择活动想定，请先在感知世界保存并运行想定。"}
    active_name = str(active.get("name") or "")
    if scene_name and scene_name != active_name:
        return {"ok": False, "scene_name": active_name,
                "msg": f"当前活动想定为「{active_name}」，请刷新后重试。"}
    if active.get("status") != "ready":
        status_text = {"saved": "已保存但尚未推演", "loaded": "已载入但尚未推演",
                       "running": "正在推演", "error": "推演失败"}.get(
                           str(active.get("status")), "尚未完成推演")
        detail = f"：{active.get('error')}" if active.get("error") else ""
        return {"ok": False, "scene_name": active_name,
                "msg": f"想定「{active_name}」{status_text}{detail}。"}
    evaluation_path = active.get("evaluation_json")
    if not evaluation_path or not os.path.isfile(evaluation_path):
        return {"ok": False, "scene_name": active_name,
                "msg": f"想定「{active_name}」暂无独立推演结果，请在感知世界重新运行。"}
    try:
        with open(evaluation_path, "r", encoding="utf-8") as f:
            ev = json.load(f)
    except FileNotFoundError:
        return {"ok": False, "scene_name": active_name,
                "msg": f"想定「{active_name}」的推演结果已不存在，请重新运行。"}
    except Exception as e:
        return {"ok": False, "msg": f"评估产物读取失败: {e}"}
    if "cesium" not in ev or "tracks_geo" not in ev:
        return {"ok": False, "msg": "评估产物为旧版(缺 Cesium 数据), 请重新推演一次。"}
    result_name = str((ev.get("cesium") or {}).get("scene_name") or "")
    if result_name != active_name:
        return {"ok": False, "scene_name": active_name,
                "msg": (f"检测到旧场景结果「{result_name or '未知'}」，"
                        f"当前想定「{active_name}」需要重新推演。")}
    return {"ok": True, **ev["cesium"],
            "truth": ev["tracks_geo"]["truth"],
            "fused": ev["tracks_geo"]["fused"],
            "smooth": ev["tracks_geo"]["smooth"],
            "targets": {k: {"class_true": t.get("class_true"),
                            "class_fused": t.get("class_fused"),
                            "mean_conf": t.get("mean_conf"),
                            "threat_mean": t.get("threat_mean")}
                        for k, t in (ev.get("targets") or {}).items()}}


PURSUIT_SCRIPT = os.path.abspath(os.path.join(ROOT, "..", "..", "cooperative_pursuit", "pursuit.py"))


def _pursuit_result_path(active: dict) -> str | None:
    sim_dir = active.get("sim_dir")
    if not sim_dir:
        return None
    sim_dir = os.path.abspath(sim_dir)
    output_dir = os.path.abspath(os.path.join(sim_dir, "pursuit"))
    if not output_dir.startswith(sim_dir + os.sep):
        return None
    return os.path.join(output_dir, "interceptor_trajectories.json")


def _pursuit_detection_path(messages_dir: str) -> str | None:
    for prefix in ("AA00", "AA01", "AA02", "AA04", "AA05"):
        candidates = sorted(Path(messages_dir).glob(prefix + "*.jsonl"))
        if candidates:
            return str(candidates[0])
    return None


def _situation_pursuit() -> dict:
    active = _get_active_situation()
    if not active:
        return {"ok": False, "msg": "尚未选择活动想定，请先在感知世界保存想定。"}
    result_path = _pursuit_result_path(active)
    if not result_path or not os.path.isfile(result_path):
        return {"ok": True, "available": False, "scene_name": active.get("name")}
    try:
        metadata_path = os.path.join(os.path.dirname(result_path), "run_metadata.json")
        with open(metadata_path, "r", encoding="utf-8") as handle:
            metadata = json.load(handle)
        scene_path = str(active.get("scene_json") or "")
        detection_path = _pursuit_detection_path(
            os.path.join(str(active.get("sim_dir") or ""), "messages"))
        if not scene_path or not detection_path:
            return {"ok": True, "available": False, "scene_name": active.get("name")}
        files = {
            "scene": (scene_path, "scene"),
            "detections": (detection_path, "detections"),
            "algorithm": (PURSUIT_SCRIPT, "algorithm"),
        }
        for path, key in files.values():
            stat = os.stat(path)
            recorded = metadata.get(key) or {}
            if (os.path.abspath(path) != recorded.get("path")
                    or stat.st_size != recorded.get("size")
                    or stat.st_mtime_ns != recorded.get("mtime_ns")):
                return {"ok": True, "available": False, "scene_name": active.get("name")}
        if metadata.get("scene_name") != active.get("name"):
            return {"ok": True, "available": False, "scene_name": active.get("name")}
        with open(result_path, "r", encoding="utf-8") as handle:
            result = json.load(handle)
    except Exception as exc:
        if isinstance(exc, FileNotFoundError):
            return {"ok": True, "available": False, "scene_name": active.get("name")}
        return {"ok": False, "msg": f"围捕推演结果读取失败：{exc}"}
    return {"ok": True, "available": True, "scene_name": active.get("name"),
            "detections_source": os.path.basename(detection_path), **result}


def _run_situation_pursuit(target_id: int | None = None) -> dict:
    """Run the cooperative-pursuit model against this scenario's fused detections."""
    active = _get_active_situation()
    if not active:
        return {"ok": False, "msg": "尚未选择活动想定，请先在感知世界保存并运行想定。"}
    sim_dir = os.path.abspath(str(active.get("sim_dir") or ""))
    scene_json = os.path.abspath(str(active.get("scene_json") or ""))
    messages_dir = os.path.join(sim_dir, "messages")
    if not os.path.isfile(scene_json):
        return {"ok": False, "msg": "当前想定配置不存在，请先保存或运行想定。"}
    if not os.path.isdir(messages_dir):
        return {"ok": False, "msg": "当前想定没有检测报文，请先运行数据生成与态势融合。"}
    if not os.path.isfile(PURSUIT_SCRIPT):
        return {"ok": False, "msg": "围捕算法文件未安装到项目 cooperative_pursuit/pursuit.py。"}

    detections_path = _pursuit_detection_path(messages_dir)
    if not detections_path:
        return {"ok": False, "msg": "当前想定缺少可用于围捕的融合/雷达/声学三维检测报文。"}

    output_dir = os.path.join(sim_dir, "pursuit")
    command = [_fusion_pyexe(), PURSUIT_SCRIPT,
               "--detections", detections_path,
               "--scene", scene_json,
               "--out", output_dir]
    if target_id is not None:
        command.extend(["--target-id", str(int(target_id))])
    try:
        process = subprocess.run(
            command, cwd=os.path.dirname(os.path.dirname(PURSUIT_SCRIPT)),
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=180, env={**os.environ, "PYTHONIOENCODING": "utf-8"})
    except subprocess.TimeoutExpired:
        return {"ok": False, "msg": "围捕算法计算超时，请缩短想定时长后重试。"}
    except Exception as exc:
        return {"ok": False, "msg": f"围捕算法启动失败：{exc}"}
    if process.returncode != 0:
        detail = "\n".join((process.stderr or process.stdout or "").splitlines()[-8:])
        return {"ok": False, "msg": "围捕推演失败：" + (detail or "算法未返回结果")}
    result_path = _pursuit_result_path(active)
    os.makedirs(os.path.dirname(result_path), exist_ok=True)
    metadata = {"scene_name": active.get("name")}
    for path, key in ((scene_json, "scene"), (detections_path, "detections"),
                      (PURSUIT_SCRIPT, "algorithm")):
        stat = os.stat(path)
        metadata[key] = {"path": os.path.abspath(path), "size": stat.st_size,
                         "mtime_ns": stat.st_mtime_ns}
    metadata_path = os.path.join(os.path.dirname(result_path), "run_metadata.json")
    temporary_metadata_path = metadata_path + ".tmp"
    with open(temporary_metadata_path, "w", encoding="utf-8") as handle:
        json.dump(metadata, handle, ensure_ascii=False, indent=2)
    os.replace(temporary_metadata_path, metadata_path)
    result = _situation_pursuit()
    if not result.get("ok") or not result.get("available"):
        return {"ok": False, "msg": "围捕算法已结束，但没有生成可读取的轨迹文件。"}
    return result
