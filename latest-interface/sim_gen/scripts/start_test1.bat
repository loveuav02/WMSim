@echo off
chcp 936 >nul
title UE test1 - Cesium Beijing (AirSim)
echo ================================================
echo   启动 test1 工程 (Cesium 北京卫星图 + AirSim)
echo   首次启动需加载地形与卫星影像, 请耐心等待 1-3 分钟
echo ================================================
start "" "F:\UE\UE_5.8\Engine\Binaries\Win64\UnrealEditor.exe" "F:\UE_projects\test1\test1.uproject" -game -windowed -ResX=1280 -ResY=720 -nosound -log
echo 已发起启动, AirSim 接口端口 41451
pause
