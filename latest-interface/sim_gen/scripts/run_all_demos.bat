@echo off
setlocal
cd /d "%~dp0.."

set "PYTHON_EXE="
if exist ".venv\Scripts\python.exe" set "PYTHON_EXE=.venv\Scripts\python.exe"
if not defined PYTHON_EXE (
  where python >nul 2>nul
  if not errorlevel 1 set "PYTHON_EXE=python"
)
if not defined PYTHON_EXE (
  echo [ERROR] Python was not found.
  exit /b 1
)

echo ============ [1/3] Tianjin 5 km smoke test ============
"%PYTHON_EXE%" examples\demo_mock.py configs\scene_tianjin_5km_smoke.yaml
if errorlevel 1 exit /b %ERRORLEVEL%

echo ============ [2/3] Beijing 10 km multimodal ============
"%PYTHON_EXE%" examples\demo_mock.py configs\scene_beijing_10km_multimodal.yaml
if errorlevel 1 exit /b %ERRORLEVEL%

echo ============ [3/3] Weihai 100 km swarm ============
"%PYTHON_EXE%" examples\demo_mock.py configs\scene_weihai_100km_swarm.yaml
if errorlevel 1 exit /b %ERRORLEVEL%

echo ============ AirSim settings preview ============
"%PYTHON_EXE%" examples\demo_scene_to_airsim.py configs\scene_beijing_10km_multimodal.yaml --dry-run
if errorlevel 1 exit /b %ERRORLEVEL%

echo All demos completed. Results are under output\.
endlocal
