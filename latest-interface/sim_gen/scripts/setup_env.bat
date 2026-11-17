@echo off
chcp 936 >nul
setlocal enabledelayedexpansion
cd /d "%~dp0.."

echo ================================================================
echo   场景仿真与数据生成子系统  -  一键环境搭建
echo   （只需要跑一次，之后不用再跑）
echo ================================================================
echo.

rem ---- 自动找 Python ----
set "PYEXE="
where python >nul 2>nul && set "PYEXE=python"
if not defined PYEXE ( where py >nul 2>nul && set "PYEXE=py" )
if not defined PYEXE ( if exist "C:\Python312\python.exe" set "PYEXE=C:\Python312\python.exe" )
if not defined PYEXE ( if exist "C:\Python311\python.exe" set "PYEXE=C:\Python311\python.exe" )
if not defined PYEXE ( if exist "D:\conda\python.exe" set "PYEXE=D:\conda\python.exe" )

if not defined PYEXE (
  echo [错误] 这台电脑上没找到 Python。
  echo        请先装 Python 3.10 以上版本: https://www.python.org/downloads/
  echo        安装时务必勾选 "Add python.exe to PATH"
  echo.
  pause
  exit /b 1
)

echo 使用 Python: %PYEXE%
%PYEXE% --version
echo.

if not exist ".venv\Scripts\python.exe" (
  echo [1/4] 创建独立虚拟环境 .venv ...
  %PYEXE% -m venv .venv
  if errorlevel 1 (
     echo [错误] 创建虚拟环境失败。把上面的报错发给我。
     pause
     exit /b 1
  )
) else (
  echo [1/4] 虚拟环境已存在，跳过
)

set "PY=.venv\Scripts\python.exe"

echo.
echo [2/4] 升级 pip ...
"%PY%" -m pip install --upgrade pip -i https://pypi.tuna.tsinghua.edu.cn/simple -q

echo.
echo [3/4] 安装核心依赖 + MySQL 驱动（清华镜像，通常 1-2 分钟）...
"%PY%" -m pip install numpy PyYAML PyMySQL cryptography -i https://pypi.tuna.tsinghua.edu.cn/simple
if errorlevel 1 echo [警告] 核心依赖安装失败，稍后可以重跑这个脚本。

echo.
echo      可选依赖: MQTT / 图像处理 / 航迹平滑 ...
"%PY%" -m pip install paho-mqtt opencv-python scipy -i https://pypi.tuna.tsinghua.edu.cn/simple

echo.
echo      可选依赖: 接 UE 取光学画面（装了 UE 才需要）...
"%PY%" -m pip install cosysairsim -i https://pypi.tuna.tsinghua.edu.cn/simple
echo      （这项失败不影响其他功能）

echo.
echo [4/4] 环境自检 ...
echo.
"%PY%" scripts\check_env.py

echo.
echo ================================================================
echo   完成！以后你可以直接双击：
echo     scripts\start_gui.bat        打开配置界面
echo     scripts\run_simulation.bat   跑一次仿真
echo ================================================================
pause
