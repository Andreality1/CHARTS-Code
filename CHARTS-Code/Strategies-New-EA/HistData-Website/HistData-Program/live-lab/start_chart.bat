@echo off
title GOLD ORB chart (HistData)
REM The same Live Lab chart the Strategies-GoldORB launcher opens, with the HistData bars instead of MT5.
REM No MetaTrader 5 is needed. Keep this window open while you look at the chart. Close it to stop.

cd /d "%~dp0"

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
echo GOLD ORB chart will use port %PORT%.
echo Link to the chart: http://127.0.0.1:%PORT%/chart
echo Click it once the chart is ready (the first start takes about 10 seconds).
echo.

"..\.venv\Scripts\python.exe" -B start_chart.py %*
echo.
echo GOLD ORB chart has stopped.
pause
