# -*- coding: utf-8 -*-
"""
drive_targets.py —— 让 UE 里的目标真的按航迹飞起来
================================================================
这是"任务一 → 任务二"之间的那一环，之前缺的就是它。

它干三件事（三件事在同一个循环里完成，所以真值和画面天然同步）：
  1. 把每个目标（UAV1、UAV2…）按配置的航迹摆到 UE 场景里对应的位置
     —— UE 里能看见目标在飞（而不是站着不动）
  2. 从 UE 读回目标的真实位置（NED -> 经纬高），作为"真值"落盘
     truth/truth_track.csv（格式与 demo_mock 完全一致，下游无感）
  3. 拿着这份真值，跑雷达/被动/声学模型，产出 AA01/AA02/AA04 接口消息
     （光学 AA03 交给 optical_capture.py，因为那边要取 UE 真画面）

原理：
  继承 SimEngine，只把「真值从哪来」换掉 —— 从"解析航迹算出来的"换成
  "UE 里读回来的"。其余（时间戳、接口消息、字段自检、MQTT）完全复用，
  所以离线跑和联机跑出来的数据格式一模一样。

用法（两种模式）：

  A) 离线干跑（不用开 UE，验证代码路径是否正常，推荐先跑这个）
     python -m airsim_bridge.drive_targets --scene configs/scene_tianjin_5km_smoke.yaml --dry-run

  B) 真连 UE（先 Play 起 UE 项目，再跑）
     python -m airsim_bridge.drive_targets --scene configs/scene_beijing_10km_multimodal.yaml
     python -m airsim_bridge.drive_targets --scene ... --loop           # 循环飞，方便演示
     python -m airsim_bridge.drive_targets --scene ... --visual-only --realtime
     python -m airsim_bridge.drive_targets --list                       # 只看 UE 里有几个载具
"""
from __future__ import annotations

import argparse
import math
import os
import sys
import time
from typing import Any, Dict, List, Optional

import numpy as np

if __package__ in (None, ""):
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from simgen.generator import SimEngine                       # noqa: E402
from simgen.scene import Scene                               # noqa: E402
from simgen.sensors.base import TargetState                  # noqa: E402

TRY_IMPORT_MSG = (
    "没找到 airsim / cosysairsim 模块（Python 客户端）。\n"
    "  UE4.27 请先安装：  pip install airsim==1.8.1\n"
    "  或者用 --dry-run 先做离线验证（不需要 UE）"
)


def _import_airsim():
    try:
        import airsim
        return airsim
    except Exception:
        pass
    try:
        import cosysairsim as airsim
        return airsim
    except Exception as e:
        raise RuntimeError(TRY_IMPORT_MSG) from e


def _euler_to_quat(airsim, pitch_deg: float, yaw_deg: float, roll_deg: float = 0.0):
    """Z-Y-X 欧拉角 -> AirSim 四元数（pitch 向下为负）。"""
    cr, sr = math.cos(math.radians(roll_deg) / 2), math.sin(math.radians(roll_deg) / 2)
    cp, sp = math.cos(math.radians(pitch_deg) / 2), math.sin(math.radians(pitch_deg) / 2)
    cy, sy = math.cos(math.radians(yaw_deg) / 2), math.sin(math.radians(yaw_deg) / 2)
    q = airsim.Quaternionr(0, 0, 0, 0)
    q.w_val = cr * cp * cy + sr * sp * sy
    q.x_val = sr * cp * cy - cr * sp * sy
    q.y_val = cr * sp * cy + sr * sp * sy
    q.z_val = cr * cp * sy - sr * sp * cy
    return q


def _to_cesium_airsim_ned(ned: np.ndarray) -> np.ndarray:
    """Convert geographic NED to the UE axes used by Cesium (East/South/Up)."""
    return np.array([ned[1], -ned[0], ned[2]], dtype=float)


def _from_cesium_airsim_ned(ned: np.ndarray) -> np.ndarray:
    """Convert AirSim's Cesium-adapted axes back to geographic NED."""
    return np.array([-ned[1], ned[0], ned[2]], dtype=float)


# ====================================================================
# 离线替身：不连 UE 也能把整条代码路径跑通
# ====================================================================
class _V3:
    def __init__(self, x, y, z):
        self.x_val, self.y_val, self.z_val = float(x), float(y), float(z)


class _Kin:
    def __init__(self, p, v):
        self.position, self.linear_velocity = p, v


class _State:
    def __init__(self, p, v):
        self.kinematics_estimated = _Kin(p, v)


class _NullClient:
    """假装自己是 AirSim：setPose 之后就记住这个位置，getState 再吐回来。"""

    def __init__(self):
        self.poses: Dict[str, _V3] = {}
        self.vels: Dict[str, _V3] = {}

    def confirmConnection(self):
        return True

    def listVehicles(self):
        return list(self.poses.keys())

    def simSetVehiclePose(self, pose, ignore_collision=False, vehicle_name=""):
        self.poses[vehicle_name] = pose.position
        return True

    def getMultirotorState(self, vehicle_name=""):
        p = self.poses.get(vehicle_name, _V3(0, 0, 0))
        v = self.vels.get(vehicle_name, _V3(0, 0, 0))
        return _State(p, v)


# ====================================================================
# 核心：把"真值来源"换成 UE
# ====================================================================
class AirSimDrivenEngine(SimEngine):
    """和 SimEngine 唯一的区别：states_at() 从 UE 读真值。"""

    def __init__(self, scene: Scene, client, airsim_mod=None, loop: bool = False,
                 pose_hz: float = 20.0, vehicle_prefix: str = "UAV",
                 progress_every: int = 10, realtime: bool = False,
                 use_ue_optical: bool = True, **kwargs):
        super().__init__(scene, **kwargs)
        self.client = client
        self.airsim = airsim_mod
        self.loop = loop
        self.pose_hz = float(pose_hz)
        self.vehicle_prefix = vehicle_prefix
        self.progress_every = max(1, int(progress_every))
        self.realtime = bool(realtime)
        self.use_ue_optical = bool(use_ue_optical)

        # 目标 id -> 载具名（与 build_settings.py 的命名保持一致）
        self.names: Dict[int, str] = {
            t.id: f"{vehicle_prefix}{i}" for i, t in enumerate(scene.targets, start=1)
        }
        # AirSim vehicle poses are local to each vehicle's spawn/home point.
        # settings.json spawns every vehicle at its first waypoint, while the
        # scene trajectories are expressed in the shared Beijing local frame.
        self.spawn_ned: Dict[int, np.ndarray] = {}
        for target in scene.targets:
            wp0 = target.waypoints[0] if target.waypoints else scene.center
            self.spawn_ned[target.id] = _to_cesium_airsim_ned(
                self.frame.geodetic_to_ned(*wp0))
        self._last_t = -1e9
        self._prev_vel: Dict[int, np.ndarray] = {}
        self._prev_ned: Dict[int, np.ndarray] = {}
        self._prev_t = 0.0
        self._frame_count = 0
        self._scale_applied = False

    def prepare(self) -> None:
        super().prepare()
        # AirSim 内置四旋翼默认按 GUI 的 DJI M300 长度 1.2m 作为 1:1。
        # 对其他 GUI 尺寸按长度等比缩放，保持机体比例不变形。
        if self.airsim is not None and not self._scale_applied:
            for spec in self.scene.targets:
                name = self.names[spec.id]
                length_m = float(spec.optical.size_m[0])
                scale = max(0.05, length_m / 1.2)
                try:
                    ok = self.client.simSetObjectScale(
                        name, self.airsim.Vector3r(scale, scale, scale))
                    if not ok:
                        print(f"[警告] UE 未能缩放 {name}，GUI 尺寸仍会用于光学成像投影")
                except Exception as exc:
                    print(f"[警告] 设置 {name} 外形尺寸失败: {exc}")
            self._scale_applied = True
        if self.use_ue_optical:
            # AA03 is produced from real UE RGB/IR frames by optical_capture.py.
            self.sensor_by_kind["optical"] = []

    # -------------------------------------------------- 摆位
    def _push_poses(self, tsim: float) -> None:
        """把各目标按航迹摆到 tsim 时刻的位置（按 pose_hz 细分，保证 UE 里是连续运动）。"""
        sc = self.scene
        step = 1.0 / self.pose_hz
        a = self.airsim

        t_from = tsim if self._last_t < -1e8 else self._last_t
        # 从上一帧到本帧之间补插若干个中间位姿
        n_sub = max(1, int(round((tsim - t_from) / step))) if tsim > t_from else 1
        n_sub = min(n_sub, 200)          # 防止大跳变时卡死
        for k in range(1, n_sub + 1):
            tt = min(tsim, t_from + k * step) if tsim > t_from else tsim
            for spec in sc.targets:
                rel = tt - spec.start_offset_s
                if rel < 0:
                    continue
                st = self.trajs[spec.id].state_at(min(rel, self.trajs[spec.id].duration))
                ned = _to_cesium_airsim_ned(
                    self.frame.geodetic_to_ned(st["lon"], st["lat"], st["alt"]))
                local_ned = ned - self.spawn_ned[spec.id]
                name = self.names[spec.id]
                if a is None:
                    self.client.simSetVehiclePose(
                        _PoseProxy(local_ned), True, vehicle_name=name)
                else:
                    pose = a.Pose(a.Vector3r(float(local_ned[0]),
                                             float(local_ned[1]),
                                             float(local_ned[2])),
                                  _euler_to_quat(a, st["heading_el"],
                                                 st["heading_az"] - 90.0, 0.0))
                    self.client.simSetVehiclePose(pose, True, vehicle_name=name)
            if self.realtime and tsim > t_from and k < n_sub:
                time.sleep(step)
        self._last_t = tsim

    # -------------------------------------------------- 读真值
    def states_at(self, tsim: float) -> Dict[int, TargetState]:
        sc = self.scene
        if not self.loop:
            self._push_poses(tsim)
        else:
            # 循环模式：时间取模
            tmod = tsim % max(sc.duration_s, 1)
            if tmod < self._last_t:
                self._last_t = -1e9          # 回卷，重新开始
            self._push_poses(tmod)

        dt = max(self.dt, 1e-3)
        out: Dict[int, TargetState] = {}

        for spec in sc.targets:
            rel_t = tsim - spec.start_offset_s
            if rel_t < 0:
                continue
            name = self.names[spec.id]
            try:
                s = self.client.getMultirotorState(vehicle_name=name)
                p = s.kinematics_estimated.position
                v = s.kinematics_estimated.linear_velocity
                world_ned = (np.array([p.x_val, p.y_val, p.z_val], dtype=float)
                             + self.spawn_ned[spec.id])
                ned = _from_cesium_airsim_ned(world_ned)
                vned = _from_cesium_airsim_ned(
                    np.array([v.x_val, v.y_val, v.z_val], dtype=float))
            except Exception as e:
                if self._frame_count == 0:
                    print(f"[警告] 读不到载具 {name} 的状态：{e}\n"
                          f"        请确认 UE 已 Play，且 settings.json 里的载具名是 {name}")
                continue

            prev_ned = self._prev_ned.get(spec.id)
            if prev_ned is not None:
                vned = (ned - prev_ned) / dt
            else:
                planned = self.trajs[spec.id].state_at(
                    min(max(rel_t, 0.0), self.trajs[spec.id].duration))["enu_vel"]
                vned = np.array([planned[1], planned[0], -planned[2]], dtype=float)
            self._prev_ned[spec.id] = ned.copy()

            lon, lat, alt = self.frame.ned_to_geodetic(*ned)
            enu = self.frame.geodetic_to_enu(lon, lat, alt)
            # NED 速度 -> ENU 速度（ENU = [东, 北, 天] = [N, E, -D] 的重排）
            enu_vel = np.array([vned[1], vned[0], -vned[2]], dtype=float)

            prev = self._prev_vel.get(spec.id)
            enu_acc = (enu_vel - prev) / dt if prev is not None else np.zeros(3)
            self._prev_vel[spec.id] = enu_vel.copy()

            sp = float(np.linalg.norm(enu_vel[:2]))
            az = math.degrees(math.atan2(enu_vel[0], enu_vel[1])) % 360.0 if sp > 0.2 else \
                float(self.trajs[spec.id].state_at(
                    min(max(rel_t, 0.0), self.trajs[spec.id].duration))["heading_az"])
            el = math.degrees(math.atan2(enu_vel[2], max(sp, 1e-6))) if sp > 0.2 else 0.0

            out[spec.id] = TargetState(
                target_id=spec.id, class_cn=spec.class_cn, model=spec.model,
                lon=float(lon), lat=float(lat), alt=float(alt),
                enu=enu, enu_vel=enu_vel, enu_acc=enu_acc,
                heading_az=az, heading_el=el,
                rcs_m2=spec.rcs_m2, emitter=spec.emitter, acoustic=spec.acoustic,
                optical=spec.optical, threat=spec.threat, team=spec.team)
        return out

    # -------------------------------------------------- 进度
    def _emit(self, key, msg, topic):
        super()._emit(key, msg, topic)
        self._frame_count += 1
        if self.verbose and self._frame_count % self.progress_every == 0:
            n_alive = len([m for m in self.messages
                           if m.get("type") == "simData"])
            print(f"    …已跑 {self._frame_count} 个时刻，累计接口消息 {n_alive} 条")


class _PoseProxy:
    """离线模式下冒充 airsim.Pose（只需要 .position 是 _V3）。"""

    def __init__(self, ned):
        self.position = _V3(ned[0], ned[1], ned[2])


# ====================================================================
def main():
    ap = argparse.ArgumentParser(
        description="驱动 UE 里的目标按航迹飞行，并从 UE 读真值生成多模态数据",
        formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--scene", help="场景 YAML，例如 configs/scene_beijing_10km_multimodal.yaml")
    ap.add_argument("--dry-run", action="store_true",
                    help="不连 UE，用离线替身跑一遍（验证代码路径，推荐先跑）")
    ap.add_argument("--list", action="store_true", help="只列出 UE 里现有的载具名，然后退出")
    ap.add_argument("--loop", action="store_true", help="循环飞（演示用，Ctrl+C 结束）")
    ap.add_argument("--pose-hz", type=float, default=20.0, help="摆位频率 Hz（默认 20，越大越顺滑）")
    ap.add_argument("--realtime", action="store_true",
                    help="按场景时间实时播放，便于与 RGB/红外采集同步")
    ap.add_argument("--visual-only", action="store_true",
                    help="只同步 UE 四旋翼位姿，不生成任何传感器/融合输入")
    ap.add_argument("--vehicle-prefix", default="UAV", help="载具名前缀（默认 UAV，即 UAV1/UAV2…）")
    ap.add_argument("--out", default="output", help="输出根目录")
    ap.add_argument("--bus", default="jsonl", choices=["null", "jsonl", "loopback", "mqtt"],
                    help="总线类型（默认 jsonl：把所有发布的消息也记一份）")
    ap.add_argument("--mqtt-host", default="127.0.0.1")
    ap.add_argument("--mqtt-port", type=int, default=1883)
    args = ap.parse_args()

    # ---- --list ----
    if args.list:
        airsim = _import_airsim()
        c = airsim.MultirotorClient()
        c.confirmConnection()
        vs = list(c.listVehicles())
        print(f"UE 里现在有 {len(vs)} 个载具：")
        for v in vs:
            try:
                p = c.getMultirotorState(vehicle_name=v).kinematics_estimated.position
                print(f"  {v}   NED=({p.x_val:.1f}, {p.y_val:.1f}, {p.z_val:.1f})")
            except Exception:
                print(f"  {v}   （读不到状态）")
        print("\n提示：settings.json 里的载具名应该和 --vehicle-prefix 对得上（默认 UAV1/UAV2…）")
        return

    if not args.scene:
        ap.error("请用 --scene 指定场景 YAML")

    scene = Scene.load(args.scene)
    if args.bus == "jsonl":
        bus_kwargs = {"path": os.path.join(args.out, scene.projectname, scene.batch,
                                          "all_dev_messages.jsonl")}
    elif args.bus == "mqtt":
        bus_kwargs = {"host": args.mqtt_host, "port": args.mqtt_port}
    else:
        bus_kwargs = {}

    if args.dry_run:
        print("=" * 66)
        print("  离线干跑模式（不连 UE，用替身模拟位置回读）")
        print("=" * 66)
        client, airsim_mod = _NullClient(), None
        names = [f"{args.vehicle_prefix}{i}" for i in range(1, len(scene.targets) + 1)]
        for n in names:
            client.poses[n] = _V3(0, 0, 0)
    else:
        airsim = _import_airsim()
        client = airsim.MultirotorClient()
        print("正在连接 AirSim（请确认 UE 已经 Play）...")
        client.confirmConnection()
        vs = list(client.listVehicles())
        print(f"连接成功。UE 里有 {len(vs)} 个载具：{', '.join(vs) if vs else '（无）'}")
        need = [f"{args.vehicle_prefix}{i}" for i in range(1, len(scene.targets) + 1)]
        missing = [n for n in need if n not in vs]
        if missing:
            print(f"[警告] UE 里没有这些载具：{', '.join(missing)}\n"
                  f"        说明 settings.json 还没按场景配好。请先执行：\n"
                  f"        python examples\\demo_scene_to_airsim.py {args.scene}\n"
                  f"        然后重启 UE 的 Play。")
            return
        airsim_mod = airsim

    print(f"场景：{scene.projectname}   目标 {len(scene.targets)} 个   "
          f"时长 {scene.duration_s}s   步长 {scene.step_ms}ms")
    print(f"目标映射：")
    for i, t in enumerate(scene.targets, start=1):
        print(f"    {args.vehicle_prefix}{i}  <=  目标{t.id} {t.model}({t.class_cn}) "
              f"{len(t.waypoints)} 个航点")
    print("=" * 66)

    eng = AirSimDrivenEngine(scene, client, airsim_mod=airsim_mod, loop=args.loop,
                             pose_hz=args.pose_hz, vehicle_prefix=args.vehicle_prefix,
                             realtime=args.realtime,
                             use_ue_optical=not args.dry_run and not args.visual_only,
                             out_root=args.out, bus_kind=args.bus,
                             bus_kwargs=bus_kwargs, verbose=True)

    try:
        if args.visual_only:
            print("可视化联动模式：UE 只接收四旋翼位姿，融合数据仍由真值模拟生成。\n")
            while True:
                eng.prepare()
                for _, tsim, _, _ in eng.clock:
                    eng._push_poses(tsim)
                print(f"已完成 {scene.duration_s:.0f}s UE 航迹播放。")
                if not args.loop:
                    break
                eng.clock = type(eng.clock)(scene.start_time, scene.step_ms, scene.steps)
                eng._last_t = -1e9
            return
        if args.loop:
            print("循环模式：Ctrl+C 结束\n")
            while True:
                eng.run()
                print("（一轮跑完，重新开始）\n")
                eng.recorder = type(eng.recorder)(args.out, scene.projectname, scene.batch)
                eng.clock = type(eng.clock)(scene.start_time, scene.step_ms, scene.steps)
                eng.messages = []
        else:
            rep = eng.run()
            print()
            print("=" * 66)
            print(f"  接口自检：通过 {rep['passed']} / 共 {rep['total']}，失败 {rep['failed']}")
            print(f"  真值文件：{eng.recorder.root}\\truth\\truth_track.csv")
            print(f"  消息目录：{eng.recorder.root}\\messages\\")
            print("=" * 66)
    except KeyboardInterrupt:
        print("\n已手动结束。真值已落盘，可直接查看。")
    finally:
        try:
            eng.recorder.close()
        except Exception:
            pass


if __name__ == "__main__":
    main()
