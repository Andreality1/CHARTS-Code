@echo off
title Strategies-Test-GENERAL
REM Starts Live Lab (app.py). Checks the port first and uses the next free one if 8785 is busy.
REM Close this window to stop it. MT5 must be open and signed in.

cd /d "%~dp0"

REM ---- Find a free port between 8785 and 8795 ----
set "PORT=8785"
:findport
netstat -ano | findstr /R /C:":%PORT% .*LISTENING" >nul
if not errorlevel 1 goto busy
goto found
:busy
echo Port %PORT% is in use, trying the next one...
set /a PORT+=1
if %PORT% GTR 8795 goto noport
goto findport
:noport
echo No free port between 8785 and 8795. Close the other Live Lab window and try again.
pause
exit /b 1
:found
set "LIVE_LAB_PORT=%PORT%"
echo Live Lab will use port %PORT%.
echo Open http://live-lab.localhost:%PORT% in your browser.
echo.

where py >nul 2>nul
if %errorlevel%==0 (
    set "PYTHON=py"
) else (
    set "PYTHON=python"
)

%PYTHON% -c "import sys; print('Using Python:', sys.executable)"
%PYTHON% -c "import MetaTrader5" >nul 2>nul
if errorlevel 1 (
    echo MetaTrader5 cannot be imported. The reason is shown below.
    %PYTHON% -c "import MetaTrader5"
    echo Installing the MetaTrader5 package...
    %PYTHON% -m pip install MetaTrader5
    %PYTHON% -c "import MetaTrader5" >nul 2>nul
    if errorlevel 1 (
        echo MetaTrader5 still cannot be imported after installing it. See the message above.
        pause
        exit /b 1
    )
)

REM The chart reads the main MetaTrader 5 terminal (instance A) unless MT5_TERMINAL_PATH is already set.
REM With two terminals open, MetaTrader5 can attach to the wrong one, which has no history for the symbol.
if not defined MT5_TERMINAL_PATH set "MT5_TERMINAL_PATH=C:\Program Files\MetaTrader 5\terminal64.exe"
echo Reading MetaTrader 5 at %MT5_TERMINAL_PATH%
echo.

%PYTHON% app.py
echo.
echo Live Lab has stopped.
pause
