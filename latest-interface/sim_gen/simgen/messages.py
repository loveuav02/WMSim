# -*- coding: utf-8 -*-
"""
messages.py —— 对外接口消息（严格对齐 8.14 接口核对 + 拓尔思 v5 数据格式）
================================================================
本模块只负责"长什么样"：把内部计算结果组装成接口规定的 JSON 结构，
并提供字段校验。生成器(generator.py)负责"怎么算"，这里负责"怎么发"。

覆盖的消息
----------
simStart            仿真创建（70001）仿真推演系统 -> 算法管理调度平台
simData(待识别数据)  数据整编系统 -> 算法管理调度平台（70002）
AA01 主动雷达结果    目标探测信息 JSON + 航迹 CSV
AA02 被动雷达结果    signal_info(PDW) + target_info
AA03 光学结果        图像坐标 + 朝向 + 图片 fileUrl
AA04 声学结果        目标位置 + 朝向
AA00 多源融合结果    含轨迹/预测位置/威胁等级（AA05 为另一版本编码，见文末说明）
simData(仿真结束)    含 endFlag=True（70004）

注意：文档中 AA05 与 AA00 都指"多源融合"，本库统一用 build_fusion_message(...)，
     通过参数 sensor_type 选择 "AA00" 或 "AA05"，避免联调时两边不一致。
"""

from __future__ import annotations

import time
from typing import Any, Dict, List, Optional

import numpy as np

from .scene import CATALOG_ID, SENSOR_CODE

# ---- MQTT 主题（8.14 文档）----
TOPIC_SIM_START = 70001        # pg_scene_modeling_start  仿真创建
TOPIC_DATA_READY = 70002       # 待识别数据
TOPIC_RESULT = 70003           # pg_data_processor_finish 识别结果
TOPIC_SIM_END = 70004          # pg_scene_modeling_end    仿真结束

# ---- 结果上传 API（8.14 文档）----
UPLOAD_API = "http://172.16.10.13:30695/api/hdmc/datamanager/datasource/fileUpload"


# ==================================================================
# 1. 仿真创建 simStart
# ==================================================================

def build_sim_start(scene, sensor_ids: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    """按 8.14 图12 结构生成 simStart。

    sensor_ids: {sensor.id: 显示的编号}，可不传，默认用 sensor.id。
    """
    from .geo import format_lonlat_string
    lon0, lat0, alt0 = scene.center
    sensor_ids = sensor_ids or {}

    def _sensor_type(kind: str) -> str:
        return {
            "active_radar": "activesensor",
            "passive_radar": "passivesensor",
            "optical": "opticssensor",
            "acoustic": "acousticsensor",
        }.get(kind, kind)

    sensors = {}
    for i, s in enumerate(scene.sensors, start=1):
        sensors[f"sensor{i:02d}"] = {
            "type": _sensor_type(s.kind),
            "id": sensor_ids.get(s.id, s.id),
            "name": s.name or s.kind,
            "position": format_lonlat_string(*s.position),
            "range": s.range_km,
        }

    targets = {}
    for i, t in enumerate(scene.targets, start=1):
        targets[f"target{i:02d}"] = {
            "type": t.model,
            "id": str(t.id),
            "name": t.class_cn,
            "position": format_lonlat_string(*(t.waypoints[0] if t.waypoints else scene.center)),
        }

    paths = {}
    for i, t in enumerate(scene.targets, start=1):
        wp = t.waypoints or [scene.center]
        paths[f"path{i:02d}"] = {
            "type": t.model,
            "id": str(t.id),
            "path": {f"point{j+1}": format_lonlat_string(*p) for j, p in enumerate(wp)},
        }

    return {
        "type": "simStart",
        "sence": {
            "projectname": scene.projectname,
            "center": format_lonlat_string(lon0, lat0, alt0),
            "batch": scene.batch,
            "startTime": scene.start_time,
            "endTime": _end_time_str(scene),
            "stepTime": str(scene.step_ms),
        },
        "sensor": sensors,
        "target": targets,
        "path": paths,
    }


def _end_time_str(scene) -> str:
    from .clock import SimClock
    clk = SimClock(scene.start_time, scene.step_ms, scene.steps)
    return clk.end_ts17_full()


# ==================================================================
# 2. 待识别数据（数据整编系统 -> 算法管理调度平台）
# ==================================================================

def build_data_ready(projectname: str, batch: str, sensor_type: str,
                     start_epoch: int, end_epoch: int, total_num: int,
                     database: str = "iot", table: str = "", schema: str = "***",
                     time_col: str = "file_create_time", end_flag: bool = False,
                     sim_id: str = "") -> Dict[str, Any]:
    """数据解析完成通知（含仿真结束标志位）。"""
    ts = lambda e: time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(e))
    msg = {
        "type": "simData",
        "projectname": projectname,
        "batch": batch,
        "databaseName": database,
        "tableName": table or f"t_{SENSOR_CODE.get(sensor_type, sensor_type)}_data",
        "schemaName": schema,
        "startTime": ts(start_epoch),
        "endTime": ts(end_epoch),
        "timeColumn": time_col,
        "totalNum": total_num,
        "endFlag": end_flag,
    }
    if sim_id:
        msg["simID"] = sim_id
    return msg


# ==================================================================
# 3. 各模态结果 —— AA01 主动雷达
# ==================================================================

def build_active_radar(projectname: str, batch: str, epoch: int,
                       sensor_id: str, targets: List[Dict[str, Any]],
                       files: Optional[List[str]] = None,
                       record_id: str = "0") -> Dict[str, Any]:
    """AA01 主动雷达目标探测信息。

    targets 每项: {rcs, location:[lon,lat,alt], id, class, speed:[ve,vn,vs]}
    """
    return {
        "type": "simData",
        "projectname": projectname,
        "batch": batch,
        "time": int(epoch),
        "sensor_type": "AA01",
        "sensor_id": str(sensor_id),
        "files": files or [],
        "target_number": len(targets),
        "target_info": targets,
        "recordid": str(record_id),
        "fileUrl": [],
        "filePreviewUrl": [],
    }


# ==================================================================
# 4. AA02 被动雷达
# ==================================================================

def build_passive_radar(projectname: str, batch: str, epoch: int,
                        sensor_id: str, signal_info: List[Dict[str, Any]],
                        targets: List[Dict[str, Any]],
                        files: Optional[List[str]] = None,
                        record_id: str = "0") -> Dict[str, Any]:
    """AA02 被动雷达结果，含 PDW 信号描述字。

    signal_info 每项: {sensor_id, pw, pa, rf, prf, doa, inner_mod, inter_mod,
                       target_class, target_id}
    targets 每项: {location:[lon,lat], id, class}
    """
    return {
        "type": "simData",
        "projectname": projectname,
        "batch": batch,
        "time": int(epoch),
        "sensor_type": "AA02",
        "files": files or [],
        "signal_info": signal_info,
        "target_number": len(targets),
        "target_info": targets,
        "recordid": str(record_id),
        "fileUrl": [],
        "filePreviewUrl": [],
    }


# ==================================================================
# 5. AA03 光学
# ==================================================================

def build_optical(projectname: str, batch: str, epoch: int, sensor_id: str,
                  targets: List[Dict[str, Any]],
                  image_ids: Optional[List[str]] = None,
                  file_urls: Optional[List[str]] = None,
                  preview_urls: Optional[List[str]] = None,
                  record_id: str = "0") -> Dict[str, Any]:
    """AA03 光学目标探测信息。

    targets 每项: {location:[x_px,y_px], id, class, direction:[pitch,yaw]}
                  （可附加 bbox / width_px 等扩展字段）
    """
    return {
        "type": "simData",
        "projectname": projectname,
        "batch": batch,
        "time": int(epoch),
        "sensor_type": "AA03",
        "sensor_id": str(sensor_id),
        "files": image_ids or [],
        "target_number": len(targets),
        "target_info": targets,
        "recordid": str(record_id),
        "fileUrl": file_urls or [],
        "filePreviewUrl": preview_urls or [],
    }


# ==================================================================
# 6. AA04 声学
# ==================================================================

def build_acoustic(projectname: str, batch: str, epoch: int, sensor_id: str,
                   targets: List[Dict[str, Any]],
                   image_ids: Optional[List[str]] = None,
                   file_urls: Optional[List[str]] = None,
                   preview_urls: Optional[List[str]] = None,
                   record_id: str = "0") -> Dict[str, Any]:
    """AA04 声学目标探测信息。

    targets 每项: {location:[lon,lat,alt], id, class, direction:[pitch,yaw]}
    """
    return {
        "type": "simData",
        "projectname": projectname,
        "batch": batch,
        "time": int(epoch),
        "sensor_type": "AA04",
        "sensor_id": str(sensor_id),
        "files": image_ids or [],
        "target_number": len(targets),
        "target_info": targets,
        "recordid": str(record_id),
        "fileUrl": file_urls or [],
        "filePreviewUrl": preview_urls or [],
    }


# ==================================================================
# 7. AA00 / AA05 多源融合
# ==================================================================

def build_fusion(projectname: str, batch: str, epoch: int,
                 sensor_list: List[str], targets: List[Dict[str, Any]],
                 sensor_group_id: int = 0, sensor_type: str = "AA00",
                 record_id: str = "0") -> Dict[str, Any]:
    """多源融合结果。

    sensor_type: "AA00"（拓尔思 v5）或 "AA05"（8.14 文档），按对接方口径选。
    targets 每项: {type, class, id, location:[lon,lat,alt], speed:[ve,vn,vu],
                   acceleration:[ae,an,au], threat_value, threat_grade,
                   function, features, trajectory, location_pred}
    """
    msg = {
        "type": "simData",
        "projectname": projectname,
        "batch": batch,
        "time": int(epoch),
        "sensor_type": sensor_type,
        "sensor_list": sensor_list,
        "sensor_group_id": sensor_group_id,
        "target_number": len(targets),
        "target_info": targets,
        "recordid": str(record_id),
    }
    return msg


# ==================================================================
# 8. 结果文件上传（MinIO / 数据整编 API）
# ==================================================================

CATALOG_ID = CATALOG_ID  # 复用 scene.py 定义：242主动 243被动 244光学 245声学 246融合


def build_upload_form(sensor_kind: str, app_id: str) -> Dict[str, Any]:
    """返回上传时要带的表单字段（catalogId / appId）。"""
    return {"catalogId": CATALOG_ID[sensor_kind], "appId": str(app_id)}


def upload_file(api_url: str, file_path: str, sensor_kind: str, app_id: str,
                timeout: float = 20.0) -> Dict[str, Any]:
    """按 8.14 文档示例上传结果文件到数据整编系统（需 requests）。

    未安装 requests 时返回 {"skipped": ...}，方便离线自闭环时不报错。
    """
    try:
        import os
        import requests
    except Exception as e:  # pragma: no cover
        return {"status": -1, "message": f"requests 不可用: {e}", "skipped": True}

    if not os.path.exists(file_path):
        return {"status": -1, "message": f"文件不存在: {file_path}", "skipped": True}

    form = build_upload_form(sensor_kind, app_id)
    with open(file_path, "rb") as fh:
        files = {"file": (os.path.basename(file_path), fh, "application/octet-stream")}
        try:
            r = requests.post(api_url, files=files, data=form, timeout=timeout)
            out = {"status": r.status_code, "message": r.text}
            try:
                out.update(r.json())
            except Exception:
                pass
            return out
        except Exception as e:
            return {"status": -1, "message": str(e), "skipped": True}


# ==================================================================
# 9. 字段校验表（联调前自查，validator.py 使用）
# ==================================================================

REQUIRED_FIELDS = {
    "simStart": ["type", "sence", "sensor", "target", "path"],
    "AA01": ["type", "projectname", "batch", "time", "sensor_type", "sensor_id",
             "target_number", "target_info", "recordid"],
    "AA02": ["type", "projectname", "batch", "time", "sensor_type", "signal_info",
             "target_number", "target_info", "recordid"],
    "AA03": ["type", "projectname", "batch", "time", "sensor_type", "sensor_id",
             "files", "target_number", "target_info", "recordid"],
    "AA04": ["type", "projectname", "batch", "time", "sensor_type", "sensor_id",
             "target_number", "target_info", "recordid"],
    "AA00": ["type", "projectname", "batch", "time", "sensor_type", "sensor_list",
             "target_number", "target_info"],
    "AA05": ["type", "projectname", "batch", "time", "sensor_type", "sensor_list",
             "target_number", "target_info"],
}

# 各模态 target_info 内必填字段
TARGET_FIELDS = {
    "AA01": ["rcs", "location", "id", "class", "speed"],
    "AA02": ["location", "id", "class"],
    "AA03": ["location", "id", "class", "direction"],
    "AA04": ["location", "id", "class"],
    "AA00": ["class", "id", "location", "speed", "threat_value", "threat_grade"],
    "AA05": ["class", "id", "location", "location_pred", "threat"],
}

SIGNAL_FIELDS = ["sensor_id", "pw", "pa", "rf", "prf", "doa",
                 "inner_mod", "inter_mod", "target_class", "target_id"]


# ==================================================================
# 10. 接口净化：保证消息可 JSON 序列化，且不把内部字段发出去
# ==================================================================

def safe_json(obj):
    """递归净化：
    - numpy 标量/数组 -> Python 原生 int/float/list
    - 以 "_" 开头的键在 dict 中被剔除（内部中间量，不对外）
    保证 publish/落盘时不会因 ndarray 报错，也保证输出严格贴合接口契约。
    """
    if isinstance(obj, dict):
        return {k: safe_json(v) for k, v in obj.items() if not str(k).startswith("_")}
    if isinstance(obj, (list, tuple)):
        return [safe_json(v) for v in obj]
    if isinstance(obj, np.ndarray):
        return [safe_json(v) for v in obj.tolist()]
    if isinstance(obj, (np.integer,)):
        return int(obj)
    if isinstance(obj, (np.floating,)):
        return float(obj)
    if isinstance(obj, (np.bool_,)):
        return bool(obj)
    return obj
