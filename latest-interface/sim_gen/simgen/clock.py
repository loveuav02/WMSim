# -*- coding: utf-8 -*-
"""
clock.py —— 统一时间戳
================================================================
接口文档里时间字段有好几种写法，必须统一，否则融合/可视化对不齐：

1) simStart 的 startTime/endTime : "YYYYMMDDHHMMSSFF"（17位，FF=1/100秒）
   文档示例 "2025080812003000" 为 16 位（FF 为 00 时可省一位）
2) 雷达/被动/光学/声学的 "time"   : int32，输出结果时刻
   —— 拓尔思 v5 示例给的是 Unix 秒（1765789249），本库默认也用 Unix 秒
3) AA00 融合结果的 "time"        : 20240804092633（14位紧凑串）

本模块提供 17 位主格式 + Unix 秒的双向转换，以及一个按 step 推进的仿真时钟。
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

TS17_FMT = "%Y%m%d%H%M%S"
CST = timezone(timedelta(hours=8))     # 中国标准时间 UTC+8


def now_ts17() -> str:
    """当前时间的 17 位时间戳（含 1/100 秒）。"""
    now = datetime.now(CST)
    return now.strftime(TS17_FMT) + f"{now.microsecond // 10000:02d}"


def parse_ts17(s: str) -> datetime:
    """解析 17/16/14 位紧凑时间戳 -> datetime（按秒精度）。"""
    s = str(s).strip()
    digits = "".join(ch for ch in s if ch.isdigit())
    if len(digits) < 14:
        raise ValueError(f"时间戳位数不足: {s!r}")
    core = digits[:14]
    sec = datetime.strptime(core, TS17_FMT)
    return sec.replace(tzinfo=CST)


def ts17_to_epoch(s: str) -> int:
    """17位时间戳 -> Unix 秒（int）。"""
    return int(parse_ts17(s).timestamp())


def epoch_to_ts17(epoch: float, centis: int = 0) -> str:
    """Unix 秒 -> 17位时间戳。"""
    dt = datetime.fromtimestamp(epoch, tz=CST)
    return dt.strftime(TS17_FMT) + f"{int(centis) % 100:02d}"


def shorten_ts(epoch: float) -> str:
    """Unix 秒 -> 14位紧凑串（AA00 融合结果用）。"""
    return datetime.fromtimestamp(epoch, tz=CST).strftime(TS17_FMT)


class SimClock:
    """按固定步长推进的仿真时钟。

    例：SimClock("20261014090000000", step_ms=1000, steps=60)
        -> 0s, 1s, ... 59s 共 60 帧
    """

    def __init__(self, start_ts17: str, step_ms: int = 1000, steps: int = 60):
        self.start = parse_ts17(start_ts17)
        self.step_ms = int(step_ms)
        self.steps = int(steps)

    @property
    def start_epoch(self) -> int:
        return int(self.start.timestamp())

    @property
    def end_epoch(self) -> int:
        return int((self.start + timedelta(milliseconds=self.step_ms * (self.steps - 1))).timestamp())

    def start_ts17_full(self) -> str:
        return self.start.strftime(TS17_FMT) + "00"

    def end_ts17_full(self) -> str:
        end = self.start + timedelta(milliseconds=self.step_ms * (self.steps - 1))
        return end.strftime(TS17_FMT) + "00"

    def __iter__(self):
        """迭代产出 (idx, 仿真时刻距开始的秒数, Unix秒, 17位时间戳)。"""
        for i in range(self.steps):
            dt = self.start + timedelta(milliseconds=self.step_ms * i)
            yield i, i * self.step_ms / 1000.0, int(dt.timestamp()), dt.strftime(TS17_FMT) + "00"

    def __len__(self) -> int:
        return self.steps
