# -*- coding: utf-8 -*-
"""
demo_mqtt_loopback.py —— 接口自闭环 / MQTT 收发验证
================================================================
老师反复强调的工作方法："三个系统先定好接口，然后各自自闭环开发，互相不等"。
本脚本就是自闭环的两种姿势：

  模式 A（loopback，默认）：本进程自己 publish 自己 subscribe，
      消息会过一遍 JSON 序列化，能提前暴露"字段不可序列化/缺字段"的问题。
  模式 B（mqtt）：需要本地或远端有 MQTT Broker（如 EMQX / Mosquitto），
      --host 指定地址，就把数据真发出去，队友可以直接订阅。

用法：
    python examples/demo_mqtt_loopback.py configs/scene_tianjin_5km_smoke.yaml
    python examples/demo_mqtt_loopback.py configs/xxx.yaml --mode mqtt --host 127.0.0.1 --port 1883
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from simgen.bus import LoopbackBus, MqttBus            # noqa: E402
from simgen.generator import SimEngine                 # noqa: E402
from simgen.messages import (TOPIC_RESULT, TOPIC_SIM_END,   # noqa: E402
                             TOPIC_SIM_START)
from simgen.scene import Scene                         # noqa: E402

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

TOPIC_NAME = {str(TOPIC_SIM_START): "70001 仿真创建",
              "70002": "70002 待识别数据",
              str(TOPIC_RESULT): "70003 识别结果",
              str(TOPIC_SIM_END): "70004 仿真结束"}


def main():
    ap = argparse.ArgumentParser(description="多模态数据的 MQTT 收发 / 接口自闭环")
    ap.add_argument("config", nargs="?", default="configs/scene_tianjin_5km_smoke.yaml")
    ap.add_argument("--mode", default="loopback", choices=["loopback", "mqtt"])
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=1883)
    ap.add_argument("--out", default=os.path.join(HERE, "output"))
    args = ap.parse_args()

    cfg = args.config if os.path.isabs(args.config) else os.path.join(HERE, args.config)
    scene = Scene.load(cfg)

    counter = Counter()
    sample = {}

    if args.mode == "loopback":
        bus = LoopbackBus()

        def on_msg(topic, msg):
            counter[topic] += 1
            sample.setdefault(topic, msg)

        bus.subscribe("*", on_msg)
        print("[模式] loopback 自闭环（消息经 JSON 序列化后回到本进程）")
    else:
        bus = MqttBus(host=args.host, port=args.port, client_id="simgen_demo")

        def on_connect(client, userdata, flags, rc):
            client.subscribe([(str(TOPIC_SIM_START), 0),
                              (str(TOPIC_RESULT), 0),
                              (str(TOPIC_SIM_END), 0)])
        bus.client.on_connect = on_connect
        bus.client.on_message = lambda c, u, m: counter.update([m.topic])
        bus.connect()
        print(f"[模式] mqtt 真发 -> {args.host}:{args.port}")

    eng = SimEngine(scene, out_root=args.out, bus=bus, emit_fusion=False, verbose=True)
    report = eng.run()

    print("\n================ 总线统计 ================")
    for topic, n in sorted(counter.items()):
        print(f"  {TOPIC_NAME.get(topic, topic)}: {n} 条")
    if not counter:
        print(f"  (未收到订阅消息；发送端统计: {report['bus_stats']})")

    if sample:
        t = sorted(sample)[0]
        print(f"\n---- 订阅到的样例（topic={t}）----")
        print(json.dumps(sample[t], ensure_ascii=False, indent=2)[:900])

    print("\n[要点] 联调时把 --mode mqtt --host <broker_ip> 指到平台的 broker 即可；"
          "平时就用 loopback 自测，不用等别人。")


if __name__ == "__main__":
    main()
