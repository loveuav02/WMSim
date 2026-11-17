# -*- coding: utf-8 -*-
"""airsim_bridge —— UE / Cosys-AirSim 桥接层。

  build_settings.py   场景配置 -> AirSim settings.json + 桥接元数据
  optical_capture.py  连接 AirSim 采集光学四模态，直接产出 AA03 接口消息
  settings_template.json  手改用的 settings 模板（推荐用 build_settings 自动生成）
"""

from .build_settings import build_bridge_meta, build_settings, write_settings  # noqa: F401

__all__ = ["build_settings", "build_bridge_meta", "write_settings"]
