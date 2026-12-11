@echo off
rem Starts the MT5 hub and opens its order page (http://127.0.0.1:8792). The hub links the page, the 64-bit
rem GoldOrderBridge.dll for MT5 and the MT5 EA (GoldOrderEA.mq5). Keep this window open while you trade.
cd /d "%~dp0"
start "" cmd /c "timeout /t 3 /nobreak >nul & start http://127.0.0.1:8792"
set "PYTHON=%~dp0..\Strategies\.venv\Scripts\python.exe"
if not exist "%PYTHON%" set "PYTHON=%~dp0..\..\Strategies\.venv\Scripts\python.exe"
if not exist "%PYTHON%" (
    where py >nul 2>nul
    if errorlevel 1 (set "PYTHON=python") else (set "PYTHON=py")
)
"%PYTHON%" hub.py
pause
