# -*- coding: utf-8 -*-
"""
bus.py —— 消息总线（MQTT 发布 / 本地自闭环）
================================================================
三个系统联调走 MQTT，主题按 8.14 文档：
    70001 仿真创建(pg_scene_modeling_start)
    70002 待识别数据
    70003 识别结果(pg_data_processor_finish)
    70004 仿真结束(pg_scene_modeling_end)

本模块提供可替换的总线实现：
- NullBus     : 只在内存里收集（默认，离线跑不报错）
- JsonlBus    : 每条消息落成一个 JSONL 文件（回放/排查）
- MqttBus     : 真发 MQTT（需要 pip install paho-mqtt）
- LoopbackBus : 本机自己发自己收，用于"自闭环"验证接口（老师要求的开发方式）

推荐开发姿势：先用 LoopbackBus 自闭环跑通，再换 MqttBus 联调。
"""

from __future__ import annotations

import json
import os
import threading
from typing import Any, Callable, Dict, List, Optional


class BaseBus:
    def __init__(self, name: str = "bus"):
        self.name = name
        self.sent: List[Dict[str, Any]] = []

    def publish(self, topic, msg: Dict[str, Any]) -> None:
        self.sent.append({"topic": str(topic), "msg": msg})

    def close(self) -> None:
        pass

    def stats(self) -> Dict[str, int]:
        out: Dict[str, int] = {}
        for item in self.sent:
            out[item["topic"]] = out.get(item["topic"], 0) + 1
        return out


class NullBus(BaseBus):
    """什么都不做，只在内存里留一份（默认）。"""


class JsonlBus(BaseBus):
    """把所有消息按 'topic' 写到同一个 JSONL 文件，方便回放。"""

    def __init__(self, path: str, name: str = "jsonl"):
        super().__init__(name)
        self.path = path
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        self._fh = open(path, "w", encoding="utf-8")

    def publish(self, topic, msg) -> None:
        super().publish(topic, msg)
        self._fh.write(json.dumps({"topic": str(topic), "msg": msg},
                                  ensure_ascii=False) + "\n")
        self._fh.flush()

    def close(self) -> None:
        try:
            self._fh.close()
        except Exception:
            pass


class MqttBus(BaseBus):
    """真实 MQTT 发布（需要 paho-mqtt）。"""

    def __init__(self, host: str = "127.0.0.1", port: int = 1883,
                 client_id: str = "sim_gen_pub", keepalive: int = 60,
                 qos: int = 0, username: str = "", password: str = ""):
        super().__init__("mqtt")
        try:
            import paho.mqtt.client as mqtt  # noqa
        except Exception as e:
            raise RuntimeError("未安装 paho-mqtt，请执行: pip install paho-mqtt") from e
        self._mqtt = mqtt
        self.client = mqtt.Client(client_id=client_id, clean_session=True)
        if username:
            self.client.username_pw_set(username, password)
        self.host, self.port, self.keepalive, self.qos = host, port, keepalive, qos
        self.connected = False

    def connect(self) -> None:
        self.client.connect(self.host, self.port, self.keepalive)
        self.client.loop_start()
        self.connected = True

    def publish(self, topic, msg) -> None:
        super().publish(topic, msg)
        payload = json.dumps(msg, ensure_ascii=False)
        info = self.client.publish(str(topic), payload, qos=self.qos)
        info.wait_for_publish(timeout=5)

    def close(self) -> None:
        try:
            self.client.loop_stop()
            self.client.disconnect()
        except Exception:
            pass


class LoopbackBus(BaseBus):
    """本机自闭环：publish 立刻回调订阅者，用于验证接口结构。

    老师在会上反复强调"各自先把自闭环跑通"——用的就是这个。
    消息会经历一次 JSON 序列化/反序列化，能提前发现不可序列化的字段。
    """

    def __init__(self, name: str = "loopback"):
        super().__init__(name)
        self._subs: Dict[str, List[Callable[[str, Dict[str, Any]], None]]] = {}
        self.received: List[Dict[str, Any]] = []

    def subscribe(self, topic, cb: Callable[[str, Dict[str, Any]], None]) -> None:
        self._subs.setdefault(str(topic), []).append(cb)

    def publish(self, topic, msg) -> None:
        super().publish(topic, msg)
        t = str(topic)
        payload = json.dumps(msg, ensure_ascii=False)
        got = json.loads(payload)            # 模拟过网：必须可 JSON 序列化
        if "*" in self._subs:
            for cb in self._subs["*"]:
                cb(t, got)
        for cb in self._subs.get(t, []):
            cb(t, got)
        self.received.append({"topic": t, "msg": got})


def make_bus(kind: str = "null", **kw) -> BaseBus:
    kind = (kind or "null").lower()
    if kind in ("null", "none", ""):
        return NullBus()
    if kind == "jsonl":
        return JsonlBus(kw.pop("path"))
    if kind == "mqtt":
        return MqttBus(**kw)
    if kind == "loopback":
        return LoopbackBus()
    raise ValueError(f"未知总线类型 {kind!r}")
