@echo off
rem Builds GoldOrderBridge.dll for MT4 (32-bit) and a 64-bit test DLL for the Python tests.
rem The test DLL uses its own shared-memory name, so tests never touch live parameters.
setlocal
cd /d "%~dp0"
set "VCDIR=C:\Program Files\Microsoft Visual Studio\2022\Community\VC\Auxiliary\Build"
if not exist build mkdir build

rem 32-bit build for MT4
setlocal
call "%VCDIR%\vcvars32.bat" >nul
cl /nologo /O2 /W3 /LD /Fobuild\ GoldOrderBridge.c /link /DEF:GoldOrderBridge.def /OUT:GoldOrderBridge.dll /IMPLIB:build\GoldOrderBridge32.lib
if errorlevel 1 goto fail_32
endlocal
goto build_64

:fail_32
endlocal
echo 32-bit build FAILED
exit /b 1

:build_64
rem 64-bit test build
setlocal
call "%VCDIR%\vcvars64.bat" >nul
cl /nologo /O2 /W3 /LD /DGB_TEST_BUILD /Fobuild\ GoldOrderBridge.c /link /DEF:GoldOrderBridge.def /OUT:build\GoldOrderBridge_test_x64.dll /IMPLIB:build\GoldOrderBridge_test_x64.lib
if errorlevel 1 goto fail_64
del build\*.obj build\*.lib build\*.exp 2>nul
endlocal
echo Build OK: GoldOrderBridge.dll (32-bit, MT4) and build\GoldOrderBridge_test_x64.dll (64-bit, tests)
exit /b 0

:fail_64
endlocal
echo 64-bit test build FAILED
exit /b 1
