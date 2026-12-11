@echo off
rem Builds the layout-4 bridge for MT5: build\NativeOrderBridge_x64.dll (copy to MQL5\Libraries) and the test DLL
rem build\NativeOrderBridge_test_x64.dll used by test_bridge4.py. Regenerates NativeOrderLayout.h from NativeOrderLayout.py first.
setlocal
cd /d "%~dp0"
set "PY=C:\Users\Elity\Desktop\CodeTrade\Strategies\.venv\Scripts\python.exe"
"%PY%" gen_native_layout.py || goto fail
set "VCDIR=C:\Program Files\Microsoft Visual Studio\2022\Community\VC\Auxiliary\Build"
if not exist "%VCDIR%\vcvars64.bat" set "VCDIR=C:\Program Files (x86)\Microsoft Visual Studio\18\BuildTools\VC\Auxiliary\Build"
if not exist build mkdir build
call "%VCDIR%\vcvars64.bat" >nul
cl /nologo /O2 /W3 /LD /Fobuild\ NativeOrderBridge.c /link /DEF:NativeOrderBridge.def /OUT:build\NativeOrderBridge_x64.dll /IMPLIB:build\NativeOrderBridge_x64.lib
if errorlevel 1 goto fail
cl /nologo /O2 /W3 /LD /DGB4_TEST_BUILD /Fobuild\ NativeOrderBridge.c /link /DEF:NativeOrderBridge.def /OUT:build\NativeOrderBridge_test_x64.dll /IMPLIB:build\NativeOrderBridge_test_x64.lib
if errorlevel 1 goto fail
del build\*.obj build\*.lib build\*.exp 2>nul
echo Build OK: build\NativeOrderBridge_x64.dll and build\NativeOrderBridge_test_x64.dll
exit /b 0

:fail
echo Layout 4 build FAILED
exit /b 1
