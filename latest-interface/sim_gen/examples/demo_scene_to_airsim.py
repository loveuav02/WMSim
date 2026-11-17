# -*- coding: utf-8 -*-
"""
demo_scene_to_airsim.py —— 场景配置 -> AirSim settings.json（不出网、不改UE）
================================================================
用途：把 configs 里的场景"一键落到 UE"，并打印 simStart 消息，
      用于和泽汉（融合/可视化）核对"你配了几个传感器、几个目标、航迹长什么样"。

用法：
    python examples/demo_scene_to_airsim.py configs/scene_beijing_10km_multimodal.yaml
    python examples/demo_scene_to_airsim.py configs/xxx.yaml --out "C:/Users/你/Documents/AirSim/settings.json"
"""

from __future__ import annotations

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from simgen.messages import build_sim_start                       # noqa: E402
from simgen.scene import Scene                                    # noqa: E402
from airsim_bridge.build_settings import (DEFAULT_OUT,            # noqa: E402
                                          build_bridge_meta,
                                          build_settings,
                                          write_settings)

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def main():
    ap = argparse.ArgumentParser(description="场景 -> AirSim 配置 + simStart 预览")
    ap.add_argument("config", help="场景 YAML")
    ap.add_argument("--out", default=None, help="settings.json 输出（默认写到 ~/Documents/AirSim/）")
    ap.add_argument("--dry-run", action="store_true", help="只打印，不写文件")
    args = ap.parse_args()

    cfg = args.config if os.path.isabs(args.config) else os.path.join(HERE, args.config)
    scene = Scene.load(cfg)

    settings = build_settings(scene)
    meta = build_bridge_meta(scene)
    simstart = build_sim_start(scene)

    print("=" * 70)
    print("① 场景概要")
    print("=" * 70)
    print(f"  场景名   : {scene.projectname}   (批次 {scene.batch})")
    print(f"  地理中心 : {scene.center}  (将写入 AirSim OriginGeopoint)")
    print(f"  范围     : {scene.area_km} km  地图源: {scene.map_provider}")
    print(f"  时间轴   : {scene.start_time} 起, 总长 {scene.duration_s}s, 步长 {scene.step_ms}ms"
          f" -> {scene.steps} 帧")
    print(f"  目标     : {len(scene.targets)} 个")
    for t in scene.targets:
        print(f"      - id={t.id} {t.class_cn}/{t.model} RCS={t.rcs_m2}m² "
              f"速度={t.speed_mps}m/s 航点={len(t.waypoints)} 威胁={t.threat.grade}")
    print(f"  传感器   : {len(scene.sensors)} 个")
    for s in scene.sensors:
        print(f"      - [{s.code}] id={s.id} {s.name} 位置={s.position} "
              f"作用距离={s.range_km}km 更新率={s.update_hz}Hz"
              + (f" 视场={s.hfov_deg}°" if s.kind == "optical" else ""))

    print()
    print("=" * 70)
    print("② AirSim settings.json（写入 UE 的内容）")
    print("=" * 70)
    print(json.dumps(settings, ensure_ascii=False, indent=2)[:1500])

    print()
    print("=" * 70)
    print("③ simStart 消息（发给算法管理调度平台/泽汉的内容）")
    print("=" * 70)
    print(json.dumps(simstart, ensure_ascii=False, indent=2)[:2000])

    if not args.dry_run:
        out = args.out or DEFAULT_OUT
        p = write_settings(scene, out)
        print()
        print(f"[OK] 已写入: {p}")
        print(f"[OK] 桥接元数据: {os.path.join(os.path.dirname(p), 'bridge_meta.json')}")
        print("[提示] 退出 UE 再重启项目，新配置才生效。")


if __name__ == "__main__":
    main()
