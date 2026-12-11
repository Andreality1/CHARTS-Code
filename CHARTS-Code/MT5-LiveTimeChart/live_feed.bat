@echo off
title MT5 live feed
rem ===========================================================================
rem  live_feed.bat - helper for the MT5 live feed
rem
rem    live_feed.bat feeder    start feeder.py for XAUUSDm M1 in a new window (the writer)
rem    live_feed.bat history   start the history: 30 days, then kept current from the feed (new window)
rem                            (week is the same as history)
rem    live_feed.bat read      open a new window that prints the live quote and bars
rem    live_feed.bat ticks     open a new window that keeps the last ticks table
rem    live_feed.bat once      print one snapshot and exit
rem    live_feed.bat check     compare the feed with MT5 (read only): PASS or FAIL per item
rem    live_feed.bat test      run all the Python tests
rem    live_feed.bat mt5       open MT5
rem    live_feed.bat web       start web_bridge.py in a new window and open the chart in your browser
rem                            (chart is the same as web)
rem    live_feed.bat           show the menu
rem
rem  Paths can be changed before running, for example:
rem    set "MT5_EXE=D:\MT5\terminal64.exe"
rem ===========================================================================
setlocal EnableExtensions
set "RC=0"
set "ROOT=%~dp0"
if "%ROOT:~-1%"=="\" set "ROOT=%ROOT:~0,-1%"
set "PY_DIR=%ROOT%\python"
if not defined MT5_EXE set "MT5_EXE=C:\Program Files\MetaTrader 5\terminal64.exe"

if /i "%~1"=="feeder" goto feeder
if /i "%~1"=="history" goto history
if /i "%~1"=="week" goto history
if /i "%~1"=="web" goto web
if /i "%~1"=="chart" goto web
if /i "%~1"=="read" goto read
if /i "%~1"=="ticks" goto ticks
if /i "%~1"=="once" goto once
if /i "%~1"=="check" goto check
if /i "%~1"=="test" goto test
if /i "%~1"=="mt5" goto mt5
if not "%~1"=="" goto usage

:menu
cls
echo.
echo   MT5 live feed
echo   ------------
echo   [1] Start the feeder for XAUUSDm M1 in a new window
echo   [2] Start the history: 30 days, then kept current from the feed (new window)
echo   [3] Read the live quote and bars in a new window
echo   [4] Keep the last ticks table in a new window
echo   [5] Read one snapshot
echo   [6] Run all the Python tests
echo   [7] Open MT5
echo   [8] Open the chart in your browser (XAUUSDm M1)
echo   [9] Check the feed against MT5 (read only)
echo   [Q] Quit
echo.
choice /c 123456789Q /n /m "  Choose: "
if errorlevel 10 exit /b 0
if errorlevel 9 goto check
if errorlevel 8 goto web
if errorlevel 7 goto mt5
if errorlevel 6 goto test
if errorlevel 5 goto once
if errorlevel 4 goto ticks
if errorlevel 3 goto read
if errorlevel 2 goto history
if errorlevel 1 goto feeder
goto menu

:feeder
start "MT5 feeder XAUUSDm M1" /d "%PY_DIR%" cmd /k python feeder.py
echo   The feeder opened in a new window. Close that window to stop it.
goto done

:history
start "MT5 week history" /d "%PY_DIR%" cmd /k python history_backfill.py
echo   The history opened in a new window: it writes 30 days, then keeps the file current from the feed.
echo   It needs the feeder (option 1) and MT5 running. Close that window to stop it.
goto done

:web
start "MT5 web chart" /d "%PY_DIR%" cmd /k python web_bridge.py
rem a short pause so the bridge is listening before the browser asks for the page (ping works without a console)
ping -n 3 127.0.0.1 >nul
start "" "http://127.0.0.1:8765/"
echo   The chart opened in your browser. Close the "MT5 web chart" window to stop the bridge.
echo   Chart tests: http://127.0.0.1:8765/tests.html
goto done

:read
start "MT5 live feed" /d "%PY_DIR%" cmd /k python read_live.py
echo   The reader opened in a new window. Close that window to stop it.
goto done

:ticks
start "MT5 last ticks" /d "%PY_DIR%" cmd /k python read_ticks.py
echo   The tick table opened in a new window. Close that window to stop it.
goto done

:once
pushd "%PY_DIR%"
python read_live.py --once --bars 10
set "RC=%ERRORLEVEL%"
popd
goto done

:check
pushd "%PY_DIR%"
python check_hub.py
set "RC=%ERRORLEVEL%"
popd
goto done

:test
pushd "%PY_DIR%"
python -m unittest -v
set "RC=%ERRORLEVEL%"
popd
goto done

:mt5
if not exist "%MT5_EXE%" goto no_mt5
start "" "%MT5_EXE%"
echo   MT5 is starting.
goto done

:no_mt5
echo   MT5 not found: %MT5_EXE%
echo   Set MT5_EXE to the full path of terminal64.exe.
set "RC=1"
goto done

:usage
echo Usage: live_feed.bat [feeder ^| history ^| web ^| read ^| ticks ^| once ^| check ^| test ^| mt5]
set "RC=1"
exit /b 1

:done
if "%~1"=="" (
    echo.
    pause
    goto menu
)
exit /b %RC%
