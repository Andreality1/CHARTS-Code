@echo off
title Strategy chart (HistData)
REM The Live Lab chart on the saved HistData bars of this template. No MetaTrader 5 and no broker are needed.
REM Keep this window open while you look at the chart. Close it to stop.
REM Give a strategy folder name to show that strategy, for example: start_chart.bat example-moving-average

cd /d "%~dp0"

REM ---- Python: the py launcher when it is installed, otherwise python. Only the standard library is used. ----
set "PYTHON=python"
where py >nul 2>nul && set "PYTHON=py -3"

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
echo No free port between 8789 and 8799. Close the other window and try again.
pause
exit /b 1
:found
set "LIVE_LAB_PORT=%PORT%"
echo Strategy chart will use port %PORT%.
echo Link to the chart: http://127.0.0.1:%PORT%/chart
echo Click it once the chart is ready (the start takes a few seconds).
echo.

%PYTHON% -B start_chart.py %*
echo.
echo Strategy chart has stopped.
pause
