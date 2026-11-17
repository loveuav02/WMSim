# 低空多模态融合探测系统

本仓库包含物理世界、感知世界和决策世界三部分：

- 物理世界：展示北京天安门与北航海淀校区 UE 场景。
- 感知世界：在道路地图上编辑传感器、飞行目标和航迹，并同步四旋翼与光电传感器到 UE/AirSim。
- 决策世界：展示 Cesium 态势可视化和算法评估结果。

## Windows 一键启动

安装 Python 3.10 或更高版本并安装项目依赖后，双击：

```text
打开低空融合探测系统.cmd
```

系统默认地址为 `http://127.0.0.1:8001/portal`。启动器会优先使用
`latest-interface/sim_gen/.venv`，其次使用系统 Python。

首次配置环境可运行：

```text
latest-interface\sim_gen\scripts\setup_env.bat
```

## 目录

```text
latest-interface/sim_gen/
  airsim_bridge/   AirSim 桥接
  configs/         示例场景与想定
  gui/             Web GUI 与本地服务
  simgen/          数据生成核心
  ue_runtime/      UE 实时同步与光学采集
  examples/        可运行示例
  docs/            使用和接口文档
```

运行输出、地图瓦片缓存、本地账号库和本机数据库配置不会提交到 GitHub，程序会在需要时自动创建。MySQL 为可选后端；如需启用，请复制 `latest-interface/sim_gen/gui/db.example.json` 为 `db.json`，填写本机配置，并设置 `backend` 为 `mysql`。

UE 工程不包含在本仓库中。可通过 `SIMGEN_UE_EDITOR` 和 `SIMGEN_UE_PROJECT` 指定本机 UE 编辑器与工程路径。

更完整的模型、接口和运行说明见 [sim_gen README](latest-interface/sim_gen/README.md)。
