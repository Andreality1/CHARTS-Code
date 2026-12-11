@echo off
title Strategies-Test-01
REM Starts Live Lab (app.py). Open http://live-lab.localhost:8785 in your browser.
REM Close this window to stop it. MT5 must be open and signed in.

cd /d "%~dp0"

where py >nul 2>nul
if %errorlevel%==0 (
    set "PYTHON=py"
) else (
    set "PYTHON=python"
)

%PYTHON% -c "import MetaTrader5" >nul 2>nul
if not %errorlevel%==0 (
    echo Installing the MetaTrader5 package...
    %PYTHON% -m pip install MetaTrader5
)

%PYTHON% app.py
echo.
echo Live Lab has stopped.
pause
