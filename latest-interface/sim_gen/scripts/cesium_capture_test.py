# 连接 test1 (Cesium 北京)，高空俯拍验证卫星影像
import time
import cosysairsim as airsim
import numpy as np
import cv2

c = airsim.MultirotorClient()
c.confirmConnection()
print("已连接, 载具:", c.listVehicles())

# 把 UAV1 放到原点上方 3000m（NED z 为负=向上）
alt = 3000.0
c.simSetVehiclePose(
    airsim.Pose(airsim.Vector3r(0, 0, -alt), airsim.euler_to_quaternion(0, 0, 0)),
    True, "UAV1")
time.sleep(1.0)

# 相机两个俯角方向都拍（pitch 符号之前未定论）
for tag, pitch in (("downP", -1.5), ("downN", 1.5)):
    c.simSetCameraPose("0", airsim.Pose(airsim.Vector3r(0, 0, 0),
                        airsim.euler_to_quaternion(0, pitch, 0)), "UAV1")
    time.sleep(2.0)  # 等 Cesium 流式加载
    raw = c.simGetImage("0", 0, "UAV1")
    img = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_COLOR)
    p = r"F:\sim_gen\output\cesium_%s.png" % tag
    cv2.imwrite(p, img)
    print(tag, "亮度", round(img.mean(), 1), "->", p)

# 平视一张（地平线方向应有影像和天空分界）
c.simSetCameraPose("0", airsim.Pose(airsim.Vector3r(0, 0, 0),
                   airsim.euler_to_quaternion(0, 0, 0)), "UAV1")
time.sleep(2.0)
raw = c.simGetImage("0", 0, "UAV1")
img = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_COLOR)
cv2.imwrite(r"F:\sim_gen\output\cesium_level.png", img)
print("level 亮度", round(img.mean(), 1))
