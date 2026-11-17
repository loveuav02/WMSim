# -*- coding: utf-8 -*-
"""
scene.py —— 场景数据模型
================================================================
老师说的"一个场景 = 地理信息 + 传感器 + 目标"，这里就是它的代码化：

    Scene  地理信息（原点经纬度、范围、时间、批次）
    SensorSpec  传感器（四大类，类型/数量/位置/探测范围/角度误差/发现概率）
    TargetSpec  目标（类型、数量、编队、RCS/辐射源/声学/光学特征、威胁等级）
    PathSpec    航迹（航点列表，交给 trajectory.py 平滑）

配置用 YAML 写（configs/*.yaml），加载后变成这些 dataclass，
再喂给 generator.py 生成数据。
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field, asdict, fields as dc_fields
from typing import Any, Dict, List, Optional

import yaml

from .geo import LocalFrame, parse_lonlat_string, format_lonlat_string

# ---- 四大模态 + 融合 的接口编码（拓尔思/8.14 文档定义）----
SENSOR_CODE = {
    "active_radar": "AA01",      # 主动雷达
    "passive_radar": "AA02",     # 被动雷达
    "optical": "AA03",           # 光学
    "acoustic": "AA04",          # 声学
    "fusion": "AA00",            # 多源融合（AA05 亦见文档，见 messages.py 注释）
}
CODE_SENSOR = {v: k for k, v in SENSOR_CODE.items()}

# 结果上传 catalogId（8.14 文档）
CATALOG_ID = {
    "active_radar": 242,
    "passive_radar": 243,
    "optical": 244,
    "acoustic": 245,
    "fusion": 246,
}


# ============================ 目标 ============================

@dataclass
class EmitterSpec:
    """目标被动机载辐射源参数（给被动雷达用）。"""
    rf_ghz: float = 9.25          # 载频 GHz
    pw_us: float = 10.0           # 脉宽 us
    prf_hz: float = 2000.0        # 脉冲重复频率 Hz
    pa_db: float = 45.0           # 脉幅 dB
    inner_mod: str = "LFM"        # 脉内调制类型
    inter_mod: str = "N/A"        # 脉间调制类型


@dataclass
class AcousticSpec:
    """目标声学特征（给声学传感器用）。"""
    spl_db: float = 75.0          # 源声压级 dB @1m
    spectrum_peak_hz: float = 120.0   # 频谱主峰（旋翼/发动机）
    directivity: float = 0.7      # 指向性系数 0~1


@dataclass
class OpticalSpec:
    """目标光学特征（给光学传感器用）。"""
    size_m: List[float] = field(default_factory=lambda: [1.5, 1.5, 0.5])  # 长宽高 m
    rgb: List[float] = field(default_factory=lambda: [0.35, 0.35, 0.4])   # 基色


@dataclass
class ThreatSpec:
    value: float = 0.5            # 威胁值 0~1
    grade: str = "中威胁"          # 威胁等级
    function: str = "侦察"         # 目标功能


@dataclass
class TargetSpec:
    id: int
    name: str = "无人机"
    model: str = "generic_uav"    # 型号（对应接口 class 字段）
    class_cn: str = "无人机"       # 类型中文
    team: int = 0                 # 编队编号（同队同步机动）
    rcs_m2: float = 0.05          # 雷达截面积均值 m^2
    rcs_sigma: float = 0.01       # RCS 起伏标准差
    emitter: EmitterSpec = field(default_factory=EmitterSpec)
    acoustic: AcousticSpec = field(default_factory=AcousticSpec)
    optical: OpticalSpec = field(default_factory=OpticalSpec)
    threat: ThreatSpec = field(default_factory=ThreatSpec)
    speed_mps: float = 30.0       # 巡航速度
    max_accel: float = 5.0        # 最大加速度（航迹平滑约束）
    waypoints: List[List[float]] = field(default_factory=list)  # [[lon,lat,alt], ...]
    start_offset_s: float = 0.0   # 起飞延迟（编队错时）

    @staticmethod
    def from_dict(d: Dict[str, Any]) -> "TargetSpec":
        d = dict(d)
        d["emitter"] = EmitterSpec(**d.get("emitter", {}))
        d["acoustic"] = AcousticSpec(**d.get("acoustic", {}))
        d["optical"] = OpticalSpec(**d.get("optical", {}))
        d["threat"] = ThreatSpec(**d.get("threat", {}))
        # 向前兼容：忽略配置里多出来的字段（如界面新增的备注），避免旧引擎报错
        known = {f.name for f in dc_fields(TargetSpec)}
        dropped = [k for k in list(d) if k not in known]
        for k in dropped:
            d.pop(k)
        if dropped:
            print(f"[scene] 目标 {d.get('id', '?')} 忽略未识别字段: {', '.join(dropped)}")
        return TargetSpec(**d)


# ============================ 传感器 ============================

@dataclass
class SensorSpec:
    id: str
    kind: str                       # active_radar / passive_radar / optical / acoustic
    name: str = ""
    position: List[float] = field(default_factory=lambda: [0.0, 0.0, 0.0])  # [lon,lat,alt]
    range_km: float = 10.0          # 探测距离 km
    fov_az_deg: float = 360.0       # 方位视场
    fov_el_deg: float = 90.0        # 俯仰视场
    boresight_az_deg: float = 0.0   # 视场中心方位
    boresight_el_deg: float = 0.0   # 视场中心俯仰

    # 量测噪声（1σ）
    sigma_az_deg: float = 0.5
    sigma_el_deg: float = 0.5
    sigma_range_m: float = 15.0
    alt_sigma_scale: float = 3.0    # 高度方向误差放大倍数（老师明确要求高度更差）

    # 探测概率模型
    pd_max: float = 0.95            # 近距离最大发现概率
    pd_min: float = 0.20            # 边缘发现概率
    pfa: float = 1e-4               # 虚警概率（每帧）
    update_hz: float = 1.0          # 更新率 Hz（老师要求雷达 1Hz）

    # 声学专有
    array_gain_db: float = 15.0     # 声阵列处理增益
    noise_floor_db: float = 30.0    # 本底噪声级
    atm_db_per_km: float = 3.0      # 大气吸收

    # 光学专有
    resolution: List[int] = field(default_factory=lambda: [1920, 1080])
    hfov_deg: float = 60.0
    focal_mm: float = 25.0
    stream_url: str = ""            # RTSP 地址
    auto_track: bool = False        # 云台自动跟踪最近目标
    track_id: Optional[int] = None  # 指定跟踪目标
    min_px: float = 3.0             # 最小可成像像素（低于此判为看不见）

    @property
    def code(self) -> str:
        return SENSOR_CODE[self.kind]

    @staticmethod
    def from_dict(d: Dict[str, Any]) -> "SensorSpec":
        d = dict(d)
        # 向前兼容：忽略配置里多出来的字段（如 sensor_model / algorithm / mount 等
        # 界面新增的布设信息），性能字段仍以配置里显式给出的为准。
        known = {f.name for f in dc_fields(SensorSpec)}
        dropped = [k for k in list(d) if k not in known]
        for k in dropped:
            d.pop(k)
        if dropped:
            print(f"[scene] 传感器 {d.get('id', '?')} 忽略未识别字段: {', '.join(dropped)}")
        return SensorSpec(**d)


# ============================ 场景 ============================

@dataclass
class Scene:
    projectname: str = "demo_scene"
    batch: str = "0"
    center: List[float] = field(default_factory=lambda: [116.397, 39.909, 50.0])  # UE 原点
    name: str = "北京"
    area_km: float = 10.0                # 场景范围（用于地图/白模加载）
    start_time: str = "20261014090000000"
    duration_s: int = 60
    step_ms: int = 1000
    coordinate: str = "WGS84"
    map_provider: str = "amap"           # 场景真实化(二期)用：高德/百度
    targets: List[TargetSpec] = field(default_factory=list)
    sensors: List[SensorSpec] = field(default_factory=list)

    # ---- 派生 ----
    def frame(self) -> LocalFrame:
        lon, lat, alt = self.center
        return LocalFrame(lon, lat, alt)

    @property
    def steps(self) -> int:
        return int(self.duration_s * 1000 / self.step_ms)

    def sensors_of(self, kind: str) -> List[SensorSpec]:
        return [s for s in self.sensors if s.kind == kind]

    # ---- 加载 ----
    @staticmethod
    def from_dict(d: Dict[str, Any]) -> "Scene":
        d = dict(d)
        sc = d.get("scene", d)
        targets = [TargetSpec.from_dict(t) for t in sc.pop("targets", [])]
        sensors = [SensorSpec.from_dict(s) for s in sc.pop("sensors", [])]
        # 向前兼容：想定里多出来的段落（如想定描述/算法配置/库引用）不影响引擎
        known = {f.name for f in dc_fields(Scene)}
        dropped = [k for k in list(sc) if k not in known]
        for k in dropped:
            sc.pop(k)
        if dropped:
            print(f"[scene] 想定忽略未识别字段: {', '.join(dropped)}")
        scene = Scene(**sc)
        scene.targets = targets
        scene.sensors = sensors
        return scene

    @staticmethod
    def load(path: str) -> "Scene":
        with open(path, "r", encoding="utf-8") as f:
            if path.lower().endswith((".yaml", ".yml")):
                data = yaml.safe_load(f)
            else:
                import json
                data = json.load(f)
        return Scene.from_dict(data)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


# ============================ 便捷构造 ============================

def make_ring_waypoints(lon0: float, lat0: float, alt: float,
                        radius_km: float, n: int = 6,
                        start_deg: float = 0.0) -> List[List[float]]:
    """生成绕原点的环形航点（用于快速造一条巡逻航迹）。"""
    import math
    pts = []
    dlat = radius_km / 111.32
    dlon = radius_km / (111.32 * math.cos(math.radians(lat0)))
    for i in range(n):
        a = math.radians(start_deg + 360.0 * i / n)
        pts.append([lon0 + dlon * math.sin(a), lat0 + dlat * math.cos(a), alt])
    return pts


def make_line_waypoints(lon0: float, lat0: float, alt: float,
                        az_deg: float, length_km: float, n: int = 2) -> List[List[float]]:
    """生成一条沿指定方位角、指定长度的直线航点。"""
    import math
    pts = []
    for i in range(n):
        f = i / max(1, n - 1)
        d = length_km * f
        dn = d * math.cos(math.radians(az_deg))
        de = d * math.sin(math.radians(az_deg))
        pts.append([lon0 + de / (111.32 * math.cos(math.radians(lat0))),
                    lat0 + dn / 111.32, alt])
    return pts
