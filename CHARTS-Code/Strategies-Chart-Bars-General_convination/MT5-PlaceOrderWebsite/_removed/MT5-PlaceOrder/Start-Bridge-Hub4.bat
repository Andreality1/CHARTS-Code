@echo off
rem Starts the layout-4 hub (hub4.py, config4.json) and opens its order page at http://127.0.0.1:8792.
rem Use this instead of Start-Bridge-Hub.bat, not together with it: both use port 8792. Keep this window open.
rem Records go to the records folder: orders.csv (every order outcome) and interactions.csv (every action).
cd /d "%~dp0"
start "" cmd /c "timeout /t 3 /nobreak >nul & start http://127.0.0.1:8792"
set "PYTHON=%~dp0..\Strategies\.venv\Scripts\python.exe"
if not exist "%PYTHON%" set "PYTHON=%~dp0..\..\Strategies\.venv\Scripts\python.exe"
if not exist "%PYTHON%" (
    where py >nul 2>nul
    if errorlevel 1 (set "PYTHON=python") else (set "PYTHON=py")
)
"%PYTHON%" hub4.py config4.json
pause
