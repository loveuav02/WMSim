# -*- coding: utf-8 -*-
"""
demo_custom_scene.py —— 用代码搭场景（配置界面/批量生成的基础）
================================================================
场景既可以写 YAML，也可以用代码拼。老师在会上说"配置界面可以用AI写"，
那界面背后其实就是这一套：勾选传感器、拖几个航点 -> 构造 Scene -> 跑数据。

本脚本演示三件事：
  1. 代码构造一个多传感器/多目标场景
  2. 用 make_ring_waypoints / make_line_waypoints 快速造航迹
  3. 直接跑出数据（不落盘也行）

用法：
    python examples/demo_custom_scene.py
"""

from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from simgen.generator import SimEngine                          # noqa: E402
from simgen.scene import (AcousticSpec, EmitterSpec, OpticalSpec,  # noqa: E402
                          Scene, SensorSpec, TargetSpec, ThreatSpec,
                          make_line_waypoints, make_ring_waypoints)

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def build_demo_scene() -> Scene:
    lon0, lat0, alt0 = 121.470, 31.230, 20.0     # 上海
    scene = Scene(
        projectname="shanghai_custom_demo", batch="0", name="上海",
        center=[lon0, lat0, alt0], area_km=20.0,
        start_time="20261014110000000", duration_s=40, step_ms=1000,
        map_provider="amap",
    )

    # ---- 目标：编队3架无人机（环形巡逻）+ 1架直升机（直线穿插） ----
    ring = make_ring_waypoints(lon0, lat0, 400.0, radius_km=4.0, n=6)
    for i in range(3):
        scene.targets.append(TargetSpec(
            id=i + 1, name=f"无人机-{i+1}", model="DJI_M350", class_cn="无人机",
            team=1, rcs_m2=0.12 * (1 + 0.1 * i), speed_mps=18.0, max_accel=3.0,
            start_offset_s=2.0 * i,
            emitter=EmitterSpec(rf_ghz=5.8, pw_us=9.0, prf_hz=1200.0, pa_db=38.0),
            acoustic=AcousticSpec(spl_db=70.0, spectrum_peak_hz=140.0),
            optical=OpticalSpec(size_m=[1.4, 1.4, 0.5]),
            threat=ThreatSpec(value=0.35, grade="低威胁", function="侦察"),
            waypoints=[list(map(float, p)) for p in
                       (ring if i == 0 else
                        [[p[0] + 0.002 * i, p[1] + 0.002 * i, p[2]] for p in ring])],
        ))
    scene.targets.append(TargetSpec(
        id=10, name="直升机", model="AH64", class_cn="直升机", team=2,
        rcs_m2=8.0, speed_mps=55.0, max_accel=4.0,
        emitter=EmitterSpec(rf_ghz=9.25, pw_us=9.96, prf_hz=2000.0, pa_db=45.0),
        acoustic=AcousticSpec(spl_db=95.0, spectrum_peak_hz=60.0),
        optical=OpticalSpec(size_m=[15.0, 4.0, 4.0]),
        threat=ThreatSpec(value=0.8, grade="中威胁", function="进攻"),
        waypoints=make_line_waypoints(lon0 - 0.1, lat0 - 0.1, 260.0, az_deg=45.0,
                                      length_km=18.0, n=3),
    ))

    # ---- 传感器：四大模态各一（+被动3站） ----
    scene.sensors += [
        SensorSpec(id="1", kind="active_radar", name="20km搜索雷达",
                   position=[lon0, lat0, 40.0], range_km=20.0,
                   sigma_az_deg=0.35, sigma_el_deg=0.35, sigma_range_m=25.0,
                   alt_sigma_scale=3.5, pd_max=0.95, pd_min=0.2, update_hz=1.0),
        SensorSpec(id="2", kind="passive_radar", name="被动站-东",
                   position=[lon0 + 0.06, lat0, 35.0], range_km=25.0,
                   sigma_az_deg=1.2, pd_max=0.9, pd_min=0.15, update_hz=1.0),
        SensorSpec(id="3", kind="passive_radar", name="被动站-西北",
                   position=[lon0 - 0.05, lat0 + 0.06, 35.0], range_km=25.0,
                   sigma_az_deg=1.2, pd_max=0.9, pd_min=0.15, update_hz=1.0),
        SensorSpec(id="4", kind="passive_radar", name="被动站-南",
                   position=[lon0 - 0.02, lat0 - 0.07, 35.0], range_km=25.0,
                   sigma_az_deg=1.2, pd_max=0.9, pd_min=0.15, update_hz=1.0),
        SensorSpec(id="7", kind="optical", name="光电跟踪仪",
                   position=[lon0, lat0, 60.0], range_km=8.0, auto_track=True,
                   resolution=[1920, 1080], hfov_deg=4.0, focal_mm=300.0,
                   min_px=2.0, update_hz=2.0),
        SensorSpec(id="0", kind="acoustic", name="声阵列",
                   position=[lon0, lat0, 25.0], range_km=5.0,
                   sigma_az_deg=2.0, sigma_el_deg=2.0, update_hz=1.0),
    ]
    return scene


def main():
    scene = build_demo_scene()
    print(f"自建场景: {scene.projectname}  目标 {len(scene.targets)}  传感器 {len(scene.sensors)}")
    eng = SimEngine(scene, out_root=os.path.join(HERE, "output"), bus_kind="jsonl",
                    bus_kwargs={"path": os.path.join(HERE, "output", scene.projectname,
                                                     "all_messages.jsonl")})
    rep = eng.run()
    print(f"\n接口自检: {rep['passed']}/{rep['total']} 通过, 帧数 {rep['frames']}")


if __name__ == "__main__":
    main()
