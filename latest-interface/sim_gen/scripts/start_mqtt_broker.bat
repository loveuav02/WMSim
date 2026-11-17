@echo off
chcp 936 >nul
rem ================================================================
rem  本地 MQTT broker 一键启动（需要先装 mosquitto）
rem  下载: https://mosquitto.org/download/
rem  装完确认 mosquitto.exe 在 PATH 里，或改下面这行写成绝对路径
rem ================================================================
set MOSQ=mosquitto

if not exist "%~dp0..\output"      mkdir "%~dp0..\output"
if not exist "%~dp0..\output\mqtt" mkdir "%~dp0..\output\mqtt"

echo ================================================================
echo   MQTT Broker  (监听 0.0.0.0:1883，允许匿名 —— 局域网内联调用)
echo ================================================================
echo   本机连:  127.0.0.1:1883
for /f "tokens=2 delims=:" %%a in ('ipconfig ^| findstr /c:"IPv4"') do echo   局域网连:%%a:1883
echo.
echo   三个同学各连一台就用其中一个人机器的 IP。
echo   停掉直接关窗口 / Ctrl+C。
echo ================================================================
%MOSQ% -p 1883 -v
pause
