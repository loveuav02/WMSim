# -*- coding: utf-8 -*-
"""卫星图北京场景（v2）：固定视场光电跟踪 + 目标穿越航迹 + 自动采集。
相机固定对准地面一点（模拟地面光电站在盯一个区域），
UAV 从远处沿直线+小幅机动飞进视场，逐帧拍照输出 frames/ + trajectory.csv。
用法: python ue_satellite_capture.py --seconds 40 --hz 2
"""
import argparse
import csv
import math
import os
import time

import cv2
import numpy as np
import cosysairsim as airsim

parser = argparse.ArgumentParser()
parser.add_argument("--seconds", type=float, default=40.0)
parser.add_argument("--hz", type=float, default=2.0)
parser.add_argument("--cam-alt", type=float, default=150.0, help="观测站高度 m")
parser.add_argument("--tgt-alt", type=float, default=60.0, help="目标高度 m")
parser.add_argument("--aim-dist", type=float, default=200.0, help="相机对准的地面点距离 m")
parser.add_argument("--fov", type=float, default=20.0)
args = parser.parse_args()

GCS = "GCS"
OUT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                   "output", "ue_satellite", time.strftime("%Y%m%d_%H%M%S"))
os.makedirs(os.path.join(OUT, "frames"), exist_ok=True)


def log(s):
    print(time.strftime("[%H:%M:%S]"), s, flush=True)


client = airsim.MultirotorClient()
client.confirmConnection()
log("[1] 已连接, 载具: %s" % client.listVehicles())

client.simSetCameraFov("0", args.fov, GCS)

cam_pos = (0.0, 0.0, -args.cam_alt)
aim = (args.aim_dist, 0.0, -args.tgt_alt)   # 对准目标飞行高度层上的点
pitch0 = math.atan2(args.cam_alt - args.tgt_alt, args.aim_dist)
yaw0 = 0.0
log("[2] 相机固定: pitch=%.1f° yaw=%.1f°, 对准北向 %.0f m 地面点"
    % (math.degrees(pitch0), math.degrees(yaw0), args.aim_dist))

# 目标轨迹: 沿相机轴线由近及远 + 横向正弦机动（穿过视场）
v = 8.0                                     # 前向速度 m/s


def tgt_pos(t):
    return (60.0 + v * t,
            12.0 * math.sin(0.35 * t),
            -args.tgt_alt)


# 预热: 相机先对准固定方向并等瓦片加载
client.simSetVehiclePose(airsim.Pose(
    airsim.Vector3r(*cam_pos), airsim.euler_to_quaternion(0, 0, 0)), True, GCS)
client.simSetCameraPose("0", airsim.Pose(
    airsim.Vector3r(0, 0, 0),
    airsim.euler_to_quaternion(0, -pitch0, yaw0)), GCS)
log("[3] 等待瓦片流式加载 12s ...")
time.sleep(12)

LAT0, LON0, ALT0 = 39.909, 116.397, 50.0
MY = 111132.0
MX = 111320.0 * math.cos(math.radians(LAT0))

dt = 1.0 / args.hz
n_frames = int(args.seconds * args.hz)
log("[4] 开始采集 %d 帧" % n_frames)

csv_path = os.path.join(OUT, "trajectory.csv")
f = open(csv_path, "w", newline="", encoding="utf-8-sig")
wr = csv.writer(f)
wr.writerow(["timestamp_ms", "frame", "uav_lat", "uav_lon", "uav_alt_m",
             "uav_north_m", "uav_east_m", "uav_up_m", "cam_lat", "cam_lon",
             "distance_m", "in_fov", "image_file"])

start_t = time.time()
for i in range(n_frames):
    t = i * dt
    p = tgt_pos(t)
    client.simSetVehiclePose(airsim.Pose(
        airsim.Vector3r(*cam_pos), airsim.euler_to_quaternion(0, 0, 0)), True, GCS)
    client.simSetVehiclePose(airsim.Pose(
        airsim.Vector3r(p[0], p[1], p[2]),
        airsim.euler_to_quaternion(0, 0, 0)), True, "UAV1")
    # 瞬移会重置相机朝向, 每帧重设
    client.simSetCameraPose("0", airsim.Pose(
        airsim.Vector3r(0, 0, 0),
        airsim.euler_to_quaternion(0, -pitch0, yaw0)), GCS)
    time.sleep(0.2)

    # 判断是否在视场内（相机轴线与目标夹角 < FOV/2）
    # NED: x=北 y=东 z=下。俯仰 p 下视为正: 轴线 = (cos p·cos yaw, cos p·sin yaw, sin p)
    ax, ay, az = (math.cos(pitch0) * math.cos(yaw0),
                  math.cos(pitch0) * math.sin(yaw0),
                  math.sin(pitch0))
    dx, dy, dz = p[0] - cam_pos[0], p[1] - cam_pos[1], p[2] - cam_pos[2]
    norm = math.sqrt(dx * dx + dy * dy + dz * dz)
    cosang = (ax * dx + ay * dy + az * dz) / norm
    in_fov = cosang > math.cos(math.radians(args.fov) / 2 + 0.05)

    fname = "frame_%04d.png" % i
    try:
        raw = client.simGetImage("0", 0, GCS)
        img = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_COLOR)
        cv2.imwrite(os.path.join(OUT, "frames", fname), img)
    except Exception as e:
        log("    取图失败: %s" % e)
        img = None

    wr.writerow([int(time.time() * 1000), i,
                 "%.7f" % (LAT0 - p[0] / MY),
                 "%.7f" % (LON0 + p[1] / MX),
                 "%.1f" % (ALT0 - p[2]),
                 "%.1f" % p[0], "%.1f" % p[1], "%.1f" % -p[2],
                 "%.7f" % LAT0, "%.7f" % LON0,
                 "%.1f" % norm, int(in_fov), fname])
    if i % 10 == 0:
        log("    帧 %d/%d  距离 %.0f m  视场内=%s" % (i, n_frames, norm, in_fov))

f.close()
log("[5] 完成: %s (%d 帧, %.0fs)" % (OUT, n_frames, time.time() - start_t))
