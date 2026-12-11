@echo off
title Trend Pullback test chart
REM Starts the Trend Pullback test chart: this folder's app.py and chart.html. It runs the strategy.py in the folder above.
REM Double-click this file, then click the link it shows to open the chart.
REM Keep this window open while you look at the chart. Close it to stop.
REM MT5 must be open and signed in to the Exness demo account.

cd /d "%~dp0"
for %%I in ("%~dp0..") do set "STRATEGY=%%~fI"
set "BASE=%~dp0app.py"

REM ---- Find a free port between 8789 and 8799 ----
set "PORT=8789"
:findport
netstat -ano | findstr /R /C:":%PORT% .*LISTENING" >nul
if not errorlevel 1 goto busy
goto found
:busy
echo Port %PORT% is in use, trying the next one...
set /a PORT+=1
if %PORT% GTR 8799 goto noport
goto findport
:noport
echo No free port between 8789 and 8799. Close the other test window and try again.
pause
exit /b 1
:found
set "LIVE_LAB_PORT=%PORT%"
echo Trend Pullback test chart will use port %PORT%.
echo Link to the chart: http://127.0.0.1:%PORT%/chart
echo Click it once the app is running (in Windows Terminal, hold Ctrl and click it).
echo.

where py >nul 2>nul
if %errorlevel%==0 (
    set "PYTHON=py"
) else (
    set "PYTHON=python"
)

%PYTHON% -c "import MetaTrader5" >nul 2>nul
if errorlevel 1 (
    echo MetaTrader5 cannot be imported. Installing it...
    %PYTHON% -m pip install MetaTrader5
    %PYTHON% -c "import MetaTrader5" >nul 2>nul
    if errorlevel 1 (
        echo MetaTrader5 still cannot be imported after installing it.
        pause
        exit /b 1
    )
)

%PYTHON% -B "%BASE%" --strategy "%STRATEGY%"
echo.
echo Trend Pullback test chart has stopped.
pause
