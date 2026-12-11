@echo off
rem Builds the layout-4 bridge for MT5: build\GoldOrderBridge4_x64.dll (copy to MQL5\Libraries) and the test DLL
rem build\GoldOrderBridge4_test_x64.dll used by test_bridge4.py. Regenerates GoldOrderLayout4.h from layout_v4.py first.
setlocal
cd /d "%~dp0"
set "PY=C:\Users\Elity\Desktop\CodeTrade\Strategies\.venv\Scripts\python.exe"
"%PY%" gen_layout4_h.py || goto fail
set "VCDIR=C:\Program Files\Microsoft Visual Studio\2022\Community\VC\Auxiliary\Build"
if not exist "%VCDIR%\vcvars64.bat" set "VCDIR=C:\Program Files (x86)\Microsoft Visual Studio\18\BuildTools\VC\Auxiliary\Build"
if not exist build mkdir build
call "%VCDIR%\vcvars64.bat" >nul
cl /nologo /O2 /W3 /LD /Fobuild\ GoldOrderBridge4.c /link /DEF:GoldOrderBridge4.def /OUT:build\GoldOrderBridge4_x64.dll /IMPLIB:build\GoldOrderBridge4_x64.lib
if errorlevel 1 goto fail
cl /nologo /O2 /W3 /LD /DGB4_TEST_BUILD /Fobuild\ GoldOrderBridge4.c /link /DEF:GoldOrderBridge4.def /OUT:build\GoldOrderBridge4_test_x64.dll /IMPLIB:build\GoldOrderBridge4_test_x64.lib
if errorlevel 1 goto fail
cl /nologo /O2 /W3 /LD /DGB4_BLOCK_B /Fobuild\ GoldOrderBridge4.c /link /DEF:GoldOrderBridge4.def /OUT:build\GoldOrderBridge4_B_x64.dll /IMPLIB:build\GoldOrderBridge4_B_x64.lib
if errorlevel 1 goto fail
del build\*.obj build\*.lib build\*.exp 2>nul
echo Build OK: build\GoldOrderBridge4_x64.dll and build\GoldOrderBridge4_test_x64.dll
exit /b 0

:fail
echo Layout 4 build FAILED
exit /b 1
