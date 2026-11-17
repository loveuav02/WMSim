"""Capture the real, fully loaded UE view; never publish an incomplete image.

Uses an isolated AirSim configuration and the UE PhysicalCaptureStatus hook.
The candidate image must be visually reviewed before replacing the offline map.
"""
from __future__ import annotations

import argparse
from datetime import datetime
import json
from pathlib import Path
import socket
import subprocess
import time

import airsim
import cv2
import numpy as np


def log(message):
    print(f"[{datetime.now():%H:%M:%S}] {message}", flush=True)


def blue_gaps(image):
    """Reject large connected blue holes, while allowing actual small lakes."""
    b, g, r = cv2.split(image.astype(np.float32))
    mask = ((b > r * 1.65) & (b > g * 1.2) & (r < 100)).astype(np.uint8)
    count, _, stats, _ = cv2.connectedComponentsWithStats(mask, 8)
    largest = int(stats[1:, cv2.CC_STAT_AREA].max()) if count > 1 else 0
    return {"blue_fraction": float(mask.mean()),
            "largest_blue_component_fraction": largest / mask.size}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--work", type=Path, required=True)
    parser.add_argument("--timeout", type=float, default=1200)
    parser.add_argument("--pixels", type=int, default=3072)
    parser.add_argument("--map", default="/Game/Maps/CesiumBeijing")
    parser.add_argument("--longitude", type=float, default=116.397)
    parser.add_argument("--latitude", type=float, default=39.909)
    parser.add_argument("--altitude", type=float, default=50.0)
    parser.add_argument("--width-m", type=float, default=10000.0)
    parser.add_argument("--stable-seconds", type=float, default=30.0)
    parser.add_argument("--min-load-progress", type=float, default=100.0,
                        help="Detail QA may use 99; published overviews must use 100")
    args = parser.parse_args()
    args.work.mkdir(parents=True, exist_ok=True)
    status_path = (args.work / "loading.json").resolve()
    if status_path.exists():
        status_path.unlink()
    capture = {"ImageType": 0, "Width": args.pixels, "Height": args.pixels,
               "FOV_Degrees": 90, "ProjectionMode": "orthographic",
               "OrthoWidth": args.width_m,
               "MotionBlurAmount": 0}
    settings = {
        "SettingsVersion": 2.0, "SimMode": "ComputerVision",
        "OriginGeopoint": {"Latitude": args.latitude,
                           "Longitude": args.longitude,
                           "Altitude": args.altitude},
        "ApiServerPort": 41451, "LocalHostIp": "127.0.0.1",
        "ViewMode": "NoDisplay", "ClockSpeed": 1,
        "Vehicles": {"CaptureCamera": {"VehicleType": "ComputerVision", "AutoCreate": True,
                                         "X": 0, "Y": 0, "Z": -1000}},
        "CameraDefaults": {"CaptureSettings": [capture]},
        "ExternalCameras": {"SceneOverview": {
            "X": 0, "Y": 0, "Z": -1000, "Pitch": -90, "Yaw": -90,
            "Roll": 0, "CaptureSettings": [capture]}},
        "SubWindows": [{"WindowID": i, "CameraName": "SceneOverview", "External": True,
                        "ImageType": 0, "Visible": False} for i in range(3)],
    }
    settings_path = (args.work / "settings.json").resolve()
    settings_path.write_text(json.dumps(settings, indent=2), encoding="utf-8")
    with socket.socket() as sock:
        if sock.connect_ex(("127.0.0.1", 41451)) == 0:
            raise RuntimeError("An existing UE session owns port 41451; leaving it unchanged.")
    command = [r"C:\Program Files\Epic Games\UE_4.27\Engine\Binaries\Win64\UE4Editor.exe",
               r"D:\0927\AirSimBeijing\AirSimBeijing.uproject", args.map,
               "-game", "-windowed", "-ResX=1024", "-ResY=1024", "-unattended",
               f"-settings={settings_path}", f"-PhysicalCaptureStatus={status_path}",
               f"-abslog={(args.work / 'ue.log').resolve()}",
               "-ExecCmds=t.MaxFPS 30,r.RenderTargetPoolMin 512,r.ShadowQuality 0,r.AmbientOcclusionLevels 0"]
    startup = subprocess.STARTUPINFO()
    startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    startup.wShowWindow = 0
    started_at = time.time()
    process = subprocess.Popen(command, startupinfo=startup)
    (args.work / "ue-process.json").write_text(json.dumps({"pid": process.pid}), encoding="utf-8")
    deadline = time.monotonic() + args.timeout
    client = None
    try:
        log(f"Started dedicated UE capture (PID {process.pid}), "
            f"fixed {args.width_m:g} metre square at "
            f"{args.longitude:.7f}, {args.latitude:.7f}.")
        while time.monotonic() < deadline:
            if process.poll() is not None:
                raise RuntimeError(f"UE exited: {process.returncode}")
            ue_log = args.work / "ue.log"
            if ue_log.exists() and ue_log.stat().st_mtime >= started_at and "Error at startup:" in ue_log.read_text(encoding="utf-8", errors="replace"):
                raise RuntimeError("UE reported a startup error; inspect the dedicated capture log.")
            with socket.socket() as sock:
                if sock.connect_ex(("127.0.0.1", 41451)) == 0:
                    break
            time.sleep(2)
        else:
            raise TimeoutError("UE API did not start.")
        client = airsim.MultirotorClient(timeout_value=120)
        client.confirmConnection()
        if client.listVehicles() != ["CaptureCamera"]:
            raise RuntimeError("Physical capture unexpectedly contains scenario vehicles.")
        request = [airsim.ImageRequest("SceneOverview", airsim.ImageType.Scene, False, False)]

        def capture_image(name):
            response = client.simGetImages(request, external=True)[0]
            image = np.frombuffer(response.image_data_uint8, dtype=np.uint8).reshape(
                response.height, response.width, 3)
            if image.shape[:2] != (args.pixels, args.pixels):
                raise RuntimeError(f"Incorrect image dimensions: {image.shape}")
            cv2.imencode(".png", image)[1].tofile(str(args.work / f"{name}.png"))
            return image

        capture_image("initial")  # Activates the Scene capture component.
        ready_since = None
        last_report = 0
        previous_tick = None
        while time.monotonic() < deadline:
            if process.poll() is not None:
                raise RuntimeError(f"UE exited: {process.returncode}")
            try:
                status = json.loads(status_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                time.sleep(2)
                continue
            now = time.monotonic()
            fresh = time.time() - status_path.stat().st_mtime < 5
            layers = status.get("layers") or []
            relaxed_ready = bool(layers) and all(
                float(layer.get("progress", 0)) >= args.min_load_progress
                and int(layer.get("raster_missing", 0)) == 0
                and int(layer.get("raster_pending", 0)) == 0
                and int(layer.get("raster_failed", 0)) == 0
                for layer in layers)
            ready = fresh and (status.get("ready") or relaxed_ready)
            if ready:
                if ready_since is None:
                    ready_since = now
            else:
                ready_since = None
            if now - last_report > 15:
                log(json.dumps(status, ensure_ascii=False))
                last_report = now
            if (ready_since is not None
                    and now - ready_since >= args.stable_seconds
                    and status["tick_seconds"] != previous_tick):
                image = capture_image("candidate")
                # Re-read after rendering: an image request may reveal new loads.
                time.sleep(3)
                after = json.loads(status_path.read_text(encoding="utf-8"))
                after_layers = after.get("layers") or []
                after_ready = bool(after_layers) and all(
                    float(layer.get("progress", 0)) >= args.min_load_progress
                    and int(layer.get("raster_missing", 0)) == 0
                    and int(layer.get("raster_pending", 0)) == 0
                    and int(layer.get("raster_failed", 0)) == 0
                    for layer in after_layers)
                if (not (after.get("ready") or after_ready)
                        or after["tick_seconds"] == status["tick_seconds"]):
                    ready_since = None
                    continue
                gaps = blue_gaps(image)
                if gaps["largest_blue_component_fraction"] > 0.005:
                    log(f"Rejected blue gaps: {gaps}; continuing to wait.")
                    ready_since = None
                    continue
                metadata = {
                    "captured_at": datetime.now().astimezone().isoformat(),
                    "source": "UE4 / AirSim SceneOverview; unmodified scene capture",
                    "map": args.map,
                    "center": {"longitude": args.longitude,
                               "latitude": args.latitude,
                               "reference_altitude_m": args.altitude},
                    "width_m": args.width_m, "height_m": args.width_m,
                    "projection": "orthographic",
                    "resolution": [args.pixels, args.pixels], "north_up": True,
                    "stable_loading_seconds": now - ready_since,
                    "minimum_load_progress": args.min_load_progress,
                    "rendering": {"dynamic_shadows": False, "ambient_occlusion": False,
                                  "reason": "Avoid UE4 orthographic shadow artifacts."},
                    "load_status": after, "image_checks": gaps,
                    "visual_review_required": True,
                }
                (args.work / "candidate.json").write_text(json.dumps(metadata, indent=2), encoding="utf-8")
                log("Fully loaded candidate saved for visual review.")
                return
            previous_tick = status.get("tick_seconds")
            time.sleep(2)
        raise TimeoutError("UE loading/coverage checks did not pass; offline map was not replaced.")
    finally:
        if client is not None and process.poll() is None:
            try:
                client.simRunConsoleCommand("quit")
            except Exception:
                pass
        if process.poll() is None:
            try:
                process.wait(timeout=15)
            except subprocess.TimeoutExpired:
                process.terminate()


if __name__ == "__main__":
    main()
