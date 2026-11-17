# -*- coding: utf-8 -*-
"""
sensor_library.py —— 传感器库（老师组会要求："传感器性能是死的，不能随便配"）
================================================================
设计原则（2026-10-25 组会）：
  1. 库里的型号 = 现实中买得到的设备，性能参数是**固定的**，配置界面只能"选型号 + 摆位置"。
  2. 性能参数取自公开产品资料的典型值，来源写在 source 字段里，方便答辩/汇报时解释。
  3. 师兄后续给来真实清单后，只需改这个文件，界面与引擎都不用动（库版本号 +1）。

每个型号的结构：
    key          库内唯一键（想定 YAML 里引用的就是它 —— "布设表"引用"库表"）
    kind         四大类：active_radar / passive_radar / optical / acoustic
    model        型号名（显示用）
    summary      一句话说明
    source       参数来源（公开资料典型值）
    directional  是否有探测方向（有 → 布设时要给方位角/俯仰角）
    perf         固定性能参数（与 simgen.SensorSpec 字段一一对应，下发时直接合并）
"""
from __future__ import annotations

LIB_VERSION = "2026-10-25 公开资料版 v1"

SENSOR_LIBRARY = {

    # ================= 主动雷达 =================
    "radar_near": {
        "kind": "active_radar",
        "model": "近程补盲雷达（X 波段）",
        "summary": "反无人机低空补盲，对小型无人机(RCS 0.01m²)探测 ≥5km，量程 10km",
        "source": "公开产品资料典型值：X 波段 9.2-9.8GHz，量程 10km，方位精度≤0.4°，"
                  "距离精度≤5m，俯仰覆盖 -5°~+40°，盲区 50m，跟踪 ≥200 批",
        "directional": False,
        "perf": {
            "range_km": 10.0, "fov_az_deg": 360.0, "fov_el_deg": 45.0,
            "sigma_az_deg": 0.4, "sigma_el_deg": 0.4, "sigma_range_m": 5.0,
            "alt_sigma_scale": 3.0, "pd_max": 0.95, "pd_min": 0.20,
            "pfa": 1e-4, "update_hz": 1.0,
        },
    },
    "radar_sector": {
        "kind": "active_radar",
        "model": "扇区警戒雷达（120°）",
        "summary": "定向扇区警戒（方位 120°），用于重点方向对空监视，量程 20km",
        "source": "老师组会举例：单面阵一般 90°/120°；参数取低空警戒雷达公开典型值",
        "directional": True,          # 需要给探测方位角
        "perf": {
            "range_km": 20.0, "fov_az_deg": 120.0, "fov_el_deg": 40.0,
            "sigma_az_deg": 0.4, "sigma_el_deg": 0.5, "sigma_range_m": 8.0,
            "alt_sigma_scale": 3.0, "pd_max": 0.95, "pd_min": 0.20,
            "pfa": 1e-4, "update_hz": 1.0,
        },
    },
    "radar_mid": {
        "kind": "active_radar",
        "model": "中程警戒雷达（S 波段）",
        "summary": "低空中程警戒，对典型目标(RCS 1m²) 25km / 车辆直升机 50km 级",
        "source": "公开资料典型值：脉冲多普勒，量程 100km 级，方位精度≤0.5°，"
                  "距离精度≤10m，最大探测高度 3000m，盲区≤50m",
        "directional": False,
        "perf": {
            "range_km": 50.0, "fov_az_deg": 360.0, "fov_el_deg": 30.0,
            "sigma_az_deg": 0.5, "sigma_el_deg": 0.6, "sigma_range_m": 10.0,
            "alt_sigma_scale": 3.0, "pd_max": 0.90, "pd_min": 0.20,
            "pfa": 1e-4, "update_hz": 1.0,
        },
    },
    "radar_far": {
        "kind": "active_radar",
        "model": "远程搜索雷达",
        "summary": "远程对空搜索，量程 100km 级，负责外围警戒目标指示",
        "source": "老师组会举例：近/中/远程按 10/50/100km 分档；参数取远程警戒雷达公开典型值",
        "directional": False,
        "perf": {
            "range_km": 100.0, "fov_az_deg": 360.0, "fov_el_deg": 25.0,
            "sigma_az_deg": 0.3, "sigma_el_deg": 0.5, "sigma_range_m": 20.0,
            "alt_sigma_scale": 3.0, "pd_max": 0.85, "pd_min": 0.20,
            "pfa": 1e-4, "update_hz": 1.0,
        },
    },

    # ================= 被动雷达（测向/侦察） =================
    "esm_station": {
        "kind": "passive_radar",
        "model": "被动测向站（全向侦察）",
        "summary": "无源侦收 0.2-6GHz 电磁信号，测向精度 1° 级，需 2 站以上交叉定位",
        "source": "公开产品资料典型值：无源侦察 200MHz-6GHz，探测 5-10km（目标辐射功率相关），"
                  "测向精度≤3°（高配 1° 级），多站交叉定位精度≤5%",
        "directional": False,
        "perf": {
            "range_km": 15.0, "fov_az_deg": 360.0, "fov_el_deg": 90.0,
            "sigma_az_deg": 1.0, "sigma_el_deg": 1.0, "sigma_range_m": 0.0,
            "pd_max": 0.95, "pd_min": 0.20, "pfa": 1e-4, "update_hz": 1.0,
        },
    },

    # ================= 光学 =================
    "eo_tracker": {
        "kind": "optical",
        "model": "光电跟踪仪（可见光+红外）",
        "summary": "长焦窄视场跟踪，水平视场 6°，对小型无人机探测 ~5km，2Hz",
        "source": "公开资料典型值：光电跟踪仪 1920×1080，变焦镜头 焦距 200mm 级，"
                  "测角精度 0.05° 级，作用距离 3-10km（目标尺寸/天气相关）",
        "directional": True,          # 需要给指向（方位+俯仰）
        "perf": {
            "range_km": 5.0, "fov_az_deg": 6.0, "fov_el_deg": 4.5,
            "sigma_az_deg": 0.05, "sigma_el_deg": 0.05, "sigma_range_m": 5.0,
            "pd_max": 0.90, "pd_min": 0.15, "pfa": 1e-4, "update_hz": 2.0,
            "resolution": [1920, 1080], "hfov_deg": 6.0, "focal_mm": 200.0,
            "min_px": 2.0, "auto_track": True,
            "stream_url": "rtsp://127.0.0.1:8554/optical_1",
        },
    },
    "eo_wide": {
        "kind": "optical",
        "model": "广角光电监视仪",
        "summary": "广角全程监视（水平视场 40°），近距离探测 ~2km，1Hz",
        "source": "公开资料典型值：广角定焦镜头，用于要地监视告警，探测距离 1-3km",
        "directional": True,
        "perf": {
            "range_km": 2.0, "fov_az_deg": 40.0, "fov_el_deg": 30.0,
            "sigma_az_deg": 0.15, "sigma_el_deg": 0.15, "sigma_range_m": 10.0,
            "pd_max": 0.85, "pd_min": 0.15, "pfa": 1e-4, "update_hz": 1.0,
            "resolution": [1920, 1080], "hfov_deg": 40.0, "focal_mm": 25.0,
            "min_px": 2.0, "auto_track": False,
            "stream_url": "rtsp://127.0.0.1:8554/optical_2",
        },
    },

    # ================= 声学 =================
    "acoustic_array": {
        "kind": "acoustic",
        "model": "声学探测阵列（多麦克风阵）",
        "summary": "4 麦克风以上阵列，阵处理增益 15dB，探测低空旋翼目标 ~3km",
        "source": "公开资料典型值：反无人机声学阵列探测 1-5km（旋翼声纹），"
                  "测向精度 1-3°，需阵列增益补偿远场衰减",
        "directional": False,
        "perf": {
            "range_km": 3.0, "fov_az_deg": 360.0, "fov_el_deg": 90.0,
            "sigma_az_deg": 2.0, "sigma_el_deg": 2.0, "sigma_range_m": 50.0,
            "pd_max": 0.85, "pd_min": 0.10, "pfa": 1e-4, "update_hz": 1.0,
            "array_gain_db": 15.0, "noise_floor_db": 30.0, "atm_db_per_km": 3.0,
        },
    },
}

# 每类传感器的处理算法选项（任务补充录音：每个传感器一个下拉框 + 全局融合下拉框）
ALGORITHMS = {
    "active_radar": [
        "CFAR 恒虚警检测",
        "点迹凝聚-DBSCAN 聚类",
        "卡尔曼滤波跟踪",
    ],
    "passive_radar": [
        "测向交叉定位",
        "TDOA 时差定位",
        "单站测向+粗定位",
    ],
    "optical": [
        "背景减除运动检测",
        "YOLOv8 目标检测",
        "双目立体定位",
    ],
    "acoustic": [
        "梅尔频谱+CNN 分类",
        "TDOA 阵列定位",
        "声纹特征识别",
    ],
}

FUSION_ALGORITHMS = [
    "加权最小二乘融合",
    "JPDA 多目标关联融合",
    "MHT 多假设跟踪",
    "神经网络特征级融合",
]

DEFAULT_ALGORITHM = {
    "active_radar": ALGORITHMS["active_radar"][0],
    "passive_radar": ALGORITHMS["passive_radar"][0],
    "optical": ALGORITHMS["optical"][1],
    "acoustic": ALGORITHMS["acoustic"][0],
}


def get_model(key: str) -> dict:
    return SENSOR_LIBRARY[key]
