# -*- coding: utf-8 -*-
"""
trajectory.py —— 航迹生成
================================================================
老师在会上说：航迹用"点击设航点"的方式给出，折线要自动平滑成
"符合动力学的曲线"，不能是生硬的折线。

实现分三步：
1) 把经纬高航点转到局部 NED 米制坐标；
2) 用 Catmull-Rom（向心参数化）样条插值，得到位置曲线（二阶连续，不会顿挫）；
3) 按 step 采样，并用"限速 + 限加速度"迭代修正：速度超过 max_speed 就裁剪，
   加速度超过 max_accel 就平滑，使轨迹物理可行。

输出 Trajectory 对象，可随时查询任意时刻的：
    ned 位置、经纬高、ENU/NED 速度、ENU 加速度、朝向(az,el)
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import List, Optional, Tuple

import numpy as np

from .geo import LocalFrame, enu_to_az_el, ned_to_enu


def _catmull_rom(points: np.ndarray, samples_per_seg: int = 24,
                 alpha: float = 0.5) -> np.ndarray:
    """向心 Catmull-Rom 样条插值。

    points: (N,3) 控制点
    返回: (M,3) 加密后的曲线点
    alpha: 0=均匀, 0.5=向心(推荐，避免自交), 1=弦长
    """
    pts = np.asarray(points, dtype=float)
    n = len(pts)
    if n < 2:
        return pts.copy()
    # 端点各复制一次，形成闭合控制序列
    ext = np.vstack([pts[0], pts, pts[-1]])

    out = []
    for i in range(n - 1):
        p0, p1, p2, p3 = ext[i], ext[i + 1], ext[i + 2], ext[i + 3]

        def tj(ti, pa, pb):
            d = np.linalg.norm(pb - pa)
            return ti + (d ** alpha if d > 1e-9 else 1e-9)

        t0 = 0.0
        t1 = tj(t0, p0, p1)
        t2 = tj(t1, p1, p2)
        t3 = tj(t2, p2, p3)

        for k in range(samples_per_seg):
            t = t1 + (t2 - t1) * k / samples_per_seg
            a1 = ((t1 - t) / (t1 - t0)) * p0 + ((t - t0) / (t1 - t0)) * p1
            a2 = ((t2 - t) / (t2 - t1)) * p1 + ((t - t1) / (t2 - t1)) * p2
            a3 = ((t3 - t) / (t3 - t2)) * p2 + ((t - t2) / (t3 - t2)) * p3
            b1 = ((t2 - t) / (t2 - t0)) * a1 + ((t - t0) / (t2 - t0)) * a2
            b2 = ((t3 - t) / (t3 - t1)) * a2 + ((t - t1) / (t3 - t1)) * a3
            out.append(((t2 - t) / (t2 - t1)) * b1 + ((t - t1) / (t2 - t1)) * b2)
    out.append(pts[-1])
    return np.asarray(out, dtype=float)


def _resample_by_arc_length(curve: np.ndarray, n_out: int) -> np.ndarray:
    """按弧长等间隔重采样到 n_out 个点。"""
    seg = np.linalg.norm(np.diff(curve, axis=0), axis=1)
    s = np.concatenate([[0.0], np.cumsum(seg)])
    total = s[-1]
    if total < 1e-9:
        return np.repeat(curve[:1], n_out, axis=0)
    targets = np.linspace(0.0, total, n_out)
    out = np.empty((n_out, 3))
    for j, dim in enumerate(range(3)):
        out[:, j] = np.interp(targets, s, curve[:, dim])
    return out


def _limit_dynamics(pts: np.ndarray, dt: float, max_speed: float,
                    max_accel: float, iters: int = 60) -> np.ndarray:
    """限制速度与加速度（简单迭代投影），让航迹物理可行。"""
    p = pts.copy()
    n = len(p)
    if n < 3:
        return p
    vmax = max_speed
    amax = max_accel
    for _ in range(iters):
        # 速度约束
        v = np.diff(p, axis=0) / dt
        sp = np.linalg.norm(v, axis=1)
        over = sp > vmax
        if over.any():
            v[over] *= (vmax / sp[over])[:, None]
            q = np.vstack([p[0], p[0] + np.cumsum(v, axis=0) * dt])
            p = q
        # 加速度约束
        a = np.diff(p, n=2, axis=0) / (dt * dt)
        ap = np.linalg.norm(a, axis=1)
        scale = np.ones(len(a))
        m = ap > amax
        if m.any():
            scale[m] = np.sqrt(amax / ap[m])
            for i in np.where(m)[0]:
                mid = 0.5 * (p[i] + p[i + 2])
                p[i + 1] = mid + (p[i + 1] - mid) * float(scale[i])
        if not over.any() and not m.any():
            break
    return p


@dataclass
class Trajectory:
    """一条航迹：在给定时间轴上采样好的序列。"""
    t: np.ndarray          # (N,) 秒
    ned: np.ndarray        # (N,3) NED 位置
    enu_vel: np.ndarray    # (N,3) ENU 速度
    enu_acc: np.ndarray    # (N,3) ENU 加速度
    frame: LocalFrame

    def state_at(self, t: float) -> dict:
        """查询某时刻的状态（线性插值）。"""
        ti = float(np.clip(t, self.t[0], self.t[-1]))
        i = int(np.searchsorted(self.t, ti))
        if i <= 0:
            i = 0
        elif i >= len(self.t):
            i = len(self.t) - 1
        j = min(i + 1, len(self.t) - 1)
        if j == i:
            w = 0.0
        else:
            w = (ti - self.t[i]) / (self.t[j] - self.t[i] + 1e-12)

        def lerp(a, b):
            return (1 - w) * a + w * b

        ned = lerp(self.ned[i], self.ned[j])
        vel = lerp(self.enu_vel[i], self.enu_vel[j])
        acc = lerp(self.enu_acc[i], self.enu_acc[j])
        lon, lat, alt = self.frame.ned_to_geodetic(*ned)
        az, el, _ = enu_to_az_el(vel if np.linalg.norm(vel) > 1e-6 else np.array([1e-6, 0, 0]))
        return {
            "t": ti,
            "ned": ned,
            "enu_vel": vel,
            "enu_acc": acc,
            "lon": lon, "lat": lat, "alt": alt,
            "speed": float(np.linalg.norm(vel)),
            "heading_az": az, "heading_el": el,
        }

    @property
    def start_time(self) -> float:
        return float(self.t[0])

    @property
    def duration(self) -> float:
        return float(self.t[-1] - self.t[0])


def build_trajectory(waypoints_lonlat: List[List[float]], frame: LocalFrame,
                     duration_s: float, step_ms: int,
                     max_speed: float = 30.0, max_accel: float = 5.0,
                     speed_mps: Optional[float] = None) -> Trajectory:
    """由航点构造平滑航迹。

    waypoints_lonlat: [[lon,lat,alt], ...] 至少 2 个点
    duration_s      : 期望飞行总时长
    step_ms         : 采样步长
    speed_mps       : 若给定，则按该巡航速度反推采样点，忽略 duration 的速度约束
    """
    dt = step_ms / 1000.0
    n_out = int(round(duration_s / dt)) + 1

    if len(waypoints_lonlat) < 2:
        raise ValueError("航迹至少需要 2 个航点")

    ctrl = np.array([frame.geodetic_to_ned(*wp) for wp in waypoints_lonlat], dtype=float)

    # 弧长 & 目标速度决定需要的时长
    curve = _catmull_rom(ctrl, samples_per_seg=32)
    total_len = float(np.sum(np.linalg.norm(np.diff(curve, axis=0), axis=1)))

    vmax = speed_mps if speed_mps else max_speed
    # 若给定速度，重新计算合理的采样时长
    if speed_mps and total_len > 1e-6:
        duration_s = max(total_len / speed_mps, dt * 3)
        n_out = int(round(duration_s / dt)) + 1

    dense = _resample_by_arc_length(curve, n_out)
    dense = _limit_dynamics(dense, dt, vmax, max_accel)

    t = np.arange(n_out, dtype=float) * dt
    vel = np.zeros_like(dense)
    if n_out > 1:
        vel[1:-1] = (dense[2:] - dense[:-2]) / (2 * dt)
        vel[0] = (dense[1] - dense[0]) / dt
        vel[-1] = (dense[-1] - dense[-2]) / dt
    acc = np.zeros_like(dense)
    if n_out > 2:
        acc[1:-1] = (dense[2:] - dense[:-2]) / (2 * dt) - 0.0
        acc = np.gradient(vel, dt, axis=0)

    # NED 位置 -> ENU 速度
    enu_vel = np.array([ned_to_enu(v) for v in vel])
    enu_acc = np.array([ned_to_enu(a) for a in acc])

    return Trajectory(t=t, ned=dense, enu_vel=enu_vel, enu_acc=enu_acc, frame=frame)
