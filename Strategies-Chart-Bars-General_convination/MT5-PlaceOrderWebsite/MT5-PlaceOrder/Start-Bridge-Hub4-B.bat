@echo off
rem Starts the order hub for the SECOND MetaTrader terminal (block GoldOrderBridgeV4B, config4_B.json) and opens its
rem order page at http://127.0.0.1:8794. The first terminal's hub (Start-Bridge-Hub4.bat, port 8792) keeps running
rem beside it. Keep this window open. Records go to records_B, parameters to params4_B.json.
cd /d "%~dp0"
start "" cmd /c "timeout /t 3 /nobreak >nul & start http://127.0.0.1:8794"
set "PYTHON=%~dp0..\Strategies\.venv\Scripts\python.exe"
if not exist "%PYTHON%" set "PYTHON=%~dp0..\..\Strategies\.venv\Scripts\python.exe"
if not exist "%PYTHON%" set "PYTHON=%~dp0..\..\..\Strategies\.venv\Scripts\python.exe"
if not exist "%PYTHON%" (
    where py >nul 2>nul
    if errorlevel 1 (set "PYTHON=python") else (set "PYTHON=py")
)
"%PYTHON%" hub4.py config4_B.json
pause
