@echo off
chcp 936 >nul
cd /d "%~dp0.."
setlocal enabledelayedexpansion

set "PY="
if exist ".venv\Scripts\python.exe" set "PY=.venv\Scripts\python.exe"
if not defined PY ( where python >nul 2>nul && set "PY=python" )
if not defined PY ( where py >nul 2>nul && set "PY=py" )
if not defined PY ( if exist "C:\Python312\python.exe" set "PY=C:\Python312\python.exe" )

"%PY%" -c "import numpy, yaml" >nul 2>nul
if errorlevel 1 (
  echo [错误] 当前 Python 缺 numpy / PyYAML，请先双击 scripts\setup_env.bat
  pause
  exit /b 1
)

rem ---- 带参数时直接跑（run_simulation.bat 1），不带参数时弹菜单 ----
set "CH=%~1"
set "QUIET=1"
if not defined CH (
  set "QUIET="
  echo ================================================================
  echo   跑一次场景仿真（不需要 UE，纯 Python，几秒钟出结果）
  echo ================================================================
  echo.
  echo 请选择要跑的场景（输入数字后回车）：
  echo.
  echo   1  天津 5km 冒烟测试      （最快，30 秒数据，推荐第一次用这个）
  echo   2  北京 10km 全模态       （主动+被动3站+光学+声学，60 秒）
  echo   3  威海 100km 三机编队    （大范围，100 秒）
  echo   4  自己配的场景（从 configs 目录里选）
  echo.
  set /p CH="请输入 1-4 然后回车: "
)

if "%CH%"=="1" set "SC=scene_tianjin_5km_smoke"
if "%CH%"=="2" set "SC=scene_beijing_10km_multimodal"
if "%CH%"=="3" set "SC=scene_weihai_100km_swarm"
if "%CH%"=="4" (
  echo.
  echo configs 目录里现有的场景：
  dir /b configs\*.yaml
  echo.
  set /p SC="请把场景名字（不含 .yaml）复制过来，回车: "
)

if not defined SC (
  echo 没选，退出。
  pause
  exit /b 0
)

if not exist "configs\%SC%.yaml" (
  echo.
  echo [错误] 找不到 configs\%SC%.yaml
  echo        现有场景：
  dir /b configs\*.yaml
  pause
  exit /b 1
)

echo ----------------------------------------------------------------
echo   正在跑：%SC%
echo ----------------------------------------------------------------
"%PY%" examples\demo_mock.py "configs\%SC%.yaml"

echo.
echo ================================================================
echo   跑完了。产出目录：output\%SC%\0\
echo   重点看两个地方：
echo     1. logs\validate_report.json  里的 failed 必须是 0
echo     2. messages\ 目录里就是各模态的接口数据
echo ================================================================

if defined QUIET exit /b 0

echo.
echo 按任意键用文件资源管理器打开产出目录...
pause >nul
explorer "output\%SC%\0"
