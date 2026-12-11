@echo off
rem Starts the website from this folder. Open http://127.0.0.1:8765 in your browser.
rem Close this window, or press Ctrl+C, to stop it.
cd /d "%~dp0"
"..\.venv\Scripts\python.exe" -B server.py
pause
