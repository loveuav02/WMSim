# 场景仿真与数据生成子系统（sim_gen）

> 本目录是"场景设置 + 数据生成"两大块的实际代码实现。
> 不依赖 UE 也能跑通全链路（离线自闭环），装上 Cosys-AirSim 后可直接对接 UE 取真实光学画面。

---

## 0. 30 秒上手

### 方式一：双击（最省事）
```
..\..\打开低空融合探测系统.cmd  一键启动服务并打开完整系统门户
scripts\run_simulation.bat      跑一次仿真（有菜单，选 1 就行）
scripts\start_gui.bat           打开场景配置界面（浏览器里配场景）
scripts\setup_env.bat           一次性装环境（本机已装过）
```

### 方式二：命令行
```powershell
cd latest-interface\sim_gen
python examples\demo_mock.py configs\scene_tianjin_5km_smoke.yaml
```
> 推荐先运行 `scripts\setup_env.bat` 创建 `.venv`；启动器会优先使用它。

三个场景任选：

```bash
# ① 最小冒烟测试（30 帧，主动雷达+光学）
python examples\demo_mock.py configs\scene_tianjin_5km_smoke.yaml

# ② 全模态演示（主动+被动3站+光学+声学+融合，60 帧）
python examples\demo_mock.py configs\scene_beijing_10km_multimodal.yaml

# ③ 100km 大规模编队（3 目标）
python examples\demo_mock.py configs\scene_weihai_100km_swarm.yaml
```

跑完看 `output\<场景名>\0\` 目录，就是全部产出。
核心链路只需要 `numpy` + `PyYAML`，离线也能跑（UE 只用于光学真实画面）。

### 方式三：配置界面（老师要的那个）
```bash
python gui\app.py          # 浏览器打开 http://127.0.0.1:8001
```
表单配三要素 → 实时预览 simStart JSON → 字段自检 → 保存 configs/*.yaml → 一键跑仿真。

### 连 UE（让目标真的飞起来）
```bash
# 1) 把场景写进 AirSim 配置（自动备份原文件）
python examples\demo_scene_to_airsim.py configs\scene_beijing_10km_multimodal.yaml

# 2) 打开 UE 工程并点 Play，然后：
python -m airsim_bridge.drive_targets --list
python -m airsim_bridge.drive_targets --scene configs\scene_beijing_10km_multimodal.yaml
```
`drive_targets` 会：驱动各目标按航迹飞 → 从 UE 读回真值落盘 → 用真值跑雷达/被动/声学模型出接口消息。
不带 UE 也能验证：加 `--dry-run`。

---

## 1. 目录结构

```
sim_gen/
├─ simgen/                    核心库
│   ├─ geo.py                 经纬高 <-> ENU/NED（一切数据的地基）
│   ├─ clock.py               统一时间戳（17位 / Unix秒 / 14位紧凑串）
│   ├─ scene.py               场景模型（地理信息 + 传感器 + 目标）
│   ├─ trajectory.py          航点 -> 动力学平滑航迹
│   ├─ sensors/               四大模态实现
│   │   ├─ base.py            传感器基类（探测判定/发现概率/加噪）
│   │   ├─ active_radar.py    AA01 主动雷达
│   │   ├─ passive_radar.py   AA02 被动雷达（多站交叉定位）
│   │   ├─ optical.py         AA03 光学（几何投影到像素）
│   │   └─ acoustic.py        AA04 声学（声阵列测向+定位）
│   ├─ messages.py            接口 JSON（simStart / AA00~AA05 / MQTT / 上传）
│   ├─ validator.py           接口字段自检
│   ├─ generator.py           仿真主引擎
│   ├─ bus.py                 MQTT / 本地自闭环总线
│   ├─ recorder.py            结果落盘（JSONL + CSV + 特征图）
│   └─ imgio.py               手写 PNG（零重依赖出特征图）
├─ gui/app.py                 ★ 场景配置界面（零依赖，浏览器里配场景）
├─ configs/                   场景配置（YAML）
├─ examples/                  可运行示例
├─ airsim_bridge/             UE / AirSim 桥接
│   ├─ build_settings.py      场景 -> settings.json
│   ├─ drive_targets.py       ★ 驱动 UE 目标按航迹飞 + 从 UE 读真值
│   └─ optical_capture.py     ★ 从 UE 取真实相机画面（RGB/深度/红外/分割）
├─ docs/                      文档（手把手教程 / 实施手册 / 命令速查卡）
├─ scripts/                   双击就能用的 bat + 环境自检
├─ .venv/                     本机 Python 虚拟环境（不上传 GitHub）
└─ output/                    运行时数据产出（不上传 GitHub）
```

---

## 2. 产出物长什么样

跑完 `demo_mock.py` 后：

```
output/<场景名>/0/
├─ simStart.json                        仿真创建消息（场景/传感器/目标/航迹）
├─ all_messages.jsonl                   所有 MQTT 消息（回放用）
├─ messages/
│   ├─ AA01_1.jsonl                     主动雷达逐帧消息
│   ├─ AA02_2.jsonl                     被动雷达逐帧消息（每目标一条，含多站PDW）
│   ├─ AA03_7.jsonl                     光学逐帧消息（含像素框元数据）
│   ├─ AA04_0.jsonl                     声学逐帧消息
│   └─ AA00_fusion.jsonl                融合结果（自测口径）
├─ truth/truth_track.csv                真值航迹（经纬高 + 东北天速度）
├─ tracks/
│   ├─ AA01_1_t1.csv                    主动雷达对目标1的定位航迹
│   ├─ AA02_2_t1.csv                    被动雷达定位航迹（含 PDW 列）
│   ├─ AA03_7_t1.csv                    光学航迹（像素坐标 + 成像尺寸）
│   └─ AA04_0_t1.csv                    声学航迹
├─ features/                            中间特征图
│   ├─ AA01_1/*_RD.jpg.png              距离-多普勒图
│   ├─ AA02_2/*_时频图.png              时频图（LFM 斜线）
│   ├─ AA03_7/depth.png, edge.png       深度图 / 边缘图
│   └─ AA04_0/*_梅尔图.png              梅尔谱
└─ logs/validate_report.json            接口字段自检报告
```

**每次生成后一定看 `logs/validate_report.json`**，`failed` 必须为 0 才是"接口没问题"。

---

## 3. 场景怎么配（老师要求的"场景可配置"）

场景三要素：**地理信息 + 传感器 + 目标**，全部写在 YAML 里。

```yaml
scene:
  projectname: "beijing_10km_multimodal"
  center: [116.397, 39.909, 50.0]   # UE OriginGeopoint，必须与 AirSim 一致！
  area_km: 10.0                     # 场景范围（二期加载白模/卫星图用）
  start_time: "20261014090000000"   # 17位时间戳
  duration_s: 60
  step_ms: 1000
targets:
  - id: 1
    model: "DJI_M300"               # 型号
    class_cn: "无人机"               # 类型
    rcs_m2: 0.05                    # 雷达截面积
    speed_mps: 25.0
    waypoints:                      # 航点（经纬高），代码会自动平滑
      - [116.415, 39.905, 350.0]
      - [116.415, 39.923, 350.0]
sensors:
  - id: "1"
    kind: active_radar
    position: [116.397, 39.909, 60.0]
    range_km: 10.0
    alt_sigma_scale: 3.5            # 高度误差放大（老师明确要求）
```

支持的目标类型字段见 `simgen/scene.py::TargetSpec`；传感器见 `SensorSpec`。

---

## 4. 四大模态：模型 + 用法

### 4.1 AA01 主动雷达 —— 真值 + 噪声

**模型**：站址已知 → 测 距离/方位/俯仰 → 重组经纬高。RCS 带 Swerling 类起伏，高度方向误差按
`alt_sigma_scale` 放大。

```python
from simgen.scene import Scene
from simgen.sensors.base import make_sensor

scene = Scene.load("configs/scene_beijing_10km_multimodal.yaml")
frame = scene.frame()
spec  = scene.sensors_of("active_radar")[0]
radar = make_sensor(spec, frame)

# 单帧扫描：输入目标真值状态，输出成功探测列表（含漏检）
states = eng.states_at(t=10.0)          # {id: TargetState}
dets   = radar.scan(list(states.values()), rng)
dets  += radar.false_alarms(rng)        # 虚警（鬼目标）
```

**接口输出**（AA01）：`rcs` / `location[lon,lat,alt]` / `id` / `class` / `speed[ve,vn,vu]`

**调参重点**：`sigma_az/el_deg`、`sigma_range_m`、`alt_sigma_scale`、`pd_max/pd_min`、`pfa`、`update_hz`

### 4.2 AA02 被动雷达 —— 测向 + 多站交叉定位

**模型**：单站只测 DOA，**不能定位**；≥2 站（工程常用 3 站）联合最小二乘交叉定位。
输出 PDW 信号描述字。

```python
from simgen.sensors.passive_radar import build_net_message

# 每个接收站各自出 PDW，再聚合定位
station_measures = []
for rx in scene.sensors_of("passive_radar"):
    for d in rx.scan([st], rng):
        station_measures.append(rx._measure(st, d, rng))
msg = build_net_message(scene.projectname, "0", epoch, st, station_measures, frame)
```

**接口输出**（AA02）：`signal_info[]`（每站一条：`pw/pa/rf/prf/doa/inner_mod/inter_mod/target_class`）
+ `target_info[]`（`location[lon,lat]` 二维）

**调参重点**：`sigma_az_deg`（测向精度，决定定位误差）、被动站几何布局（不要共线！）

### 4.3 AA03 光学 —— 真几何投影

**模型**：相机位姿（站址 + 光轴）→ 目标 ENU → 相机坐标系 → 透视投影到像素 → 像素噪声。
视场（FOV）与**最小成像像素**双重门限决定能否探测——目标太小就看不见（物理正确）。

```python
from simgen.sensors.optical import OpticalSensor

cam = OpticalSensor(spec, frame)          # spec.auto_track=True 时云台自动跟踪
proj = cam.project(target_enu, az, el)    # -> x_px, y_px, yaw, pitch, f_px
m = cam.measure_one(st, az, el, rng)      # -> 接口条目（含 bbox/width_px/range_m/prob）
```

**接口输出**（AA03）：`location[x_px,y_px]` / `direction[pitch,yaw]` / `id` / `class`
+ 扩展元数据 `bbox`、`width_px`、`height_px`、`range_m`、`prob`（老师要求带相机元数据）

**调参重点**：`hfov_deg`（视场）、`focal_mm`、`min_px`（最小成像像素）
> 提示：小目标（0.3m 无人机）在 1.5km 外、20°视场下只有 0.4 像素——**物理上就看不见**。
> 想让它可见：缩窄视场 / 拉长焦距 / 靠近目标。这正是"配置"要解决的问题。

### 4.4 AA04 声学 —— 声压衰减 + 阵列测向

**模型**：`SPL_rx = SPL_src - 20log10(r) - 大气吸收 + 阵列增益`，由信噪比给发现概率；
测向得俯仰/偏航；定位精度远低于雷达（噪声大一个量级）。

```python
ac = AcousticSensor(spec, frame)
snr = ac.snr_db(spl_src_db=72.0, rng_m=1500.0)   # 接收信噪比
pd  = ac.pd_of(st)                               # 该目标当前发现概率
m   = ac.measure_one(st, rng)
```

**接口输出**（AA04）：`location[lon,lat,alt]` / `direction[pitch,yaw]` / `id` / `class`

**调参重点**：`array_gain_db`、`noise_floor_db`、`sigma_az_deg`、目标 `acoustic.spl_db`

### 4.5 AA00 / AA05 融合

真值口径的融合结果（真正融合由拓尔思做），字段含 `speed`、`acceleration`、`threat_value`、
`threat_grade`、`function`。注意：**文档里 AA00 与 AA05 都指"多源融合"**，
`build_fusion(..., sensor_type="AA00")` 可切换，联调前务必和对方确认用哪个。

---

## 5. 接口与联调

### 5.1 MQTT 主题（8.14 文档）

| Topic | 方向 | 内容 |
|---|---|---|
| 70001 | 仿真推演 → 算法平台 | `simStart` 仿真创建 |
| 70002 | 数据整编 → 算法平台 | 待识别数据 |
| 70003 | 算法平台 → 数据整编/可视化 | 识别结果（AA01~AA05） |
| 70004 | 仿真推演 → 算法平台 | 仿真结束 |

```bash
# 自闭环（不需要 broker，推荐日常用）
python examples\demo_mqtt_loopback.py configs\scene_tianjin_5km_smoke.yaml

# 真发 MQTT（需 pip install paho-mqtt）
python examples\demo_mqtt_loopback.py configs\xxx.yaml --mode mqtt --host 10.0.0.5 --port 1883
```

### 5.2 结果文件上传

```python
from simgen.messages import upload_file, UPLOAD_API, CATALOG_ID

# catalogId: 242主动 / 243被动 / 244光学 / 245声学 / 246融合
resp = upload_file(UPLOAD_API, r"features\AA01_1\xxx_RD.png", "active_radar", app_id="sim_gen")
```

### 5.3 场景一键落 UE

```bash
python examples\demo_scene_to_airsim.py configs\scene_beijing_10km_multimodal.yaml --dry-run   # 先看
python examples\demo_scene_to_airsim.py configs\scene_beijing_10km_multimodal.yaml            # 真写
```
会写 `~/Documents/AirSim/settings.json`（并自动备份原文件到 `.bak`）+ `bridge_meta.json`。
> ⚠️ `OriginGeopoint` 必须等于场景 `center`，否则 NED ↔ 经纬高 全错。

### 5.4 接 UE 采光学数据

```bash
python -m airsim_bridge.optical_capture --scene configs\scene_beijing_10km_multimodal.yaml --seconds 20
```
需要 `cosysairsim`（或 `airsim`）+ `opencv-python`。它会：
- 固定地面相机位姿（修掉你 test.py 里"相机跟着无人机跑"的问题）
- 每帧出 可见光 / 深度 / 红外 / 分割 四张图
- 用 Detection API 拿目标框（拿不到则退化为几何投影）
- 直接产出符合 AA03 的接口消息 + 每帧 `metadata.json`

---

## 6. 常用代码片段

```python
# 坐标转换（最常用，务必用这套，别自己写近似）
from simgen.geo import LocalFrame
frame = LocalFrame(116.397, 39.909, 50.0)
ned = frame.geodetic_to_ned(116.415, 39.905, 350.0)   # -> [x北, y东, z地]
lon, lat, alt = frame.ned_to_geodetic(*ned)

# 航迹：航点 -> 平滑曲线（限速限加速度）
from simgen.trajectory import build_trajectory
traj = build_trajectory(waypoints, frame, duration_s=60, step_ms=1000, speed_mps=25.0)
st = traj.state_at(12.5)   # 12.5 秒时的位置/速度/加速度/朝向

# 接口自检
from simgen.validator import validate_message
ok, errs = validate_message(msg)
```

---

## 7. 已知待确认项（下次联调时逐条敲定）

1. **AA01 的 `speed` 单位**：拓尔思示例数值为 6e5 量级，疑似 **mm/s**；本库默认 **m/s**。
2. **AA01 的 `id` 类型**：示例是字符串 `"01"`，AA02/AA03/AA04 是整数。
3. **多源融合用 AA00 还是 AA05**（两份文档写法不一致）。
4. **光学 `location` 是像素中心还是左上角**（本库按中心，附带宽高）。
5. **光学扩展字段**（`bbox/width_px/range_m/prob`）是否保留。
6. **`time` 字段格式**：Unix 秒（拓尔思示例）还是 14 位紧凑串（AA00 示例）。
7. **被动雷达是否固定 3 站**，以及 `sensor_id` 编号规则。
8. **RTSP 流的实现方式**（UE MediaOutput / PixelStreaming）与地址分配。

---

## 8. 一键脚本

```bash
scripts\run_all_demos.bat        # 依次跑通三个场景
```

---

## 9. 与 UE 侧的分工（重要）

| 事项 | 谁做 |
|---|---|
| 场景配置（三要素）、航迹平滑 | 本库 |
| 雷达/被动/声学数据（真值+加噪） | 本库（纯 Python，不用 UE） |
| 光学几何投影、像素框、元数据 | 本库 + AirSim（取真实画面） |
| 白模/卫星图/DEM/NeRF（二期） | UE 侧 |
| 多模态融合与可视化 | 泽汉 / 拓尔思 |
| 接口字段最终口径 | 三方当面确认，见第 7 节 |
