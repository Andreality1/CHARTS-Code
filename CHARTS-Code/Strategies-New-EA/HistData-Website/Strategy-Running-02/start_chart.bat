@echo off
title EMA 9/21 crossover test (downloaded data)
REM The EMA 9/21 crossover test chart. It uses only the files in this folder: the zip files in data, and the cache.
REM Double-click this file, then click the link it shows to open the chart.
REM Keep this window open while you look at the chart. Close it to stop.
REM No broker or trading platform is used.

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
echo No free port between 8789 and 8799. Close the other test window and try again.
pause
exit /b 1
:found
set "CHART_PORT=%PORT%"
echo EMA 9/21 crossover test will use port %PORT%.
echo Link to the chart: http://127.0.0.1:%PORT%/chart
echo Click it once the chart is ready (the first start builds the cache, about 10 seconds).
echo.

where py >nul 2>nul
if %errorlevel%==0 (
    set "PYTHON=py"
) else (
    set "PYTHON=python"
)

%PYTHON% -B app.py
echo.
echo EMA 9/21 crossover test has stopped.
pause
