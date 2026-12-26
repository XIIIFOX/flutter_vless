@echo off
setlocal
if defined VCToolsInstallDir goto compiler_ready
for /f "usebackq tokens=*" %%i in (`"%ProgramFiles(x86)%\Microsoft Visual Studio\Installer\vswhere.exe" -latest -products * -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath`) do call "%%i\VC\Auxiliary\Build\vcvars64.bat"
:compiler_ready
if not exist build\windows-udp mkdir build\windows-udp
cl /nologo /std:c++17 /O2 /EHsc /utf-8 /W4 /WX /DNOMINMAX /DWIN32_LEAN_AND_MEAN /LD tool\windows\udp_receiver.cpp /Fo:build\windows-udp\udp_receiver.obj /Fe:build\windows-udp\udp_receiver.dll /link ws2_32.lib
exit /b %errorlevel%
