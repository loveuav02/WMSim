# -*- coding: utf-8 -*-
"""
check_env.py —— 环境自检（第一周先跑这个）
================================================================
一条命令告诉你：哪些装好了、哪些还没装、每个缺的东西该怎么装。

    python scripts/check_env.py
"""
from __future__ import annotations

import importlib.util
import os
import shutil
import socket
import subprocess
import sys
import json

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OK, NO, WARN, INFO = "[OK]  ", "[缺]  ", "[注意]", "[info]"
lines = []
counters = {"ok": 0, "miss": 0, "warn": 0}


def say(flag, title, detail=""):
    if flag == OK:
        counters["ok"] += 1
    elif flag == NO:
        counters["miss"] += 1
    elif flag == WARN:
        counters["warn"] += 1
    lines.append(f"{flag} {title}" + (f"\n        {detail}" if detail else ""))


def has(mod: str) -> bool:
    try:
        return importlib.util.find_spec(mod) is not None
    except Exception:
        return False


def where(exe: str) -> str:
    return shutil.which(exe) or ""


def port_busy(port: int) -> bool:
    s = socket.socket()
    s.settimeout(0.4)
    try:
        return s.connect_ex(("127.0.0.1", port)) == 0
    finally:
        s.close()


def section(t):
    lines.append("")
    lines.append("─" * 62)
    lines.append(t)
    lines.append("─" * 62)


# ============================================================ 1. Python
section("① Python 与依赖")
v = sys.version_info
if v >= (3, 9):
    say(OK, f"Python {v.major}.{v.minor}.{v.micro}  ({sys.executable})")
else:
    say(NO, f"Python 版本过低 {v.major}.{v.minor}，需要 >= 3.9")

CORE = [("numpy", "pip install numpy", True),
        ("yaml", "pip install PyYAML", True)]
OPT = [("paho.mqtt.client", "pip install paho-mqtt          # MQTT 收发（联调必需）", False),
       ("scipy", "pip install scipy               # 航迹样条平滑（可选，已有自研实现）", False),
       ("cv2", "pip install opencv-python        # 图像/视频处理、RTSP 推流（任务二光学要用）", False),
       ("matplotlib", "pip install matplotlib          # 画图（可选）", False),
       ("cosysairsim", "pip install cosysairsim         # ★ 接 UE 取光学画面必需", False),
       ("airsim", "（备选）pip install airsim       # 用官方版就装这个，别和 cosysairsim 同时装", False),
       ("flask", "pip install flask               # 只在你想换更漂亮的配置界面时才需要", False)]

for m, hint, must in CORE:
    if has(m):
        say(OK, f"核心依赖 {m}")
    else:
        say(NO, f"核心依赖 {m} 未安装", hint)
for m, hint, _ in OPT:
    say(OK if has(m) else INFO, f"{m}", "" if has(m) else hint)

# ============================================================ 2. UE
section("② Unreal Engine 与 test1 工程")
ue_roots = [r"F:\UE", r"D:\UE", r"C:\Program Files\Epic Games", r"F:\Epic Games"]
found_ue = []
for r in ue_roots:
    if os.path.isdir(r):
        for d in os.listdir(r):
            p = os.path.join(r, d)
            if os.path.isdir(p) and (d.upper().startswith("UE") or "UE_5" in d.upper() or "UE_4" in d.upper()):
                if os.path.exists(os.path.join(p, "Engine")) or "UE" in d.upper():
                    found_ue.append(p)
if found_ue:
    say(OK, "找到 Unreal Engine", "  |  ".join(found_ue[:4]))
else:
    say(WARN, "没在常见路径找到 UE", "若已装，忽略即可；参考: F:\\UE\\...")

uproject = os.path.join(ROOT, "..", "UE_projects", "test1", "test1.uproject")
uproject = os.path.normpath(uproject)
if os.path.isfile(uproject):
    try:
        with open(uproject, "r", encoding="utf-8", errors="replace") as f:
            import re
            txt = f.read()
        eng = re.search(r'"EngineAssociation"\s*:\s*"([^"]*)"', txt)
        plug = re.findall(r'"Name"\s*:\s*"([^"]*)"', txt)
        say(OK, f"UE 工程 test1 已存在（EngineAssociation={eng.group(1) if eng else '?'}）",
            f"启用插件: {', '.join(plug) if plug else '（无）'}")
        if not any("AirSim" in p for p in plug):
            say(WARN, "test1 没启用 AirSim 插件", "编辑器 → 编辑 → 插件 → 搜 AirSim → 勾选 → 重启")
        else:
            say(OK, "test1 已启用 AirSim 插件")
    except Exception as e:
        say(WARN, "test1.uproject 读取失败", str(e))
else:
    say(WARN, f"未找到 {uproject}", "UE 工程路径若不同，忽略")

# ============================================================ 3. AirSim settings
section("③ AirSim 配置（任务一地基，重点看）")
cands = [os.path.expanduser(r"~\Documents\AirSim\settings.json"),
         os.path.expanduser(r"~\OneDrive\Documents\AirSim\settings.json")]
found = [c for c in cands if os.path.isfile(c)]
if not found:
    say(NO, "没有 AirSim settings.json", "先跑一次 UE 场景（Play）会自动生成默认文件；"
                                        "或执行：python examples\\demo_scene_to_airsim.py configs\\<场景>.yaml")
else:
    for p in found:
        try:
            with open(p, "r", encoding="utf-8") as f:
                cfg = json.load(f)
            vehicles = list((cfg.get("Vehicles") or {}).keys())
            og = cfg.get("OriginGeopoint") or {}
            if og.get("Latitude"):
                say(OK, f"settings.json 已设原点 OriginGeopoint", f"{p}\n"
                        f"        {og.get('Latitude')}, {og.get('Longitude')}, {og.get('Altitude')}")
            else:
                say(NO, "OriginGeopoint 是空的（最重要的一步！）",
                    f"{p}\n        没有原点，AirSim 输出的 NED 无法换算成经纬高，"
                    f"下游全部对不上\n        修法：python examples\\demo_scene_to_airsim.py configs\\scene_beijing_10km_multimodal.yaml")
            say(OK if len(vehicles) else WARN,
                f"载具数量 {len(vehicles)} 个：{', '.join(vehicles) if vehicles else '（无）'}",
                "要飞 N 个目标就配 N 个 vehicle；你现在的还是默认 1 个")
            cams = cfg.get("ExternalCameras") or {}
            if cams:
                say(OK, f"ExternalCameras {len(cams)} 路（地面固定相机，推荐用法）")
            else:
                say(INFO, "没配 ExternalCameras（地面固定相机）",
                     "现在你的 test.py 是把相机挂在无人机上，会跟着跑；"
                     "地面视角应按 README 用 ExternalCameras 或在 UE 里摆 Actor")
        except Exception as e:
            say(WARN, f"{p} 解析失败", str(e))

# ============================================================ 4. 外部工具
section("④ 外部工具（联调/推流要用）")
for exe, why, hint in [
    ("git", "拉取/管理代码", "https://git-scm.com/download/win"),
    ("ffmpeg", "★ 把图像序列推成 RTSP 流（任务二光学）", "https://www.gyan.dev/ffmpeg/builds/ 下 release-full，解压后把 bin 加进 PATH"),
    ("mosquitto", "本地 MQTT broker（联调）", "https://mosquitto.org/download/ 装完把 mosquitto.exe 加进 PATH"),
    ("mediamtx", "RTSP 服务器（ffmpeg 推流的接收端）", "https://github.com/bluenviron/mediamtx/releases 下 windows_amd64.zip"),
    ("python", "（PATH 里要有 python）", ""),
]:
    p = where(exe)
    say(OK if p else INFO, f"{exe}：{p or '未检测到'}", "" if p else hint)

# ============================================================ 5. 端口/连通性
section("⑤ 端口与网络")
if port_busy(1883):
    say(OK, "本机 1883 端口在监听 —— MQTT broker 已就绪")
else:
    say(INFO, "本机 1883 无服务（broker 未启动）",
         "启动 mosquitto：mosquitto -c mosquitto.conf  或者用 EMQX；\n"
         "        日常开发也可以先用自闭环模式（不需要 broker）：\n"
         "        python examples\\demo_mqtt_loopback.py configs\\scene_tianjin_5km_smoke.yaml")
say(OK if port_busy(8000) else INFO, "配置界面 8000 端口" + ("（已在运行）" if port_busy(8000) else "（空闲，可用）"))

# ============================================================ 6. GPU / 磁盘
section("⑥ 算力与磁盘")
if where("nvidia-smi"):
    try:
        r = subprocess.run(["nvidia-smi", "--query-gpu=name,memory.total,driver_version",
                            "--format=csv,noheader"], capture_output=True, text=True, timeout=20)
        say(OK, "GPU", r.stdout.strip() or "（无输出）")
    except Exception:
        say(WARN, "nvidia-smi 存在但执行失败")
else:
    say(INFO, "无 NVIDIA GPU（不影响本子系统，仿真本身是纯 Python）")

try:
    import ctypes
    free = ctypes.c_ulonglong(0)
    ctypes.windll.kernel32.GetDiskFreeSpaceExW(ctypes.c_wchar_p("F:\\"), None, None, ctypes.pointer(free))
    gb = free.value / 1024 ** 3
    say(OK if gb > 20 else WARN, f"F 盘剩余空间 {gb:.1f} GB",
        "UE 场景 + 白模 + 数据集很吃空间，建议留 50GB 以上" if gb < 50 else "")
except Exception:
    pass

# ============================================================ 汇总
section("汇总")
lines.append(f"  已就绪 {counters['ok']} 项   缺失 {counters['miss']} 项   注意 {counters['warn']} 项")
if counters["miss"]:
    lines.append("")
    lines.append("  ★ 有缺失项，按上面每行的提示处理；带 ★ 的是必装的。")
else:
    lines.append("  基础环境没问题，可以开始跑 examples/demo_mock.py 了。")

print("\n".join(lines))
print()
