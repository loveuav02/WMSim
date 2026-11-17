@echo off
chcp 936 >nul
title UE test1 编辑器 - 北京卫星图
echo ================================================
echo   正在打开 UE 编辑器 (CesiumBeijing 地图)
echo   首次打开需要编译着色器, 可能要 3-10 分钟
echo   打开后: 在左侧 Outliner 找 Viewpoint_Beijing
echo           右键 - Pilot 即可自由飞行
echo ================================================
start "" "F:\UE\UE_5.8\Engine\Binaries\Win64\UnrealEditor.exe" "F:\UE_projects\test1\test1.uproject"
echo 已发起启动, 请稍候...
pause
