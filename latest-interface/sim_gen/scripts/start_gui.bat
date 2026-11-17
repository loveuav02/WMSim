@echo off
setlocal
cd /d "%~dp0.."

set "SIMGEN_GUI_PORT=8001"
set "SYSTEM_URL=http://127.0.0.1:%SIMGEN_GUI_PORT%/portal"

rem If the service is already running, only open the system page.
powershell -NoProfile -Command "$client=New-Object Net.Sockets.TcpClient; try{$client.Connect('127.0.0.1',%SIMGEN_GUI_PORT%); exit 0}catch{exit 1}finally{$client.Dispose()}" >nul 2>nul
if not errorlevel 1 (
  echo The system is already running. Opening it now...
  start "" "%SYSTEM_URL%"
  exit /b 0
)

set "PYTHON_EXE="
if exist ".venv\Scripts\python.exe" set "PYTHON_EXE=.venv\Scripts\python.exe"
if not defined PYTHON_EXE (
  where python >nul 2>nul
  if not errorlevel 1 set "PYTHON_EXE=python"
)

if not defined PYTHON_EXE (
  echo.
  echo [ERROR] Python was not found.
  echo Install Python 3.10 or later, or run scripts\setup_env.bat first.
  echo.
  pause
  exit /b 1
)

echo ================================================================
echo   Low-altitude Multimodal Detection System
echo ================================================================
echo   Starting the service. The page will open automatically:
echo   %SYSTEM_URL%
echo.
echo   Keep this window open while using the system.
echo ================================================================
echo.

"%PYTHON_EXE%" gui\app.py
set "EXIT_CODE=%ERRORLEVEL%"

if not "%EXIT_CODE%"=="0" (
  echo.
  echo [ERROR] The service exited with code %EXIT_CODE%.
  pause
)
exit /b %EXIT_CODE%
