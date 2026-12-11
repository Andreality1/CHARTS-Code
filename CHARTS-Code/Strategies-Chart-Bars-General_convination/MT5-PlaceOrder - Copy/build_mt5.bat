@echo off
rem Builds the 64-bit bridge for MT5 (GoldOrderBridge.dll with its own shared-memory names, so MT4 and MT5 never
rem share an order slot) and the 64-bit test DLL used by test_bridge.py. MT5 is a 64-bit program, so no 32-bit build.
setlocal
cd /d "%~dp0"
set "VCDIR=C:\Program Files\Microsoft Visual Studio\2022\Community\VC\Auxiliary\Build"
if not exist build mkdir build
call "%VCDIR%\vcvars64.bat" >nul
cl /nologo /O2 /W3 /LD /DGB_MT5_BUILD /Fobuild\ GoldOrderBridge.c /link /DEF:GoldOrderBridge.def /OUT:build\GoldOrderBridge_mt5_x64.dll /IMPLIB:build\GoldOrderBridge_mt5_x64.lib
if errorlevel 1 goto fail
cl /nologo /O2 /W3 /LD /DGB_TEST_BUILD /Fobuild\ GoldOrderBridge.c /link /DEF:GoldOrderBridge.def /OUT:build\GoldOrderBridge_test_x64.dll /IMPLIB:build\GoldOrderBridge_test_x64.lib
if errorlevel 1 goto fail
del build\*.obj build\*.lib build\*.exp 2>nul
echo Build OK: build\GoldOrderBridge_mt5_x64.dll (copy it to MQL5\Libraries as GoldOrderBridge.dll) and build\GoldOrderBridge_test_x64.dll
exit /b 0

:fail
echo MT5 build FAILED
exit /b 1
