@echo off
title Live Lab - MT5 feed chart
rem Starts chart_connection.py: the Live Lab chart on the MT5 live feed (read only).
rem Needs the feeder (live_feed.bat feeder) and the week file (live_feed.bat history) in MT5-LiveTimeChart.
cd /d "%~dp0"
where py >nul 2>nul
if %errorlevel%==0 (set "PYTHON=py") else (set "PYTHON=python")
%PYTHON% chart_connection.py
echo.
echo Live Lab chart has stopped.
pause
