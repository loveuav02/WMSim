# -*- coding: utf-8 -*-
"""
simgen —— 场景仿真与数据生成子系统（本组自研部分）
================================================================
一句话：吃"场景配置"，吐"符合接口约定的多模态探测数据"。

模块地图
--------
geo.py        经纬高 <-> ENU/NED 坐标转换（一切数据的地基）
clock.py      统一时间戳（17位 / Unix秒 / 14位紧凑串）
scene.py      场景模型：地理信息 + 传感器 + 目标（YAML 可配）
trajectory.py 航点 -> 动力学平滑航迹（Catmull-Rom 限速限加速）
sensors/      四大模态：主动雷达AA01 / 被动雷达AA02 / 光学AA03 / 声学AA04
messages.py   接口消息（simStart、AA00~AA05、结果上传、MQTT主题）
validator.py  接口字段自检
generator.py  仿真主引擎（逐帧跑通并出数）
bus.py        MQTT / 本地自闭环总线
recorder.py   结果落盘（JSONL + CSV + 特征图）
imgio.py      手写 PNG（零重依赖出特征图）
"""

from .scene import Scene, SensorSpec, TargetSpec, SENSOR_CODE   # noqa: F401
from .generator import SimEngine                                 # noqa: F401
from .clock import SimClock, now_ts17, ts17_to_epoch             # noqa: F401

__all__ = ["Scene", "SensorSpec", "TargetSpec", "SENSOR_CODE",
           "SimEngine", "SimClock", "now_ts17", "ts17_to_epoch"]
__version__ = "0.1.0"
