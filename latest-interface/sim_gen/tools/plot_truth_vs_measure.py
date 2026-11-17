# -*- coding: utf-8 -*-
"""
plot_truth_vs_measure.py —— 把「真值」和「传感器测量值」画在同一张图上
================================================================
一句话：真值是那根平滑的线，测量值是线上抖来抖去的散点，两者之差就是误差。

画四张子图：
  ① 平面轨迹（俯视）   真值航线 vs 测量散点，能看出偏了多少米
  ② 高度-时间曲线      能一眼看出「高度误差明显更大」（老师的要求）
  ③ 水平误差-时间      偏离多少米
  ④ 高度误差-时间      偏离多少米

用法：
    python tools/plot_truth_vs_measure.py                          # 画最近一次仿真
    python tools/plot_truth_vs_measure.py output/scene_北京城区/0
    python tools/plot_truth_vs_measure.py output/.../0 --sensor AA02
    python tools/plot_truth_vs_measure.py output/.../0 --config configs/scene_北京城区.yaml

输出：
    <输出目录>/plots/truth_vs_measure_<传感器>.png
"""
from __future__ import annotations

import argparse
import csv
import glob
import json
import math
import os
import sys
from collections import defaultdict

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt                      # noqa: E402
from matplotlib import font_manager                  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

# 每个目标一种颜色
PALETTE = ["#185FA5", "#D85A30", "#0F6E56", "#7F77DD", "#BA7517", "#993556"]


def setup_font() -> str:
    """挑一个能显示中文的字体，否则图上的中文会变成方块。"""
    cands = ["Microsoft YaHei", "SimHei", "Noto Sans CJK SC",
             "Source Han Sans SC", "SimSun", "KaiTi"]
    avail = {f.name for f in font_manager.fontManager.ttflist}
    picked = [c for c in cands if c in avail]
    if picked:
        plt.rcParams["font.sans-serif"] = picked + ["DejaVu Sans"]
        plt.rcParams["font.family"] = "sans-serif"
    plt.rcParams["axes.unicode_minus"] = False
    return picked[0] if picked else "(没找到中文字体，图为方块)"


def load_truth(path: str):
    """读真值 CSV，返回 {目标编号: [(t_s, lon, lat, alt), ...]}"""
    out = defaultdict(list)
    with open(path, encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            tid = int(float(row["目标编号"]))
            out[tid].append((float(row["仿真时刻s"]),
                             float(row["经度"]), float(row["纬度"]), float(row["高度"])))
    for k in out:
        out[k].sort(key=lambda r: r[0])
    return dict(out)


def load_measure(msg_dir: str, sensor: str):
    """读某类传感器的接口消息，返回 {目标编号: [(t_s, lon, lat, alt), ...]} 与基准时间"""
    files = sorted(glob.glob(os.path.join(msg_dir, f"{sensor}_*.jsonl")))
    if not files:
        raise SystemExit(f"没找到 {sensor} 的消息文件：{msg_dir}")

    recs = defaultdict(list)
    all_t = []
    for fp in files:
        with open(fp, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                m = json.loads(line)
                t = m.get("time")
                if t is None:
                    continue
                all_t.append(float(t))
                for ti in m.get("target_info", []) or []:
                    loc = ti.get("location") or []
                    if len(loc) < 3:
                        continue
                    try:
                        tid = int(str(ti.get("id")).lstrip("0") or "0")
                    except Exception:
                        continue
                    recs[tid].append((float(t), float(loc[0]), float(loc[1]), float(loc[2])))
    if not all_t:
        raise SystemExit(f"{sensor} 消息里没有 time 字段")
    t0 = min(all_t)
    # 统一换成「相对仿真开始的秒数」
    recs = {k: sorted([(t - t0, a, b, c) for (t, a, b, c) in v], key=lambda r: r[0])
            for k, v in recs.items()}
    return recs, t0, len(files)


def enu(lon, lat, lon0, lat0):
    """经纬度 -> 以 (lon0,lat0) 为原点的米制平面坐标（小范围近似，够看误差）"""
    x = (lon - lon0) * 111320.0 * math.cos(math.radians(lat0))
    y = (lat - lat0) * 110540.0
    return x, y


def match(truth, meas, tol=0.6):
    """按时间把真值和测量配对，返回 [(t, 真值, 测量), ...]"""
    pairs = []
    j = 0
    for (tm, lon, lat, alt) in meas:
        best = None
        while j < len(truth) and truth[j][0] < tm - tol:
            j += 1
        for k in range(max(0, j - 2), min(len(truth), j + 3)):
            if abs(truth[k][0] - tm) <= tol:
                if best is None or abs(truth[k][0] - tm) < abs(truth[best][0] - tm):
                    best = k
        if best is not None:
            pairs.append((truth[best][0], truth[best], (tm, lon, lat, alt)))
    return pairs


def load_sensor_sites(config_path: str):
    """从场景配置里拿雷达站位置（画在平面图上，方便理解误差往哪偏）"""
    try:
        from simgen.scene import Scene
        sc = Scene.load(config_path)
        sites = []
        for s in sc.sensors:
            if s.kind in ("active_radar", "passive_radar", "acoustic"):
                sites.append((s.id, s.name, s.position[0], s.position[1], s.kind))
        return sites, (sc.center[0], sc.center[1])
    except Exception as e:
        print(f"[提示] 读配置失败，不画传感器位置：{e}")
        return [], None


def main():
    ap = argparse.ArgumentParser(description="真值 vs 测量值 可视化")
    ap.add_argument("run_dir", nargs="?", default="", help="某次仿真的输出目录（形如 output/xxx/0）")
    ap.add_argument("--sensor", default="AA01", help="传感器类型：AA01/AA02/AA03/AA04")
    ap.add_argument("--config", default="", help="场景 YAML（可选，用于画雷达站位置）")
    ap.add_argument("--dpi", type=int, default=140)
    args = ap.parse_args()

    # 没指定目录就找最近改过的那个
    if args.run_dir:
        run_dir = args.run_dir if os.path.isabs(args.run_dir) else os.path.join(ROOT, args.run_dir)
    else:
        cands = [d for d in glob.glob(os.path.join(ROOT, "output", "*", "*"))
                 if os.path.isdir(os.path.join(d, "truth"))]
        if not cands:
            raise SystemExit("output 下没有任何仿真结果，先跑一次仿真")
        run_dir = max(cands, key=os.path.getmtime)
    run_dir = os.path.abspath(run_dir)

    truth_path = os.path.join(run_dir, "truth", "truth_track.csv")
    msg_dir = os.path.join(run_dir, "messages")
    for p in (truth_path, msg_dir):
        if not os.path.exists(p):
            raise SystemExit(f"路径不存在：{p}")

    font = setup_font()
    print(f"中文字体：{font}")
    print(f"数据目录：{run_dir}")

    truth = load_truth(truth_path)
    meas, t0, nfiles = load_measure(msg_dir, args.sensor)
    print(f"真值：{sum(len(v) for v in truth.values())} 条 / {len(truth)} 个目标")
    print(f"测量：{sum(len(v) for v in meas.values())} 条 / {len(meas)} 个目标 "
          f"（来自 {nfiles} 个 {args.sensor} 文件）")

    # 统一换算到同一个平面坐标系
    ref_lon = sum(r[1] for v in truth.values() for r in v) / sum(len(v) for v in truth.values())
    ref_lat = sum(r[2] for v in truth.values() for r in v) / sum(len(v) for v in truth.values())

    sites, center = ([], None)
    cfg = args.config
    if not cfg:
        guess = os.path.join(ROOT, "configs", os.path.basename(os.path.dirname(run_dir)) + ".yaml")
        if os.path.exists(guess):
            cfg = guess
    if cfg:
        sites, center = load_sensor_sites(cfg if os.path.isabs(cfg) else os.path.join(ROOT, cfg))
        if sites:
            print(f"传感器站点：{len(sites)} 个（已画在平面图上）")

    fig, axes = plt.subplots(2, 2, figsize=(14.5, 10.5))
    ax_traj, ax_alt, ax_eh, ax_ev = axes[0, 0], axes[0, 1], axes[1, 0], axes[1, 1]

    stat_rows = []

    for idx, tid in enumerate(sorted(truth)):
        c = PALETTE[idx % len(PALETTE)]
        tr = truth[tid]
        tx, ty = zip(*[enu(r[1], r[2], ref_lon, ref_lat) for r in tr])
        tz = [r[3] for r in tr]
        tt = [r[0] for r in tr]

        # ---- ① 平面轨迹 ----
        ax_traj.plot(tx, ty, "-", color=c, lw=1.8, label=f"真值 目标{tid}", zorder=2)
        ax_traj.plot(tx[0], ty[0], "o", color=c, ms=7, mfc="white", mew=1.8, zorder=3)

        # ---- ② 高度 ----
        ax_alt.plot(tt, tz, "-", color=c, lw=1.8, label=f"真值 目标{tid}", zorder=2)

        if tid not in meas:
            stat_rows.append((tid, 0, float("nan"), float("nan")))
            continue

        ms = meas[tid]
        mx, my = zip(*[enu(r[1], r[2], ref_lon, ref_lat) for r in ms])
        mz = [r[3] for r in ms]
        mt = [r[0] for r in ms]

        ax_traj.scatter(mx, my, s=16, color=c, alpha=0.65, edgecolors="none",
                        label=f"测量 目标{tid}", zorder=1)
        ax_alt.scatter(mt, mz, s=16, color=c, alpha=0.65, edgecolors="none",
                       label=f"测量 目标{tid}", zorder=1)

        # ---- ③④ 误差 ----
        pairs = match(tr, ms)
        if pairs:
            et = [p[0] for p in pairs]
            e_h, e_v = [], []
            for _, tval, mval in pairs:
                dx, dy = enu(mval[1], mval[2], ref_lon, ref_lat)
                txx, tyy = enu(tval[1], tval[2], ref_lon, ref_lat)
                e_h.append(math.hypot(dx - txx, dy - tyy))
                e_v.append(mval[3] - tval[3])
            ax_eh.plot(et, e_h, "-", color=c, lw=1.5, label=f"目标{tid}")
            ax_ev.plot(et, e_v, "-", color=c, lw=1.5, label=f"目标{tid}")
            rmse_h = math.sqrt(sum(v * v for v in e_h) / len(e_h))
            rmse_v = math.sqrt(sum(v * v for v in e_v) / len(e_v))
            stat_rows.append((tid, len(pairs), rmse_h, rmse_v))
        else:
            stat_rows.append((tid, 0, float("nan"), float("nan")))

    # ---- 站点（标签错开，避免叠字）----
    label_offsets = [(8, 6), (8, -14), (-70, 8), (-70, -14), (8, 14), (-70, -4)]
    for i, (sid, name, lon, lat, kind) in enumerate(sites):
        sx, sy = enu(lon, lat, ref_lon, ref_lat)
        ax_traj.plot(sx, sy, "^", color="#5F5E5A", ms=10, mfc="white", mew=1.6, zorder=4)
        dx, dy = label_offsets[i % len(label_offsets)]
        ax_traj.annotate(name, (sx, sy), textcoords="offset points", xytext=(dx, dy),
                         fontsize=10, color="#5F5E5A")

    # ---- 装饰 ----
    ax_traj.set_xlabel("东向距离 / 米")
    ax_traj.set_ylabel("北向距离 / 米")
    ax_traj.set_title("① 平面轨迹（俯视）：真值航线 vs 测量散点", fontsize=13)
    ax_traj.set_aspect("equal", adjustable="datalim")
    ax_traj.grid(True, ls=":", alpha=0.5)

    ax_alt.set_xlabel("仿真时刻 / 秒")
    ax_alt.set_ylabel("高度 / 米")
    ax_alt.set_title("② 高度-时间：散点跳动明显比平面大", fontsize=13)
    ax_alt.grid(True, ls=":", alpha=0.5)

    ax_eh.set_xlabel("仿真时刻 / 秒")
    ax_eh.set_ylabel("水平误差 / 米")
    ax_eh.set_title("③ 水平误差：测量值 - 真值", fontsize=13)
    ax_eh.grid(True, ls=":", alpha=0.5)
    ax_eh.axhline(0, color="#B4B2A9", lw=0.8)

    ax_ev.set_xlabel("仿真时刻 / 秒")
    ax_ev.set_ylabel("高度误差 / 米")
    ax_ev.set_title("④ 高度误差：测量值 - 真值（看量级对比③）", fontsize=13)
    ax_ev.grid(True, ls=":", alpha=0.5)
    ax_ev.axhline(0, color="#B4B2A9", lw=0.8)

    for ax in (ax_traj, ax_alt):
        ax.legend(loc="best", fontsize=9, framealpha=0.9)
    for ax in (ax_eh, ax_ev):
        ax.legend(loc="best", fontsize=9, framealpha=0.9)

    # ---- 误差面板上标 RMSE 数值（col: 2=水平, 3=高度）----
    def _rmse_text(col):
        parts = [f"目标{tid} = {row[col]:.1f} m" for row in stat_rows if row[col] == row[col]]
        return "RMSE　" + "　".join(parts) if parts else ""

    txt_h = _rmse_text(2)
    txt_v = _rmse_text(3)
    if txt_h:
        ax_eh.text(0.98, 0.95, txt_h, transform=ax_eh.transAxes, ha="right", va="top",
                   fontsize=10, bbox=dict(boxstyle="round,pad=0.35", fc="#FAEEDA", ec="#BA7517", lw=0.6))
    if txt_v:
        ax_ev.text(0.98, 0.95, txt_v, transform=ax_ev.transAxes, ha="right", va="top",
                   fontsize=10, bbox=dict(boxstyle="round,pad=0.35", fc="#E6F1FB", ec="#185FA5", lw=0.6))

    sensor_cn = {"AA01": "主动雷达", "AA02": "被动雷达", "AA03": "光学",
                 "AA04": "声学"}.get(args.sensor, args.sensor)
    fig.suptitle(f"真值 vs 测量值 —— {sensor_cn}（{args.sensor}）　"
                 f"{os.path.basename(os.path.dirname(run_dir))}",
                 fontsize=15, y=0.985)
    fig.tight_layout(rect=(0, 0, 1, 0.965))

    out_dir = os.path.join(run_dir, "plots")
    os.makedirs(out_dir, exist_ok=True)
    out_png = os.path.join(out_dir, f"truth_vs_measure_{args.sensor}.png")
    fig.savefig(out_png, dpi=args.dpi, facecolor="white")
    plt.close(fig)

    # ---- 控制台汇总 ----
    print("\n============ 误差统计 ============")
    print(f"{'目标':<6}{'配对数':<8}{'水平RMSE(m)':<14}{'高度RMSE(m)':<14}")
    for tid, n, rh, rv in stat_rows:
        print(f"{tid:<8}{n:<10}{rh:<16.1f}{rv:<14.1f}")
    print(f"\n图片已保存：{out_png}")


if __name__ == "__main__":
    main()
