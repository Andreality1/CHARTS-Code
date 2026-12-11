@echo off
rem Starts Live Lab for the SECOND MetaTrader terminal: it reads that terminal's block (GoldOrderBridgeV4B) and sends its
rem orders to that terminal's hub (port 8794). The first terminal's Live Lab stays as it is.
rem The second MetaTrader 5 is installed in C:\AppsMyInstall (its own data folder).
set "MT5_TERMINAL_PATH=C:\AppsMyInstall\terminal64.exe"
set "ORDER_BLOCK_NAME=Local\GoldOrderBridgeV4B"
set "ORDER_HUB_URL=http://127.0.0.1:8794"
call "%~dp0Strategies-Test-Bar-GPU-ChartDisplay.bat"
