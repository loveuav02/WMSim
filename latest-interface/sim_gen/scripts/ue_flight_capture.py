# -*- coding: utf-8 -*-
"""
UE 航迹回放 + 逐帧拍照
=====================
把数学航迹"贴"到 UE 里的无人机上，逐帧设置位姿并按更新率拍照。

两种用法：
  python scripts/ue_flight_capture.py                # 默认环形巡逻，60 秒，1 Hz
  python scripts/ue_flight_capture.py --circle --radius 250 --alt 150 --seconds 40

输出目录：output/ue_flight/<时间戳>/
  frames/frame_0000.png ...   逐帧图像（UE 真实渲染）
  flight_path.csv             每帧的位置/姿态（这就是 UE 侧真值）
  preview.png                 航迹俯视预览图
"""
import argparse
import csv
import datetime
import math
import os
import sys

import cv2
import numpy as np
import cosysairsim as airsim

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def log(msg):
    print(msg, flush=True)


def make_circle_path(radius, alt, seconds, hz, cx=0.0, cy=0.0):
    """环形巡逻航迹：逆时针绕 (cx, cy)，恒定高度。返回 [(t, x, y, z, yaw_deg)]"""
    n = int(round(seconds * hz))
    pts = []
    for i in range(n):
        t = i / float(hz)
        theta = 2.0 * math.pi * t / float(seconds)
        x = cx + radius * math.cos(theta)
        y = cy + radius * math.sin(theta)
        z = -abs(alt)                      # NED: 向下为正，所以高空是负 z
        # 切线方向（逆时针），NED 下 yaw 从 +X 顺时针为正
        yaw = math.degrees(math.atan2(-math.cos(theta), -math.sin(theta))) % 360.0
        pts.append((t, x, y, z, yaw))
    return pts


def make_line_path(length, alt, seconds, hz, cx=0.0, cy=0.0, heading_deg=45.0):
    """直线穿越航迹：从一端飞到另一端。"""
    n = int(round(seconds * hz))
    h = math.radians(heading_deg)
    dx, dy = math.cos(h), math.sin(h)
    pts = []
    for i in range(n):
        t = i / float(hz)
        s = (t / float(seconds) - 0.5) * length
        pts.append((t, cx + dx * s, cy + dy * s, -abs(alt), heading_deg))
    return pts


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--circle", action="store_true", help="环形巡逻（默认）")
    ap.add_argument("--line", action="store_true", help="直线穿越")
    ap.add_argument("--radius", type=float, default=200.0, help="环形半径 m")
    ap.add_argument("--length", type=float, default=600.0, help="直线航程 m")
    ap.add_argument("--alt", type=float, default=120.0, help="飞行高度 m")
    ap.add_argument("--seconds", type=float, default=60.0, help="仿真时长 s")
    ap.add_argument("--hz", type=float, default=1.0, help="拍照/记录频率 Hz")
    ap.add_argument("--cam-pitch", type=float, default=-25.0, help="相机俯角(负=朝下)")
    ap.add_argument("--fov", type=float, default=60.0, help="相机视场角")
    ap.add_argument("--width", type=int, default=1280)
    ap.add_argument("--height", type=int, default=720)
    ap.add_argument("--no-images", action="store_true", help="只回放不拍照")
    args = ap.parse_args()

    stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    outdir = os.path.join(ROOT, "output", "ue_flight", stamp)
    frames_dir = os.path.join(outdir, "frames")
    os.makedirs(frames_dir, exist_ok=True)

    log("=" * 58)
    log(" UE 航迹回放 + 逐帧拍照")
    log("=" * 58)

    client = airsim.MultirotorClient()
    client.confirmConnection()
    log("[1] 已连接 UE (AirSim RPC)")

    # 相机设置
    try:
        client.simSetCameraFov("0", args.fov)
        log("[2] 相机 FOV = %.0f 度" % args.fov)
    except Exception as e:
        log("[2] 设置 FOV 失败（忽略）: %s" % e)

    pitch_rad = math.radians(args.cam_pitch)
    try:
        client.simSetCameraPose(
            "0", airsim.Pose(airsim.Vector3r(0, 0, 0),
                             airsim.euler_to_quaternion(0, pitch_rad, 0)))
        log("[3] 相机俯角 = %.0f 度" % args.cam_pitch)
    except Exception as e:
        log("[3] 设置相机姿态失败: %s" % e)
        pitch_rad = 0.0

    # API 控制 + 解锁（不真的起飞，靠 setPose 直接贴位姿）
    try:
        client.enableApiControl(True)
        client.armDisarm(True)
    except Exception:
        pass

    if args.line:
        path = make_line_path(args.length, args.alt, args.seconds, args.hz)
        log("[4] 航迹：直线穿越，%.0f m / %.0f 秒" % (args.length, args.seconds))
    else:
        path = make_circle_path(args.radius, args.alt, args.seconds, args.hz)
        log("[4] 航迹：环形巡逻，半径 %.0f m / %.0f 秒" % (args.radius, args.seconds))
    log("    共 %d 帧 @ %.1f Hz" % (len(path), args.hz))

    csv_path = os.path.join(outdir, "flight_path.csv")
    f_csv = open(csv_path, "w", newline="", encoding="utf-8-sig")
    writer = csv.writer(f_csv)
    writer.writerow(["timestamp", "t_sim", "frame", "x_m", "y_m", "z_m", "alt_m", "yaw_deg", "image"])

    ok_imgs = 0
    t0 = datetime.datetime.now()
    prefix = "20261019090000"  # 与 sim_gen 的 17 位时间戳口径一致，占位

    for i, (t, x, y, z, yaw) in enumerate(path):
        yaw_rad = math.radians(yaw)
        pose = airsim.Pose(airsim.Vector3r(x, y, z),
                           airsim.euler_to_quaternion(0, 0, yaw_rad))
        try:
            client.simSetVehiclePose(pose, True)
        except Exception as e:
            log("  第 %d 帧置位失败: %s" % (i, e))
            continue

        img_name = ""
        if not args.no_images:
            try:
                raw = client.simGetImage("0", 0)
                if raw:
                    img = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_COLOR)
                    if img is not None:
                        img_name = "frame_%04d.png" % i
                        cv2.imwrite(os.path.join(frames_dir, img_name), img)
                        ok_imgs += 1
            except Exception as e:
                log("  第 %d 帧拍照失败: %s" % (i, e))

        ts = prefix + "%03d" % int(t * 1000)
        writer.writerow([ts, "%.3f" % t, i, "%.2f" % x, "%.2f" % y,
                         "%.2f" % z, "%.2f" % abs(z), "%.2f" % yaw, img_name])

        if i % max(1, len(path) // 10) == 0:
            log("    进度 %d/%d  位置=(%.0f, %.0f, %.0f)" % (i, len(path), x, y, abs(z)))

    f_csv.close()
    dt = (datetime.datetime.now() - t0).total_seconds()
    log("[5] 回放完成，耗时 %.1f 秒，成功拍照 %d 张" % (dt, ok_imgs))
    log("    输出目录：%s" % outdir)

    # 航迹预览图
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        xs = [p[1] for p in path]
        ys = [p[2] for p in path]
        fig, ax = plt.subplots(figsize=(6, 6), dpi=110)
        ax.plot(xs, ys, "-", color="#185FA5", lw=1.6, label="flight path")
        ax.plot(xs[0], ys[0], "o", color="#0F6E56", ms=8, label="start")
        ax.plot(xs[-1], ys[-1], "s", color="#A32D2D", ms=7, label="end")
        ax.set_aspect("equal")
        ax.grid(alpha=0.3, lw=0.5)
        ax.set_xlabel("East (m)")
        ax.set_ylabel("North (m)")
        ax.set_title("UE flight path (alt %.0f m)" % args.alt, fontsize=11)
        ax.legend(fontsize=9)
        fig.tight_layout()
        fig.savefig(os.path.join(outdir, "preview.png"))
        plt.close(fig)
        log("[6] 航迹预览图已生成")
    except Exception as e:
        log("[6] 预览图生成失败: %s" % e)

    log("=== 完成 ===")


if __name__ == "__main__":
    main()
