HL7 Test Tool - Windows build kit

Option A (local Windows PC):
  1. Install Python 3.8+ (64-bit) and Inno Setup 6.3 or newer.
  2. Double-click build.bat
  3. Installer: installer_out\HL7TestTool-Setup-1.2.0.exe

Option B (no local tools): push this folder to a GitHub repo; the
"build-windows-installer" Actions run produces the installer as a downloadable artifact.

The installer (run as administrator):
  - installs to C:\Program Files\HL7 Test Tool
  - creates Start Menu entry and Desktop shortcut (ticked by default)
  - downloads and silently installs the Microsoft Visual C++ 2015-2022 x64 Runtime
    only if it is not already present (needs internet on the target PC)
  - optional Windows Firewall rule for the HL7 listener (removed on uninstall)
User settings live in %APPDATA%\HL7TestTool\settings.json and survive uninstall.
Unsigned installers trigger SmartScreen; code-sign for wider distribution.
