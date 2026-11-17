# -*- coding: utf-8 -*-
"""验证 AirSim 连接：状态 + 拍图。"""
import cosysairsim as airsim
import numpy as np

print("1) 连接中...")
client = airsim.MultirotorClient()
client.confirmConnection()
print("   连接成功!")

print("2) 读取多旋翼状态...")
st = client.getMultirotorState()
p = st.kinematics_estimated.position
print("   位置=(%.1f, %.1f, %.1f) m" % (p.x_val, p.y_val, p.z_val))
print("   状态字段:", [f for f in dir(st) if not f.startswith("_")][:10])

print("3) 拍摄场景图 (Scene)...")
raw = client.simGetImage("0", 0)
if raw is None or len(raw) == 0:
    print("   相机无返回!")
else:
    import cv2
    buf = np.frombuffer(raw, dtype=np.uint8)
    img = cv2.imdecode(buf, cv2.IMREAD_COLOR)
    cv2.imwrite(r"F:\sim_gen\output\ue_first_capture.png", img)
    print("   图片尺寸 %sx%s, 已存 F:\\sim_gen\\output\\ue_first_capture.png" % (img.shape[1], img.shape[0]))

print("=== 全部通过 ===")
