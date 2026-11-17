# -*- coding: utf-8 -*-
"""Run the Beijing UE/AirSim visualization used by the existing web GUI."""
from __future__ import annotations

import argparse
import json
import os
import socket
import subprocess
import sys
import time
from datetime import datetime
from typing import Any, Dict

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from ue_runtime.build_settings import write_settings  # noqa: E402
from simgen.scene import Scene  # noqa: E402

UE_EDITOR = os.environ.get(
    "SIMGEN_UE_EDITOR",
    r"C:\Program Files\Epic Games\UE_4.27\Engine\Binaries\Win64\UE4Editor.exe",
)
UE_PROJECT = os.environ.get(
    "SIMGEN_UE_PROJECT",
    r"D:\0927\AirSimBeijing\AirSimBeijing.uproject",
)
UE_MAP_TIANANMEN = "/Game/Maps/CesiumBeijing"
UE_MAP_BEIHANG = "/Game/Maps/BeihangCampus5km"


def _ue_map_for_scene(scene: Scene) -> str:
    lon, lat, _ = scene.center
    if abs(float(lon) - 116.3441426) < 0.02 and abs(float(lat) - 39.9817256) < 0.02:
        return UE_MAP_BEIHANG
    return UE_MAP_TIANANMEN


def _iso_now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _write_json(path: str, value: Dict[str, Any]) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    temp = path + ".tmp"
    with open(temp, "w", encoding="utf-8") as handle:
        json.dump(value, handle, ensure_ascii=False, indent=2)
    for attempt in range(8):
        try:
            os.replace(temp, path)
            break
        except PermissionError:
            if attempt == 7:
                raise
            time.sleep(0.025 * (attempt + 1))


def _port_open(port: int = 41451) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.5):
            return True
    except OSError:
        return False


def _wait_port(want_open: bool, timeout_s: float) -> bool:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if _port_open() == want_open:
            return True
        time.sleep(0.5)
    return False


def _quit_existing_ue() -> None:
    if not _port_open():
        return
    try:
        import airsim
        client = airsim.MultirotorClient(ip="127.0.0.1", port=41451)
        client.confirmConnection()
        client.simRunConsoleCommand("quit")
    except Exception:
        return
    _wait_port(False, 20.0)


def _terminate(process: subprocess.Popen | None, timeout_s: float = 5.0) -> None:
    if process is None or process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=timeout_s)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=timeout_s)


def _stop_requested(control_path: str) -> bool:
    try:
        with open(control_path, "r", encoding="utf-8") as handle:
            return bool(json.load(handle).get("stop"))
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return False


def main() -> None:
    parser = argparse.ArgumentParser(
        description="北京 UE 场景 + GUI 多光学第一视角")
    parser.add_argument("--scene", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--status", required=True)
    parser.add_argument("--control", required=True)
    parser.add_argument("--live-scene", default="")
    parser.add_argument("--mode", choices=("perception", "physical"), default="perception")
    parser.add_argument("--ue-editor", default=UE_EDITOR)
    parser.add_argument("--ue-project", default=UE_PROJECT)
    args = parser.parse_args()

    scene = Scene.load(os.path.abspath(args.scene))
    optics = scene.sensors_of("optical")
    if args.mode == "perception" and not optics:
        raise ValueError("当前 GUI 想定没有配置光学传感器")
    if args.mode == "perception" and not scene.targets:
        raise ValueError("当前 GUI 想定没有配置四旋翼目标")

    os.makedirs(args.out, exist_ok=True)
    _write_json(args.status, {
        "ok": False, "state": "starting", "city": "北京",
        "projectname": scene.projectname, "updated_at": _iso_now(),
        "sensor_count": len(optics), "target_count": len(scene.targets),
        "mode": args.mode,
        "physical": {"ready": False, "visible_url": "/api/ue/frame/physical/top.jpg",
                      "views": {}},
        "display_only": True, "fusion_optical_source": "truth",
    })
    write_settings(scene)

    # AirSim only reads settings.json during startup.  A previous instance
    # must therefore close before a GUI scene with new sensor/target parameters
    # is launched.
    _quit_existing_ue()
    if _port_open():
        raise RuntimeError("旧 UE/AirSim 实例仍占用 41451 端口")

    max_width = max((int(opt.resolution[0]) for opt in optics), default=2560)
    max_height = max((int(opt.resolution[1]) for opt in optics), default=1920)
    ue_map = _ue_map_for_scene(scene)
    ue_command = [
        args.ue_editor, args.ue_project, ue_map, "-game", "-windowed",
        f"-ResX={max_width}", f"-ResY={max_height}", "-log",
    ]
    ue = driver = optical = None
    failed = ""
    try:
        ue = subprocess.Popen(ue_command, cwd=os.path.dirname(args.ue_project))
        if not _wait_port(True, 180.0):
            raise TimeoutError("UE/AirSim RPC 启动超时")

        if args.mode == "physical":
            optical_command = [
                sys.executable, "-m", "ue_runtime.gui_physical_stream",
                "--scene", os.path.abspath(args.scene), "--out", args.out,
                "--status", os.path.abspath(args.status), "--control", args.control,
                "--physical-control", os.path.join(args.out, "physical_control.json"),
            ]
            optical = subprocess.Popen(optical_command, cwd=ROOT)
        else:
            driver_command = [
                sys.executable, "-m", "ue_runtime.drive_targets",
                "--scene", os.path.abspath(args.scene), "--visual-only",
                "--realtime", "--loop", "--bus", "null", "--out", args.out,
            ]
            optical_command = [
                sys.executable, "-m", "ue_runtime.gui_optical_stream",
                "--scene", os.path.abspath(args.scene), "--out", args.out,
                "--status", os.path.abspath(args.status),
            ]
            driver = subprocess.Popen(driver_command, cwd=ROOT)
            optical = subprocess.Popen(optical_command, cwd=ROOT)

        while True:
            if _stop_requested(args.control):
                break
            if ue.poll() is not None:
                raise RuntimeError(f"UE 已退出，退出码 {ue.returncode}")
            if driver is not None and driver.poll() is not None:
                raise RuntimeError(f"四旋翼航迹进程已退出，退出码 {driver.returncode}")
            if optical.poll() is not None:
                raise RuntimeError(f"光学采集进程已退出，退出码 {optical.returncode}")
            time.sleep(0.5)
    except KeyboardInterrupt:
        pass
    except Exception as exc:
        failed = str(exc)
        raise
    finally:
        _terminate(optical)
        _terminate(driver)
        if ue is not None and ue.poll() is None:
            try:
                import airsim
                client = airsim.MultirotorClient(ip="127.0.0.1", port=41451)
                client.simRunConsoleCommand("quit")
                ue.wait(timeout=15.0)
            except Exception:
                _terminate(ue)
        state = "failed" if failed else "stopped"
        current: Dict[str, Any] = {}
        try:
            with open(args.status, "r", encoding="utf-8") as handle:
                current = json.load(handle)
        except Exception:
            pass
        current.update({
            "ok": False, "state": state, "error": failed,
            "updated_at": _iso_now(),
        })
        _write_json(args.status, current)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        # 包括想定解析、settings.json 写入和旧实例退出等启动早期
        # 错误也回写给 GUI，避免页面长时间停在“正在启动”。
        try:
            index = sys.argv.index("--status")
            status_path = os.path.abspath(sys.argv[index + 1])
            current: Dict[str, Any] = {}
            try:
                with open(status_path, "r", encoding="utf-8") as handle:
                    current = json.load(handle)
            except Exception:
                pass
            current.update({
                "ok": False, "state": "failed", "error": str(exc),
                "updated_at": _iso_now(),
            })
            _write_json(status_path, current)
        except Exception:
            pass
        raise
