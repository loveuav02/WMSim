# -*- coding: utf-8 -*-
"""
validator.py —— 输出契约自检
================================================================
联调最大的风险是"字段名/结构对不上"。每次生成数据后跑一遍校验，
把不符合接口文档的消息挑出来，联调前自己先把问题消灭掉。
"""

from __future__ import annotations

from typing import Any, Dict, List, Tuple

from .messages import REQUIRED_FIELDS, TARGET_FIELDS, SIGNAL_FIELDS


def _missing(d: Dict[str, Any], fields: List[str]) -> List[str]:
    return [f for f in fields if f not in d]


def validate_message(msg: Dict[str, Any]) -> Tuple[bool, List[str]]:
    """校验单条消息，返回 (是否通过, 问题列表)。"""
    errs: List[str] = []
    mtype = msg.get("type")
    if mtype == "simStart":
        errs += [f"simStart 缺少字段 {f}" for f in _missing(msg, REQUIRED_FIELDS["simStart"])]
        for k in ("sence", "sensor", "target", "path"):
            if k in msg and not isinstance(msg[k], dict):
                errs.append(f"simStart.{k} 应为对象")
        return (len(errs) == 0, errs)

    if mtype != "simData":
        return False, [f"未知消息类型 type={mtype!r}"]

    code = msg.get("sensor_type")
    if code not in REQUIRED_FIELDS:
        return False, [f"未知 sensor_type={code!r}"]

    errs += [f"{code} 缺少顶层字段 {f}" for f in _missing(msg, REQUIRED_FIELDS[code])]

    if "target_number" in msg and "target_info" in msg:
        if msg["target_number"] != len(msg["target_info"]):
            errs.append(f"target_number={msg['target_number']} 与 target_info 长度 "
                        f"{len(msg['target_info'])} 不一致")

    tf = TARGET_FIELDS.get(code, [])
    for i, t in enumerate(msg.get("target_info", [])):
        errs += [f"{code}.target_info[{i}] 缺少字段 {f}" for f in _missing(t, tf)]
        loc = t.get("location")
        if code in ("AA01", "AA04", "AA00", "AA05") and isinstance(loc, (list, tuple)) and len(loc) != 3:
            errs.append(f"{code}.target_info[{i}].location 长度应为3(经度,纬度,高度)，实为{len(loc)}")
        if code in ("AA02",) and isinstance(loc, (list, tuple)) and len(loc) != 2:
            errs.append(f"{code}.target_info[{i}].location 长度应为2(经度,纬度)，实为{len(loc)}")
        if code == "AA03" and isinstance(loc, (list, tuple)) and len(loc) != 2:
            errs.append(f"{code}.target_info[{i}].location 长度应为2(像素x,y)，实为{len(loc)}")

    if code == "AA02":
        for i, s in enumerate(msg.get("signal_info", [])):
            errs += [f"AA02.signal_info[{i}] 缺少字段 {f}" for f in _missing(s, SIGNAL_FIELDS)]

    return (len(errs) == 0, errs)


def validate_many(msgs: List[Dict[str, Any]]) -> Dict[str, Any]:
    """批量校验，返回统计报告。"""
    total = len(msgs)
    bad = []
    for i, m in enumerate(msgs):
        ok, errs = validate_message(m)
        if not ok:
            bad.append({"index": i, "sensor_type": m.get("sensor_type") or m.get("type"),
                        "errors": errs})
    return {"total": total, "passed": total - len(bad), "failed": len(bad), "details": bad}
