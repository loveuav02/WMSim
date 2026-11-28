# -*- coding: utf-8 -*-
"""三架无人机对单个探测目标进行协同跟踪、追击和围捕。

在 WMSim-main 目录运行：
    python cooperative_pursuit/pursuit.py \
        --detections latest-interface/sim_gen/output/beijing_10km_multimodal/0/messages/AA01_1.jsonl \
        --scene latest-interface/sim_gen/configs/scene_beijing_10km_multimodal.yaml \
        --target-id 1 --out output/cooperative_pursuit

输入支持 AA01/AA02/AA04/AA00/AA05 的 JSON、JSONL 和项目航迹 CSV。
AA03 纯像素坐标不含唯一三维位置，需先三维重建后再输入。AA02 二维位置
使用原场景目标高度或 --default-alt 补高。未指定 --start 时，三机从场景
中心附近的三个错开位置出发；可用三个 --start LON LAT ALT 自定义。

输出：
    interceptor_trajectories.csv   三机逐时刻经纬高、速度、阶段和误差
    interceptor_trajectories.json  轨迹、目标估计及围捕摘要
    interceptor_targets.yaml       可合并到原场景 targets 的三机航点

算法使用常速度卡尔曼滤波融合检测，预测目标位置，按跟踪、追击、围捕
三个阶段切换，并以 120° 三角编队围捕。控制过程限制速度、加速度并加入
机间安全距离排斥。captured 表示编队误差已连续满足门限，不代表真实
物理拦截或摧毁。末次检测后仅按模型外推，应结合 track_age_s 判断结果。
"""

from __future__ import annotations

import argparse
import csv
import itertools
import json
import math
import re
import sys
from collections import Counter
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable, Optional

import numpy as np
import yaml

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SIM_GEN_ROOT = PROJECT_ROOT / "latest-interface" / "sim_gen"
sys.path.insert(0, str(SIM_GEN_ROOT))

from simgen.geo import LocalFrame  # noqa: E402
from simgen.scene import Scene  # noqa: E402

CST = timezone(timedelta(hours=8))
SUPPORTED_SOURCES = {"AA01", "AA02", "AA04", "AA00", "AA05"}
SOURCE_SIGMA_M = {
    "AA01": np.array([20.0, 20.0, 60.0]),
    "AA02": np.array([150.0, 150.0, 250.0]),
    "AA04": np.array([200.0, 200.0, 250.0]),
    "AA00": np.array([12.0, 12.0, 25.0]),
    "AA05": np.array([12.0, 12.0, 25.0]),
}


@dataclass
class Detection:
    epoch: float
    target_id: int
    source: str
    position_enu: np.ndarray
    velocity_enu: Optional[np.ndarray]
    sigma_m: np.ndarray


@dataclass
class PursuitConfig:
    dt: float = 0.2
    max_speed: float = 80.0
    max_accel: float = 8.0
    pursuit_distance: float = 700.0
    encircle_distance: float = 320.0
    escape_distance: float = 480.0
    ring_radius: float = 120.0
    capture_tolerance: float = 35.0
    capture_hold_s: float = 3.0
    max_prediction_s: float = 7.0
    safety_distance: float = 35.0
    vertical_separation: float = 18.0
    process_noise: float = 4.0
    tail_s: float = 15.0
    max_duration_s: float = 240.0
    min_alt: float = 0.0


@dataclass
class FusedMeasurement:
    epoch: float
    position: np.ndarray
    velocity: Optional[np.ndarray]
    covariance: np.ndarray
    sources: list[str]


def parse_timestamp(value: Any) -> float:
    if isinstance(value, (int, float, np.integer, np.floating)):
        return float(value)
    text = str(value).strip()
    digits = "".join(ch for ch in text if ch.isdigit())
    if len(digits) >= 14:
        dt = datetime.strptime(digits[:14], "%Y%m%d%H%M%S").replace(tzinfo=CST)
        fraction = float(f"0.{digits[14:]}") if len(digits) > 14 else 0.0
        return dt.timestamp() + fraction
    if re.fullmatch(r"-?\d+(\.\d+)?", text):
        return float(text)
    return datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp()


def _json_payloads(path: Path) -> Iterable[dict[str, Any]]:
    text = path.read_text(encoding="utf-8-sig").strip()
    if not text:
        return
    if path.suffix.lower() == ".json":
        data = json.loads(text)
        items = data if isinstance(data, list) else data.get("messages", [data])
        for item in items:
            if isinstance(item, dict):
                yield item.get("msg", item)
        return
    for line in text.splitlines():
        if not line.strip():
            continue
        item = json.loads(line)
        if isinstance(item, dict):
            yield item.get("msg", item)


def _csv_payloads(path: Path) -> Iterable[dict[str, Any]]:
    source_match = re.search(r"(AA0[0-5])", path.stem.upper())
    source = source_match.group(1) if source_match else "AA01"
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        for row in csv.DictReader(handle):
            try:
                target_id = int(row.get("目标编号", ""))
                lon = float(row.get("经度", ""))
                lat = float(row.get("纬度", ""))
                alt_value = row.get("高度", "")
                location = [lon, lat] + ([float(alt_value)] if alt_value else [])
                speed = [float(row.get(key, "0") or 0.0)
                         for key in ("东向速度", "北向速度", "天向速度")]
                yield {
                    "time": row.get("时间戳"),
                    "sensor_type": source,
                    "target_info": [{
                        "id": target_id,
                        "location": location,
                        "speed": speed,
                    }],
                }
            except (TypeError, ValueError):
                continue


def _default_altitudes(scene: Scene) -> dict[int, float]:
    result = {}
    for target in scene.targets:
        if target.waypoints:
            result[int(target.id)] = float(target.waypoints[0][2])
    return result


def read_detections(path: Path, frame: LocalFrame, scene: Scene,
                    target_id: Optional[int] = None,
                    default_alt: Optional[float] = None) -> tuple[list[Detection], Counter]:
    payloads = _csv_payloads(path) if path.suffix.lower() == ".csv" else _json_payloads(path)
    altitudes = _default_altitudes(scene)
    detections: list[Detection] = []
    skipped: Counter = Counter()
    for message in payloads:
        source = str(message.get("sensor_type", "")).upper()
        if source == "AA03":
            skipped["AA03_pixel_only"] += 1
            continue
        if source not in SUPPORTED_SOURCES:
            skipped["unsupported_source"] += 1
            continue
        if message.get("time") is None:
            skipped["missing_time"] += 1
            continue
        try:
            epoch = parse_timestamp(message["time"])
        except (TypeError, ValueError):
            skipped["invalid_time"] += 1
            continue
        for item in message.get("target_info") or []:
            try:
                tid = int(item.get("id"))
            except (TypeError, ValueError):
                skipped["invalid_target_id"] += 1
                continue
            if target_id is not None and tid != int(target_id):
                continue
            location = item.get("location") or []
            if len(location) not in (2, 3):
                skipped["invalid_location"] += 1
                continue
            try:
                lon, lat = float(location[0]), float(location[1])
                if len(location) == 3:
                    alt = float(location[2])
                elif default_alt is not None:
                    alt = float(default_alt)
                elif tid in altitudes:
                    alt = altitudes[tid]
                else:
                    skipped["missing_altitude"] += 1
                    continue
                position = frame.geodetic_to_enu(lon, lat, alt)
                speed = item.get("speed")
                velocity = None
                if isinstance(speed, (list, tuple)) and len(speed) >= 3:
                    candidate = np.asarray(speed[:3], dtype=float)
                    if np.all(np.isfinite(candidate)):
                        velocity = candidate
            except (TypeError, ValueError):
                skipped["invalid_measurement"] += 1
                continue
            if not np.all(np.isfinite(position)):
                skipped["invalid_measurement"] += 1
                continue
            detections.append(Detection(
                epoch=epoch,
                target_id=tid,
                source=source,
                position_enu=position,
                velocity_enu=velocity,
                sigma_m=SOURCE_SIGMA_M[source].copy(),
            ))
    if target_id is None and detections:
        counts = Counter(det.target_id for det in detections)
        selected = min(counts, key=lambda tid: (-counts[tid], tid))
        detections = [det for det in detections if det.target_id == selected]
    detections.sort(key=lambda det: det.epoch)
    return detections, skipped


def group_detections(detections: list[Detection]) -> list[list[Detection]]:
    groups: list[list[Detection]] = []
    for detection in detections:
        if not groups or abs(groups[-1][0].epoch - detection.epoch) > 1e-6:
            groups.append([detection])
        else:
            groups[-1].append(detection)
    return groups


def fuse_measurements(group: list[Detection]) -> FusedMeasurement:
    variances = np.stack([det.sigma_m ** 2 for det in group])
    precision = np.sum(1.0 / variances, axis=0)
    covariance = np.diag(1.0 / precision)
    weights = np.array([1.0 / float(np.mean(det.sigma_m ** 2)) for det in group])
    weights /= np.sum(weights)
    position = sum((float(weight) * det.position_enu
                    for weight, det in zip(weights, group)), start=np.zeros(3))
    with_velocity = [(weight, det) for weight, det in zip(weights, group)
                     if det.velocity_enu is not None]
    velocity = None
    if with_velocity:
        velocity_weights = np.array([item[0] for item in with_velocity])
        velocity_weights /= np.sum(velocity_weights)
        velocity = sum((float(weight) * det.velocity_enu
                        for weight, (_, det) in zip(velocity_weights, with_velocity)),
                       start=np.zeros(3))
    return FusedMeasurement(
        epoch=group[0].epoch,
        position=position,
        velocity=velocity,
        covariance=covariance,
        sources=[det.source for det in group],
    )


class TargetTracker:
    def __init__(self, process_noise: float):
        self.process_noise = float(process_noise)
        self.initialized = False
        self.epoch = 0.0
        self.last_measurement_epoch = 0.0
        self.state = np.zeros(6)
        self.covariance = np.eye(6)
        self.measurement_count = 0
        self.outlier_count = 0

    def _predict(self, epoch: float) -> None:
        dt = max(0.0, float(epoch) - self.epoch)
        transition = np.eye(6)
        transition[:3, 3:] = np.eye(3) * dt
        noise_input = np.zeros((6, 3))
        noise_input[:3] = np.eye(3) * (0.5 * dt * dt)
        noise_input[3:] = np.eye(3) * dt
        process_covariance = (self.process_noise ** 2) * noise_input @ noise_input.T
        self.state = transition @ self.state
        self.covariance = (transition @ self.covariance @ transition.T
                           + process_covariance)
        self.epoch = float(epoch)

    def update(self, group: list[Detection]) -> bool:
        measurement = fuse_measurements(group)
        if not self.initialized:
            velocity = (measurement.velocity if measurement.velocity is not None
                        else np.zeros(3))
            self.state = np.concatenate([measurement.position, velocity])
            self.covariance = np.diag([
                measurement.covariance[0, 0], measurement.covariance[1, 1],
                measurement.covariance[2, 2], 900.0, 900.0, 900.0,
            ])
            self.epoch = measurement.epoch
            self.last_measurement_epoch = measurement.epoch
            self.initialized = True
            self.measurement_count += len(group)
            return True
        self._predict(measurement.epoch)
        innovation = measurement.position - self.state[:3]
        position_covariance = self.covariance[:3, :3] + measurement.covariance
        gate = max(180.0, 4.0 * math.sqrt(max(0.0, float(np.trace(position_covariance)))))
        if float(np.linalg.norm(innovation)) > gate:
            self.outlier_count += len(group)
            return False
        observation = np.zeros((3, 6))
        observation[:, :3] = np.eye(3)
        innovation_covariance = (observation @ self.covariance @ observation.T
                                 + measurement.covariance)
        kalman_gain = self.covariance @ observation.T @ np.linalg.inv(innovation_covariance)
        self.state = self.state + kalman_gain @ innovation
        if measurement.velocity is not None:
            self.state[3:] = 0.7 * self.state[3:] + 0.3 * measurement.velocity
        identity = np.eye(6)
        residual = identity - kalman_gain @ observation
        self.covariance = (residual @ self.covariance @ residual.T
                           + kalman_gain @ measurement.covariance @ kalman_gain.T)
        self.last_measurement_epoch = measurement.epoch
        self.measurement_count += len(group)
        return True

    def advance(self, epoch: float) -> None:
        self._predict(epoch)


class CooperativePursuit:
    def __init__(self, frame: LocalFrame, starts_enu: np.ndarray,
                 config: PursuitConfig):
        self.frame = frame
        self.positions = np.asarray(starts_enu, dtype=float).copy()
        if self.positions.shape != (3, 3):
            raise ValueError("必须提供三架无人机的初始位置")
        self.velocities = np.zeros((3, 3))
        self.config = config
        self.assignment: Optional[tuple[int, int, int]] = None

    @staticmethod
    def _target_axes(velocity: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        horizontal = np.array([velocity[0], velocity[1], 0.0])
        if np.linalg.norm(horizontal) < 0.5:
            forward = np.array([0.0, 1.0, 0.0])
        else:
            forward = horizontal / np.linalg.norm(horizontal)
        right = np.array([forward[1], -forward[0], 0.0])
        return forward, right

    def _ring_slots(self, center: np.ndarray, velocity: np.ndarray,
                    assignment: tuple[int, int, int]) -> np.ndarray:
        forward, right = self._target_axes(velocity)
        slots = []
        vertical = (self.config.vertical_separation, 0.0,
                    -self.config.vertical_separation)
        for slot in assignment:
            angle = slot * 2.0 * math.pi / 3.0
            radial = math.cos(angle) * forward + math.sin(angle) * right
            slots.append(center + self.config.ring_radius * radial
                         + np.array([0.0, 0.0, vertical[slot]]))
        return np.asarray(slots)

    def _best_assignment(self, center: np.ndarray,
                         velocity: np.ndarray) -> tuple[int, int, int]:
        best = None
        best_cost = float("inf")
        for assignment in itertools.permutations(range(3)):
            goals = self._ring_slots(center, velocity, assignment)
            cost = sum(float(np.linalg.norm(self.positions[i] - goals[i]))
                       for i in range(3))
            if cost < best_cost:
                best = assignment
                best_cost = cost
        return best or (0, 1, 2)

    def _goals(self, phase: str, target_position: np.ndarray,
               target_velocity: np.ndarray) -> np.ndarray:
        cfg = self.config
        forward, right = self._target_axes(target_velocity)
        goals = []
        if phase == "encircle":
            center = target_position + target_velocity * 0.8
            if self.assignment is None:
                self.assignment = self._best_assignment(center, target_velocity)
            return self._ring_slots(center, target_velocity, self.assignment)
        for i in range(3):
            distance = float(np.linalg.norm(target_position - self.positions[i]))
            horizon = min(cfg.max_prediction_s, distance / max(cfg.max_speed, 1.0))
            center = target_position + target_velocity * horizon
            side = (i - 1) * cfg.ring_radius
            if phase == "tracking":
                back = max(2.2 * cfg.ring_radius, 250.0) * (1.0 + 0.08 * i)
            else:
                back = 1.15 * cfg.ring_radius
            goals.append(center - back * forward + side * right)
        return np.asarray(goals)

    def _separation_acceleration(self) -> np.ndarray:
        acceleration = np.zeros((3, 3))
        cfg = self.config
        for i, j in itertools.combinations(range(3), 2):
            delta = self.positions[i] - self.positions[j]
            distance = float(np.linalg.norm(delta))
            if 1e-6 < distance < cfg.safety_distance:
                direction = delta / distance
                strength = 2.0 * cfg.max_accel * (1.0 - distance / cfg.safety_distance)
                acceleration[i] += strength * direction
                acceleration[j] -= strength * direction
        return acceleration

    def step(self, goals: np.ndarray, target_velocity: np.ndarray,
             phase: str) -> None:
        cfg = self.config
        separation = self._separation_acceleration()
        for i in range(3):
            error = goals[i] - self.positions[i]
            gain = 1.4 if phase == "encircle" else 0.9
            desired_velocity = target_velocity + gain * error
            speed = float(np.linalg.norm(desired_velocity))
            if speed > cfg.max_speed:
                desired_velocity *= cfg.max_speed / speed
            acceleration = ((desired_velocity - self.velocities[i]) / 0.45
                            + separation[i])
            accel_norm = float(np.linalg.norm(acceleration))
            if accel_norm > cfg.max_accel:
                acceleration *= cfg.max_accel / accel_norm
            self.velocities[i] += acceleration * cfg.dt
            speed = float(np.linalg.norm(self.velocities[i]))
            if speed > cfg.max_speed:
                self.velocities[i] *= cfg.max_speed / speed
            self.positions[i] += self.velocities[i] * cfg.dt
            if self.positions[i, 2] < cfg.min_alt:
                self.positions[i, 2] = cfg.min_alt
                self.velocities[i, 2] = max(0.0, self.velocities[i, 2])


def _validate_config(config: PursuitConfig) -> None:
    if not 0.01 <= config.dt <= 1.0:
        raise ValueError("dt 应在 0.01～1.0 秒之间")
    if config.max_speed <= 0 or config.max_accel <= 0:
        raise ValueError("最大速度和最大加速度必须大于 0")
    if config.ring_radius <= config.safety_distance:
        raise ValueError("围捕半径必须大于机间安全距离")
    if not 0 < config.encircle_distance < config.escape_distance:
        raise ValueError("围捕进入距离必须大于 0 且小于脱离距离")
    if config.max_duration_s <= 0 or config.tail_s < 0:
        raise ValueError("仿真时长必须大于 0，结束后延伸时间不能为负")


def simulate_pursuit(groups: list[list[Detection]], frame: LocalFrame,
                     starts_enu: np.ndarray, config: PursuitConfig) -> dict[str, Any]:
    if not groups:
        raise ValueError("没有可用于跟踪的检测数据")
    _validate_config(config)
    tracker = TargetTracker(config.process_noise)
    pursuit = CooperativePursuit(frame, starts_enu, config)
    start_epoch = groups[0][0].epoch
    last_detection_epoch = groups[-1][0].epoch
    final_epoch = min(last_detection_epoch + config.tail_s,
                      start_epoch + config.max_duration_s)
    phase = "tracking"
    capture_elapsed = 0.0
    capture_epoch = None
    group_index = 0
    history = []

    epoch = start_epoch
    while epoch <= final_epoch + 1e-9:
        while group_index < len(groups) and groups[group_index][0].epoch <= epoch + 1e-9:
            tracker.update(groups[group_index])
            group_index += 1
        if not tracker.initialized:
            break
        tracker.advance(epoch)
        target_position = tracker.state[:3].copy()
        target_velocity = tracker.state[3:].copy()
        distances = np.linalg.norm(pursuit.positions - target_position, axis=1)
        if phase == "tracking" and float(np.min(distances)) <= config.pursuit_distance:
            phase = "pursuit"
        if phase == "pursuit" and float(np.max(distances)) <= config.encircle_distance:
            phase = "encircle"
            pursuit.assignment = None
        elif phase == "encircle" and float(np.max(distances)) > config.escape_distance:
            phase = "pursuit"
            pursuit.assignment = None
        goals = pursuit._goals(phase, target_position, target_velocity)
        formation_errors = np.linalg.norm(pursuit.positions - goals, axis=1)
        max_formation_error = float(np.max(formation_errors))
        if (phase == "encircle" and max_formation_error <= config.capture_tolerance
                and float(np.max(distances)) <= config.ring_radius + 1.5 * config.capture_tolerance):
            capture_elapsed += config.dt
            if capture_epoch is None and capture_elapsed + 1e-9 >= config.capture_hold_s:
                capture_epoch = epoch
        else:
            capture_elapsed = 0.0
        output_phase = "captured" if capture_epoch is not None else phase
        history.append({
            "epoch": float(epoch),
            "phase": output_phase,
            "target_position": target_position,
            "target_velocity": target_velocity,
            "positions": pursuit.positions.copy(),
            "velocities": pursuit.velocities.copy(),
            "goals": goals.copy(),
            "distances": distances.copy(),
            "formation_errors": formation_errors.copy(),
            "max_formation_error": max_formation_error,
            "track_age": max(0.0, epoch - tracker.last_measurement_epoch),
        })
        if capture_epoch is not None and epoch >= capture_epoch + 2.0 - 1e-9:
            break
        pursuit.step(goals, target_velocity, phase)
        epoch = start_epoch + (len(history)) * config.dt

    if not history:
        raise ValueError("目标跟踪未能初始化")
    positions = np.asarray([row["positions"] for row in history])
    velocities = np.asarray([row["velocities"] for row in history])
    speeds = np.linalg.norm(velocities, axis=2)
    separations = []
    for row in positions:
        separations.extend(float(np.linalg.norm(row[i] - row[j]))
                           for i, j in itertools.combinations(range(3), 2))
    return {
        "history": history,
        "summary": {
            "target_id": int(groups[0][0].target_id),
            "start_epoch": start_epoch,
            "end_epoch": history[-1]["epoch"],
            "duration_s": round(history[-1]["epoch"] - start_epoch + config.dt, 3),
            "samples_per_interceptor": len(history),
            "detections_used": tracker.measurement_count,
            "detections_rejected": tracker.outlier_count,
            "captured": capture_epoch is not None,
            "capture_epoch": capture_epoch,
            "capture_time_s": (round(capture_epoch - start_epoch, 3)
                               if capture_epoch is not None else None),
            "final_phase": history[-1]["phase"],
            "final_max_formation_error_m": round(history[-1]["max_formation_error"], 3),
            "max_interceptor_speed_mps": round(float(np.max(speeds)), 3),
            "min_interceptor_separation_m": round(float(np.min(separations)), 3),
            "max_track_age_s": round(max(row["track_age"] for row in history), 3),
        },
    }


def default_starts(scene: Scene, frame: LocalFrame) -> np.ndarray:
    offsets = np.array([[-80.0, -50.0, 0.0], [0.0, 90.0, 0.0],
                        [80.0, -50.0, 0.0]])
    center_enu = frame.geodetic_to_enu(*scene.center)
    center_enu[2] += 80.0
    return center_enu + offsets


def _geo_rows(frame: LocalFrame, positions: np.ndarray) -> list[list[float]]:
    return [list(frame.enu_to_geodetic(*position)) for position in positions]


def write_outputs(result: dict[str, Any], frame: LocalFrame, out_dir: Path,
                  config: PursuitConfig, skipped: Counter) -> dict[str, str]:
    out_dir.mkdir(parents=True, exist_ok=True)
    history = result["history"]
    summary = dict(result["summary"])
    summary["detections_skipped"] = dict(skipped)
    summary["config"] = asdict(config)
    summary["algorithm"] = "constant-velocity Kalman + predictive pursuit + triangular encirclement"

    json_interceptors = [[] for _ in range(3)]
    target_track = []
    csv_path = out_dir / "interceptor_trajectories.csv"
    with csv_path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow([
            "epoch", "time_s", "phase", "interceptor_id", "lon", "lat", "alt",
            "ve", "vn", "vu", "speed_mps", "distance_to_target_m",
            "formation_error_m", "target_est_lon", "target_est_lat",
            "target_est_alt", "track_age_s",
        ])
        start_epoch = history[0]["epoch"]
        for row in history:
            target_geo = frame.enu_to_geodetic(*row["target_position"])
            target_track.append({
                "epoch": row["epoch"],
                "time_s": round(row["epoch"] - start_epoch, 3),
                "location": list(target_geo),
                "velocity_enu": row["target_velocity"].tolist(),
                "track_age_s": round(row["track_age"], 3),
            })
            interceptor_geo = _geo_rows(frame, row["positions"])
            for i in range(3):
                speed = float(np.linalg.norm(row["velocities"][i]))
                writer.writerow([
                    f"{row['epoch']:.3f}", f"{row['epoch'] - start_epoch:.3f}",
                    row["phase"], f"Interceptor_{i + 1}",
                    f"{interceptor_geo[i][0]:.10f}", f"{interceptor_geo[i][1]:.10f}",
                    f"{interceptor_geo[i][2]:.3f}",
                    *[f"{value:.4f}" for value in row["velocities"][i]],
                    f"{speed:.4f}", f"{row['distances'][i]:.3f}",
                    f"{row['formation_errors'][i]:.3f}",
                    f"{target_geo[0]:.10f}", f"{target_geo[1]:.10f}",
                    f"{target_geo[2]:.3f}", f"{row['track_age']:.3f}",
                ])
                json_interceptors[i].append({
                    "epoch": row["epoch"],
                    "time_s": round(row["epoch"] - start_epoch, 3),
                    "phase": row["phase"],
                    "location": interceptor_geo[i],
                    "velocity_enu": row["velocities"][i].tolist(),
                    "speed_mps": speed,
                    "distance_to_target_m": float(row["distances"][i]),
                    "formation_error_m": float(row["formation_errors"][i]),
                })

    json_path = out_dir / "interceptor_trajectories.json"
    payload = {
        "summary": summary,
        "target_track": target_track,
        "interceptors": [
            {"id": f"Interceptor_{i + 1}", "trajectory": json_interceptors[i]}
            for i in range(3)
        ],
    }
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2,
                                    allow_nan=False), encoding="utf-8")

    waypoint_path = out_dir / "interceptor_targets.yaml"
    stride = max(1, int(round(1.0 / config.dt)))
    waypoint_targets = []
    for i in range(3):
        sampled = json_interceptors[i][::stride]
        if not sampled or sampled[-1]["epoch"] != json_interceptors[i][-1]["epoch"]:
            sampled.append(json_interceptors[i][-1])
        waypoint_targets.append({
            "id": 9001 + i,
            "name": f"我方围捕无人机-{i + 1}",
            "model": "INTERCEPTOR",
            "class_cn": "我方无人机",
            "team": 90,
            "rcs_m2": 0.1,
            "speed_mps": config.max_speed,
            "max_accel": config.max_accel,
            "threat": {"value": 0.0, "grade": "无", "function": "跟踪围捕"},
            "waypoints": [item["location"] for item in sampled],
        })
    waypoint_path.write_text(yaml.safe_dump(
        {"targets": waypoint_targets}, allow_unicode=True, sort_keys=False,
        default_flow_style=None), encoding="utf-8")
    return {"csv": str(csv_path), "json": str(json_path), "yaml": str(waypoint_path)}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="读取项目检测消息，使用三架无人机协同跟踪、追击并围捕一个目标")
    parser.add_argument("--detections", required=True, type=Path,
                        help="AA01/AA02/AA04/AA00/AA05 的 JSON、JSONL 或航迹 CSV")
    parser.add_argument("--scene", required=True, type=Path,
                        help="原场景 YAML，用于确定坐标原点、默认起飞点和目标高度")
    parser.add_argument("--out", required=True, type=Path, help="轨迹输出目录")
    parser.add_argument("--target-id", type=int, default=None,
                        help="要围捕的目标 ID；默认选择检测记录最多的目标")
    parser.add_argument("--default-alt", type=float, default=None,
                        help="AA02 二维检测缺少高度时使用的默认高度")
    parser.add_argument("--start", action="append", nargs=3, type=float,
                        metavar=("LON", "LAT", "ALT"),
                        help="我方无人机初始经纬高；重复三次，顺序对应 1～3 号机")
    parser.add_argument("--dt", type=float, default=0.2, help="轨迹输出与控制步长，单位秒")
    parser.add_argument("--max-speed", type=float, default=80.0, help="拦截机最大速度 m/s")
    parser.add_argument("--max-accel", type=float, default=8.0, help="拦截机最大加速度 m/s²")
    parser.add_argument("--ring-radius", type=float, default=120.0, help="围捕半径 m")
    parser.add_argument("--tail-s", type=float, default=15.0,
                        help="末次检测后继续预测和控制的时间")
    parser.add_argument("--max-duration", type=float, default=240.0, help="最长推演时间 s")
    return parser


def main(argv: Optional[list[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    scene = Scene.load(str(args.scene))
    frame = scene.frame()
    detections, skipped = read_detections(
        args.detections, frame, scene, target_id=args.target_id,
        default_alt=args.default_alt)
    if not detections:
        raise ValueError("没有读取到有效的三维目标检测；AA03 纯像素坐标需要先做三维重建")
    if args.start:
        if len(args.start) != 3:
            raise ValueError("--start 必须恰好重复三次")
        starts = np.asarray([frame.geodetic_to_enu(*start) for start in args.start])
    else:
        starts = default_starts(scene, frame)
    config = PursuitConfig(
        dt=args.dt,
        max_speed=args.max_speed,
        max_accel=args.max_accel,
        ring_radius=args.ring_radius,
        tail_s=args.tail_s,
        max_duration_s=args.max_duration,
        min_alt=float(scene.center[2]) + 20.0,
    )
    result = simulate_pursuit(group_detections(detections), frame, starts, config)
    outputs = write_outputs(result, frame, args.out, config, skipped)
    print(json.dumps({"summary": result["summary"], "outputs": outputs},
                     ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError, json.JSONDecodeError, yaml.YAMLError) as exc:
        print(f"协同围捕失败：{exc}", file=sys.stderr)
        raise SystemExit(2)
