@echo off
rem Starts Live Lab for the SECOND MetaTrader terminal: it reads that terminal's block (GoldOrderBridgeV4B) and sends its
rem orders to that terminal's hub (port 8793). The first terminal's Live Lab stays as it is.
rem Edit MT5_TERMINAL_PATH below to the terminal64.exe of the second MetaTrader 5 copy before the first start.
set "MT5_TERMINAL_PATH=C:\Users\Elity\MetaTrader5-B\terminal64.exe"
set "ORDER_BLOCK_NAME=Local\GoldOrderBridgeV4B"
set "ORDER_HUB_URL=http://127.0.0.1:8793"
call "%~dp0Strategies-Test-Bar-GPU-ChartDisplay.bat"
