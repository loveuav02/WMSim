# -*- coding: utf-8 -*-
"""
demo_mock.py —— 不起 UE，纯 Python 跑通全链路（老师要求的"自闭环"）
================================================================
用途：
  1) 在没有 UE / 没有 AirSim 的情况下，先把"场景 -> 多模态数据 -> 接口 JSON"
     这条链路跑通，用于和队友对齐接口、调试下游解析；
  2) 每次改完代码先跑它做冒烟测试，比开 UE 快得多。

用法：
    python examples/demo_mock.py                                  # 用默认场景
    python examples/demo_mock.py configs/scene_tianjin_5km_smoke.yaml
    python examples/demo_mock.py configs/scene_weihai_100km_swarm.yaml --bus jsonl
"""

from __future__ import annotations

import argparse
import json
import os
import sys

# 让脚本能直接 import simgen（无需安装）
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from simgen.scene import Scene          # noqa: E402
from simgen.generator import SimEngine  # noqa: E402

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def main():
    ap = argparse.ArgumentParser(description="多模态数据生成 · 离线自闭环演示")
    ap.add_argument("config", nargs="?", default="configs/scene_tianjin_5km_smoke.yaml")
    ap.add_argument("--out", default=os.path.join(HERE, "output"))
    ap.add_argument("--bus", default="jsonl", choices=["null", "jsonl", "loopback"])
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--no-fusion", action="store_true")
    args = ap.parse_args()

    cfg = args.config if os.path.isabs(args.config) else os.path.join(HERE, args.config)
    scene = Scene.load(cfg)

    bus_kwargs = {}
    if args.bus == "jsonl":
        bus_kwargs = {"path": os.path.join(HERE, "output", scene.projectname,
                                           "all_messages.jsonl")}

    eng = SimEngine(scene, out_root=args.out, bus_kind=args.bus,
                    seed=args.seed, emit_fusion=not args.no_fusion,
                    bus_kwargs=bus_kwargs)

    if args.bus == "loopback":
        # 自闭环时挂一个"下游消费者"，验证消息能原样解析
        def consumer(topic, msg):
            pass
        eng.bus.subscribe("*", consumer)

    report = eng.run()

    # ---- 打印几条样例，方便肉眼比对接口文档 ----
    print("\n================ 样例消息（前 4 条结果消息） ================")
    shown = 0
    for m in eng.messages:
        if m.get("type") == "simData" and m.get("sensor_type") in ("AA01", "AA02", "AA03", "AA04", "AA00"):
            print(json.dumps(m, ensure_ascii=False, indent=2)[:1600])
            print("-" * 60)
            shown += 1
            if shown >= 4:
                break

    print("\n================ 接口自检 ================")
    print(json.dumps({k: report[k] for k in ("total", "passed", "failed", "frames")},
                     ensure_ascii=False))
    if report["failed"]:
        print("失败详情（前3条）:")
        print(json.dumps(report["details"][:3], ensure_ascii=False, indent=2))
    print(f"\n输出目录: {eng.recorder.root}")


if __name__ == "__main__":
    main()
