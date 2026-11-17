# -*- coding: utf-8 -*-
"""
generator.py —— 仿真主引擎
================================================================
把"场景 + 航迹 + 四类传感器"跑成一条时间线，每帧产出接口消息。

一帧里发生的事：
  1. 按 SimClock 推进时间（统一时间戳）
  2. 查每条航迹在该时刻的真值状态（经纬高/速度/加速度/朝向）
  3. 各传感器按自己的更新率决定本帧是否出数：
       主动雷达(AA01)  : 单站量测 = 真值+噪声 -> 一条消息
       被动雷达(AA02)  : 多站联合，各站出 DOA，交叉定位 -> 每目标一条消息
       光学(AA03)      : 几何投影到像素 -> 一条消息（含图片/元数据）
       声学(AA04)      : 阵列测向 + 定位 -> 一条消息
  4. 可选：输出 AA00/AA05 融合结果（真值口径，供自测对比）
  5. 发布到总线 + 落盘 + 字段自检

用法：
    from simgen.scene import Scene
    from simgen.generator import SimEngine
    sc = Scene.load("configs/scene_demo.yaml")
    eng = SimEngine(sc, out_root="output", bus_kind="jsonl")
    report = eng.run()
"""

from __future__ import annotations

import os
import time
from typing import Any, Dict, List, Optional

import numpy as np

from .bus import BaseBus, make_bus
from .clock import SimClock
from .geo import format_lonlat_string
from .messages import (TOPIC_DATA_READY, TOPIC_RESULT, TOPIC_SIM_END,
                       TOPIC_SIM_START, build_data_ready, build_fusion,
                       build_sim_start, safe_json)
from .recorder import Recorder
from .scene import Scene, SENSOR_CODE
from .sensors.base import TargetState, make_sensor
from .sensors.optical import OpticalSensor
from .sensors.passive_radar import build_net_message
from .trajectory import build_trajectory
from .validator import validate_many


class SimEngine:
    def __init__(self, scene: Scene, out_root: str = "output",
                 bus_kind: str = "null", seed: int = 42,
                 emit_fusion: bool = True, feature_every: int = 5,
                 bus: Optional[BaseBus] = None, verbose: bool = True,
                 bus_kwargs: Optional[Dict[str, Any]] = None):
        self.scene = scene
        self.out_root = out_root
        self.seed = seed
        self.emit_fusion = emit_fusion
        self.feature_every = max(1, int(feature_every))
        self.verbose = verbose
        self.bus = bus or make_bus(bus_kind, **(bus_kwargs or {}))
        self.rng = np.random.default_rng(seed)
        self.recorder = Recorder(out_root, scene.projectname, scene.batch)
        self.clock = SimClock(scene.start_time, scene.step_ms, scene.steps)
        self.dt = scene.step_ms / 1000.0

        self.frame = scene.frame()
        self.trajs: Dict[int, Any] = {}
        self.sensors: Dict[str, Any] = {}
        self.messages: List[Dict[str, Any]] = []
        self.uploaded_files: List[Dict[str, Any]] = []

    # ------------------------------------------------------------------
    def prepare(self) -> None:
        sc = self.scene
        for t in sc.targets:
            wp = t.waypoints if len(t.waypoints) >= 2 else (
                t.waypoints * 2 if t.waypoints else [sc.center, sc.center])
            self.trajs[t.id] = build_trajectory(
                wp, self.frame,
                duration_s=sc.duration_s, step_ms=sc.step_ms,
                max_speed=max(t.speed_mps, 1.0), max_accel=t.max_accel,
                speed_mps=t.speed_mps)
        for s in sc.sensors:
            self.sensors[s.id] = make_sensor(s, self.frame)

        self.sensor_by_kind: Dict[str, List[Any]] = {}
        for s in sc.sensors:
            self.sensor_by_kind.setdefault(s.kind, []).append(self.sensors[s.id])

        msg = build_sim_start(sc)
        self.recorder.write_sim_start(msg)
        self.bus.publish(TOPIC_SIM_START, msg)
        self.messages.append(msg)
        if self.verbose:
            print(f"[准备完成] 场景={sc.projectname} 目标={len(sc.targets)} "
                  f"传感器={len(sc.sensors)} 总时长={sc.duration_s}s 步长={sc.step_ms}ms")

    # ------------------------------------------------------------------
    def states_at(self, t: float) -> Dict[int, TargetState]:
        out: Dict[int, TargetState] = {}
        for spec in self.scene.targets:
            if t < spec.start_offset_s:
                continue
            tr = self.trajs[spec.id]
            st = tr.state_at(max(0.0, t - spec.start_offset_s))
            out[spec.id] = TargetState(
                target_id=spec.id, class_cn=spec.class_cn, model=spec.model,
                lon=st["lon"], lat=st["lat"], alt=st["alt"],
                enu=self.frame.geodetic_to_enu(st["lon"], st["lat"], st["alt"]),
                enu_vel=st["enu_vel"], enu_acc=st["enu_acc"],
                heading_az=st["heading_az"], heading_el=st["heading_el"],
                rcs_m2=spec.rcs_m2, emitter=spec.emitter, acoustic=spec.acoustic,
                optical=spec.optical, threat=spec.threat, team=spec.team)
        return out

    # ------------------------------------------------------------------
    def _optics_boresight(self, sensor, states: Dict[int, TargetState]):
        """光学云台：若配置 auto_track，则指向最近的可见目标。"""
        auto = bool(getattr(sensor.spec, "auto_track", False))
        if not auto or not states:
            return sensor.spec.boresight_az_deg, sensor.spec.boresight_el_deg
        best, best_r = None, 1e18
        for st in states.values():
            r = float(np.linalg.norm(st.enu - sensor.enu_pos))
            if r < best_r:
                best, best_r = st, r
        from .geo import enu_to_az_el
        az, el, _ = enu_to_az_el(best.enu - sensor.enu_pos)
        return az, el

    # ------------------------------------------------------------------
    def run(self) -> Dict[str, Any]:
        self.prepare()
        sc = self.scene
        t0 = time.time()
        frame_count = 0

        for idx, tsim, epoch, ts17 in self.clock:
            states = self.states_at(tsim)
            if not states:
                continue
            frame_count += 1

            # ---- 真值落盘 ----
            for tid, st in states.items():
                self.recorder.write_truth_row([
                    ts17, f"{tsim:.3f}", tid, st.class_cn, st.model,
                    f"{st.lon:.8f}", f"{st.lat:.8f}", f"{st.alt:.2f}",
                    f"{st.enu_vel[0]:.4f}", f"{st.enu_vel[1]:.4f}", f"{st.enu_vel[2]:.4f}",
                    f"{float(np.linalg.norm(st.enu_vel)):.3f}", f"{st.heading_az:.3f}",
                ])

            # ---- 主动雷达 AA01 ----
            for sensor in self.sensor_by_kind.get("active_radar", []):
                if not self._tick(sensor, tsim):
                    continue
                dets = sensor.scan(list(states.values()), self.rng)
                dets += sensor.false_alarms(self.rng)
                measured = {}
                for d in dets:
                    if d.target_id >= 0:
                        measured[d.target_id] = sensor._measure(states[d.target_id], d, self.rng)
                msg = sensor.build_message(sc.projectname, sc.batch, epoch, dets,
                                          record_id=str(idx), measured=measured,
                                          state_map=states)
                self._emit(f"AA01_{sensor.spec.id}", msg, TOPIC_RESULT)
                for d in dets:
                    if d.target_id < 0:
                        continue
                    m = measured[d.target_id]
                    self.recorder.append_track("AA01", sensor.spec.id, d.target_id, [
                        ts17, states[d.target_id].class_cn, d.target_id,
                        f"{m['location'][0]:.8f}", f"{m['location'][1]:.8f}", f"{m['location'][2]:.2f}",
                        f"{m['speed'][0]:.3f}", f"{m['speed'][1]:.3f}", f"{m['speed'][2]:.3f}",
                        f"{m['rcs']:.3f}"])
                if idx % self.feature_every == 0:
                    d = self.recorder.feature_dir(f"AA01_{sensor.spec.id}")
                    fn = os.path.join(d, f"{ts17}_AA01_{sensor.spec.id}_RD.jpg.png")
                    sensor.feature_image(dets, fn, seed=idx)

            # ---- 被动雷达 AA02（多站联合）----
            receivers = self.sensor_by_kind.get("passive_radar", [])
            if receivers and self._tick(receivers[0], tsim):
                for tid, st in states.items():
                    station_measures = []
                    for rx in receivers:
                        dets = rx.scan([st], self.rng)
                        for d in dets:
                            station_measures.append(rx._measure(st, d, self.rng))
                    if not station_measures:
                        continue
                    msg = build_net_message(sc.projectname, sc.batch, epoch, st,
                                            station_measures, self.frame,
                                            record_id=str(idx))
                    self._emit(f"AA02_{receivers[0].spec.id}", msg, TOPIC_RESULT)
                    s0 = station_measures[0]
                    self.recorder.append_track("AA02", receivers[0].spec.id, tid, [
                        ts17, st.class_cn, tid,
                        f"{msg['target_info'][0]['location'][0]:.8f}",
                        f"{msg['target_info'][0]['location'][1]:.8f}",
                        f"{s0['pw']:.4f}", f"{s0['pa']:.2f}", f"{s0['rf']:.4f}",
                        f"{s0['prf']:.3f}", f"{s0['doa']:.3f}",
                        s0["inner_mod"], s0["inter_mod"]])
                if idx % self.feature_every == 0:
                    d = self.recorder.feature_dir(f"AA02_{receivers[0].spec.id}")
                    receivers[0].feature_image(list(states.values()),
                                               os.path.join(d, f"{ts17}_AA02_时频图.png"),
                                               seed=idx)

            # ---- 光学 AA03 ----
            for sensor in self.sensor_by_kind.get("optical", []):
                if not self._tick(sensor, tsim):
                    continue
                az, el = self._optics_boresight(sensor, states)
                measured_list = []
                for tid, st in states.items():
                    m = sensor.measure_one(st, az, el, self.rng)
                    if m:
                        measured_list.append(m)
                if not measured_list:
                    continue
                img_ids, urls, previews = [], [], []
                d = self.recorder.feature_dir(f"AA03_{sensor.spec.id}")
                for k, m in enumerate(measured_list):
                    img_ids.append(f"{ts17}_AA03_{sensor.spec.id}_T{m['id']}")
                    # 这里仅登记文件名；真正上传由 messages.upload_file() 在联调时做
                    urls.append(os.path.join(d, f"{ts17}_AA03_{sensor.spec.id}_T{m['id']}.png"))
                    previews.append("")
                    self.recorder.append_track("AA03", sensor.spec.id, m["id"], [
                        ts17, m["id"], m["class"], f"{m['prob']:.3f}",
                        f"{m['location'][0]:.2f}", f"{m['location'][1]:.2f}",
                        f"{m['direction'][0]:.3f}", f"{m['direction'][1]:.3f}",
                        f"{m['width_px']:.2f}", f"{m['height_px']:.2f}"])
                if idx % self.feature_every == 0:
                    sensor.feature_images(d, seed=idx)
                msg = sensor.build_message(sc.projectname, sc.batch, epoch, [],
                                          record_id=str(idx),
                                          measured_list=measured_list,
                                          image_ids=img_ids, file_urls=urls,
                                          preview_urls=previews)
                self._emit(f"AA03_{sensor.spec.id}", msg, TOPIC_RESULT)

            # ---- 声学 AA04 ----
            for sensor in self.sensor_by_kind.get("acoustic", []):
                if not self._tick(sensor, tsim):
                    continue
                measured_list = []
                for tid, st in states.items():
                    m = sensor.measure_one(st, self.rng)
                    if m:
                        measured_list.append(m)
                if not measured_list:
                    continue
                d = self.recorder.feature_dir(f"AA04_{sensor.spec.id}")
                for m in measured_list:
                    self.recorder.append_track("AA04", sensor.spec.id, m["id"], [
                        ts17, m["id"], m["class"],
                        f"{m['location'][0]:.8f}", f"{m['location'][1]:.8f}",
                        f"{m['location'][2]:.2f}",
                        f"{m['direction'][0]:.3f}", f"{m['direction'][1]:.3f}"])
                if idx % self.feature_every == 0:
                    f0 = list(states.values())[0].acoustic.spectrum_peak_hz
                    sensor.feature_image(os.path.join(d, f"{ts17}_AA04_梅尔图.png"),
                                         f0=f0, seed=idx)
                msg = sensor.build_message(sc.projectname, sc.batch, epoch, [],
                                          record_id=str(idx),
                                          measured_list=measured_list,
                                          image_ids=[f"{ts17}_AA04_{sensor.spec.id}"]
                                          if measured_list else [],
                                          file_urls=[os.path.join(
                                              self.recorder.feature_dir(f"AA04_{sensor.spec.id}"),
                                              f"{ts17}_AA04_梅尔图.png")] if measured_list else [])
                self._emit(f"AA04_{sensor.spec.id}", msg, TOPIC_RESULT)

            # ---- 融合 AA00（可选，自测用）----
            if self.emit_fusion:
                msg = self._fusion_message(states, idx, epoch, ts17)
                self._emit("AA00_fusion", msg, TOPIC_RESULT)

        # ---- 仿真结束 ----
        end_msg = build_data_ready(sc.projectname, sc.batch, "activesensor",
                                   self.clock.start_epoch, self.clock.end_epoch,
                                   0, end_flag=True, sim_id=f"sim_{sc.projectname}")
        self.bus.publish(TOPIC_SIM_END, end_msg)
        self.messages.append(end_msg)

        report = self._finalize(t0, frame_count)
        return report

    # ------------------------------------------------------------------
    def _fusion_message(self, states: Dict[int, TargetState], idx: int,
                        epoch: int, ts17: str) -> Dict[str, Any]:
        """真值口径的融合结果（供自测；真正的融合由拓尔思做）。"""
        targets = []
        sensor_list = [f"{SENSOR_CODE[s.kind]}-{s.id}" for s in self.scene.sensors]
        for tid, st in states.items():
            targets.append({
                "type": st.class_cn,
                "class": st.model,
                "id": int(tid),
                "location": [st.lon, st.lat, st.alt],
                "speed": [float(st.enu_vel[0]), float(st.enu_vel[1]), float(st.enu_vel[2]), 0.0],
                "acceleration": [float(st.enu_acc[0]), float(st.enu_acc[1]), float(st.enu_acc[2])],
                "threat_value": float(st.threat.value),
                "threat_grade": st.threat.grade,
                "function": st.threat.function,
                "features": f"./output/features/{st.model}",
            })
        return build_fusion(self.scene.projectname, self.scene.batch, epoch,
                            sensor_list, targets, sensor_group_id=1,
                            sensor_type="AA00", record_id=str(idx))

    # ------------------------------------------------------------------
    def _tick(self, sensor, tsim: float) -> bool:
        """按传感器更新率决定本帧是否出数。"""
        hz = float(getattr(sensor.spec, "update_hz", 1.0)) or 1.0
        period = 1.0 / hz
        if period <= self.dt:
            return True
        return abs(tsim % period) < 1e-6

    def _emit(self, key: str, msg: Dict[str, Any], topic) -> None:
        msg = safe_json(msg)            # 净化：去内部字段 + 保证可 JSON 序列化
        self.messages.append(msg)
        self.recorder.append_message(key, msg)
        self.bus.publish(topic, msg)

    # ------------------------------------------------------------------
    def _finalize(self, t0: float, frames: int) -> Dict[str, Any]:
        # 只校验带 sensor_type 的模态结果消息（仿真起止/待识别数据另有结构）
        checkable = [m for m in self.messages
                     if m.get("type") == "simData" and m.get("sensor_type")]
        rep = validate_many(checkable)
        rep["simStart_ok"] = self.messages[0].get("type") == "simStart"
        rep["frames"] = frames
        rep["elapsed_s"] = round(time.time() - t0, 3)
        rep["bus_stats"] = self.bus.stats()
        self.recorder.write_report("validate_report.json", rep)
        self.recorder.close()
        self.bus.close()
        if self.verbose:
            print(f"[完成] 帧数={frames} 消息={rep['total']} 校验通过={rep['passed']} "
                  f"失败={rep['failed']} 用时={rep['elapsed_s']}s")
            print(f"[输出目录] {self.recorder.root}")
        return rep
