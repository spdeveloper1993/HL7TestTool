@echo off
REM Builds HL7TestTool.exe (PyInstaller) and HL7TestTool-Setup-x.y.z.exe (Inno Setup 6 or 7)
REM Requires: Python 3.8+ (py launcher) and Inno Setup 6 or 7 (https://jrsoftware.org/isdl.php)
setlocal
py -3 -m pip install --upgrade pyinstaller || goto :err
py -3 -m PyInstaller --noconfirm --clean --windowed --name HL7TestTool hl7_tool.py || goto :err
set ISCC="%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe"
if not exist %ISCC% set ISCC="%ProgramFiles%\Inno Setup 6\ISCC.exe"
if not exist %ISCC% set ISCC="%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe"
if not exist %ISCC% set ISCC="%ProgramFiles%\Inno Setup 7\ISCC.exe"
if not exist %ISCC% set ISCC="%ProgramFiles(x86)%\Inno Setup 7\ISCC.exe"
if not exist %ISCC% set ISCC="%LOCALAPPDATA%\Programs\Inno Setup 7\ISCC.exe"
if not exist %ISCC% (echo Inno Setup 6 or 7 not found & goto :err)
%ISCC% installer.iss || goto :err
echo.
echo Done. Installer is in installer_out\
exit /b 0
:err
echo BUILD FAILED
exit /b 1
