@echo off
rem Starts the gold data hub and opens the shared chart page.
rem Keep this window open while you use the chart. Close it to stop the hub.
cd /d "%~dp0"
start "" cmd /c "timeout /t 3 /nobreak >nul & start http://127.0.0.1:8790"
"%~dp0..\..\Strategies\.venv\Scripts\python.exe" hub.py
pause
