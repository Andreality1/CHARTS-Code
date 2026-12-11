@echo off
rem Starts the hub and opens the order page. The hub links the page, GoldOrderBridge.dll and the MT4 EA.
rem Keep this window open while you trade. Close it to stop the hub.
cd /d "%~dp0"
start "" cmd /c "timeout /t 3 /nobreak >nul & start http://127.0.0.1:8791"
"%~dp0..\Strategies\.venv\Scripts\python.exe" hub.py
pause
