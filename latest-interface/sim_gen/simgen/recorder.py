# -*- coding: utf-8 -*-
"""
recorder.py —— 数据落盘
================================================================
把生成结果按"下游好取"的方式组织：

  output/<projectname>/<batch>/
      simStart.json                  仿真创建消息（场景/传感器/目标/航迹）
      messages/AA01_<sid>.jsonl      各传感器逐帧消息（回放/联调用）
      truth/truth_track.csv          真值航迹（单位：经纬高+东北天速度）
      tracks/AA01_<sid>_t<id>.csv    各传感器对各目标的定位航迹（按文档列名）
      features/                      中间特征图（RD/时频/梅尔/深度/边缘）
      logs/validate_report.json      接口字段自检报告

CSV 列名直接采用接口文档里的表头（中文），方便和拓尔思/算法平台对齐。
"""

from __future__ import annotations

import csv
import json
import os
from typing import Any, Dict, List, Optional


class Recorder:
    def __init__(self, root: str, projectname: str, batch: str = "0"):
        self.root = os.path.join(root, projectname, str(batch))
        self.dirs = {
            "messages": os.path.join(self.root, "messages"),
            "truth": os.path.join(self.root, "truth"),
            "tracks": os.path.join(self.root, "tracks"),
            "features": os.path.join(self.root, "features"),
            "logs": os.path.join(self.root, "logs"),
        }
        for d in self.dirs.values():
            os.makedirs(d, exist_ok=True)
        self._msg_files: Dict[str, Any] = {}
        self._track_files: Dict[str, Any] = {}
        self._track_writers: Dict[str, Any] = {}
        self._truth_writer = None
        self._truth_fh = None

    # ---------------- simStart ----------------
    def write_sim_start(self, msg: Dict[str, Any]) -> str:
        p = os.path.join(self.root, "simStart.json")
        with open(p, "w", encoding="utf-8") as f:
            json.dump(msg, f, ensure_ascii=False, indent=2)
        return p

    # ---------------- 逐帧消息 ----------------
    def append_message(self, sensor_key: str, msg: Dict[str, Any]) -> None:
        fh = self._msg_files.get(sensor_key)
        if fh is None:
            path = os.path.join(self.dirs["messages"], f"{sensor_key}.jsonl")
            fh = open(path, "w", encoding="utf-8")
            self._msg_files[sensor_key] = fh
        fh.write(json.dumps(msg, ensure_ascii=False) + "\n")
        fh.flush()

    # ---------------- 真值航迹 ----------------
    TRUTH_HEADER = ["时间戳", "仿真时刻s", "目标编号", "目标类型", "目标型号",
                    "经度", "纬度", "高度", "东向速度", "北向速度", "天向速度",
                    "速度大小", "航向角"]

    def write_truth_row(self, row: List[Any]) -> None:
        if self._truth_writer is None:
            path = os.path.join(self.dirs["truth"], "truth_track.csv")
            self._truth_fh = open(path, "w", newline="", encoding="utf-8-sig")
            self._truth_writer = csv.writer(self._truth_fh)
            self._truth_writer.writerow(self.TRUTH_HEADER)
        self._truth_writer.writerow(row)

    # ---------------- 各传感器定位航迹 ----------------
    TRACK_HEADER = {
        "AA01": ["时间戳", "目标类型", "目标编号", "经度", "纬度", "高度",
                 "东向速度", "北向速度", "天向速度", "目标RCS"],
        "AA02": ["时间戳", "目标类型", "目标编号", "经度", "纬度",
                 "PDW_pw", "PDW_pa", "PDW_rf", "PDW_prf", "PDW_doa",
                 "脉内调制类型", "脉间调制类型"],
        "AA03": ["时间戳", "目标编号", "目标类型", "预测概率",
                 "像素x", "像素y", "俯仰角", "偏航角", "成像宽px", "成像高px"],
        "AA04": ["时间戳", "目标编号", "目标类型", "经度", "纬度", "高度",
                 "俯仰角", "偏航角"],
    }

    def append_track(self, code: str, sensor_id: str, target_id: int,
                     row: List[Any]) -> None:
        key = f"{code}_{sensor_id}_t{target_id}"
        w = self._track_writers.get(key)
        if w is None:
            path = os.path.join(self.dirs["tracks"], f"{key}.csv")
            fh = open(path, "w", newline="", encoding="utf-8-sig")
            self._track_files[key] = fh
            w = csv.writer(fh)
            w.writerow(self.TRACK_HEADER.get(code, ["时间戳"] + [f"col{i}" for i in range(1, 10)]))
            self._track_writers[key] = w
        w.writerow(row)

    # ---------------- 特征图 ----------------
    def feature_dir(self, sensor_key: str) -> str:
        d = os.path.join(self.dirs["features"], sensor_key)
        os.makedirs(d, exist_ok=True)
        return d

    # ---------------- 报告 ----------------
    def write_report(self, name: str, obj: Dict[str, Any]) -> str:
        p = os.path.join(self.dirs["logs"], name)
        with open(p, "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False, indent=2)
        return p

    def close(self) -> None:
        for fh in list(self._msg_files.values()) + list(self._track_files.values()):
            try:
                fh.close()
            except Exception:
                pass
        if self._truth_fh:
            try:
                self._truth_fh.close()
            except Exception:
                pass
