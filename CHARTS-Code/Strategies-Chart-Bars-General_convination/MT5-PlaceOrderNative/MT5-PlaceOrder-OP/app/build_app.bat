@echo off
rem Builds the C++ order app (build\GoldOrderApp.exe, the ImGui window) and the hub's test program
rem (build\hub_test.exe). Uses the Visual Studio 2022 C++ compiler and the ImGui source in third_party\imgui.
setlocal
cd /d "%~dp0"
set "VCDIR=C:\Program Files\Microsoft Visual Studio\2022\Community\VC\Auxiliary\Build"
if not exist "%VCDIR%\vcvars64.bat" set "VCDIR=C:\Program Files (x86)\Microsoft Visual Studio\18\BuildTools\VC\Auxiliary\Build"
if not exist build mkdir build
call "%VCDIR%\vcvars64.bat" >nul
set "IMGUI=third_party\imgui"
cl /nologo /EHsc /O2 /W3 /std:c++17 /Fobuild\ /Febuild\hub_test.exe hub_test.cpp hub.cpp bridge4.cpp || goto fail
cl /nologo /EHsc /O2 /W3 /std:c++17 /DUNICODE /D_UNICODE /I %IMGUI% /I %IMGUI%\backends /Fobuild\ /Febuild\GoldOrderApp.exe ^
   order_app.cpp hub.cpp bridge4.cpp local_api.cpp ^
   %IMGUI%\imgui.cpp %IMGUI%\imgui_draw.cpp %IMGUI%\imgui_tables.cpp %IMGUI%\imgui_widgets.cpp ^
   %IMGUI%\backends\imgui_impl_win32.cpp %IMGUI%\backends\imgui_impl_dx11.cpp ^
   /link /SUBSYSTEM:WINDOWS d3d11.lib dxgi.lib ws2_32.lib winmm.lib || goto fail
del build\*.obj 2>nul
echo Build OK: build\hub_test.exe and build\GoldOrderApp.exe
exit /b 0

:fail
echo Build FAILED
exit /b 1
