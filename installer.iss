#if VER < EncodeVer(6,3,0)
  #error Inno Setup 6.3 or newer is required (built-in file download + x64compatible).
#endif
#define AppName "HL7 Test Tool"
#define AppVer "1.0.0"
#define VCUrl "https://aka.ms/vs/17/release/vc_redist.x64.exe"

[Setup]
AppId={{B3F1A7C2-5D4E-4A8B-9C61-2E7F0D9A1C34}
AppName={#AppName}
AppVersion={#AppVer}
; Installs to C:\Program Files\HL7 Test Tool (needs admin)
DefaultDirName={autopf}\HL7 Test Tool
DefaultGroupName={#AppName}
PrivilegesRequired=admin
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=installer_out
OutputBaseFilename=HL7TestTool-Setup-{#AppVer}
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
UninstallDisplayIcon={app}\HL7TestTool.exe
CloseApplications=yes

[Tasks]
Name: "desktopicon"; Description: "Create a &desktop shortcut"
Name: "firewall"; Description: "Allow the HL7 listener through Windows &Firewall (private/domain networks)"

[Files]
Source: "dist\HL7TestTool\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\HL7TestTool.exe"
Name: "{group}\Uninstall {#AppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\HL7TestTool.exe"; Tasks: desktopicon

[Run]
; Prerequisite: Microsoft Visual C++ 2015-2022 Runtime (x64), downloaded in [Code] only if missing
Filename: "{tmp}\vc_redist.x64.exe"; Parameters: "/install /quiet /norestart"; StatusMsg: "Installing Microsoft Visual C++ Runtime..."; Check: VCInstallNeeded; Flags: waituntilterminated
Filename: "{sys}\netsh.exe"; Parameters: "advfirewall firewall add rule name=""{#AppName}"" dir=in action=allow program=""{app}\HL7TestTool.exe"" enable=yes profile=private,domain"; Tasks: firewall; Flags: runhidden
Filename: "{app}\HL7TestTool.exe"; Description: "Launch {#AppName}"; Flags: nowait postinstall skipifsilent

[UninstallRun]
Filename: "{sys}\netsh.exe"; Parameters: "advfirewall firewall delete rule name=""{#AppName}"""; Flags: runhidden; RunOnceId: "DelFirewallRule"

[Code]
var
  DownloadPage: TDownloadWizardPage;
  VCDownloaded: Boolean;

function VCRedistNeeded: Boolean;
var Installed: Cardinal;
begin
  Result := not (RegQueryDWordValue(HKLM, 'SOFTWARE\Microsoft\VisualStudio\14.0\VC\Runtimes\x64', 'Installed', Installed) and (Installed = 1));
end;

function VCInstallNeeded: Boolean;
begin
  Result := VCDownloaded and VCRedistNeeded;
end;

function OnDownloadProgress(const Url, FileName: String; const Progress, ProgressMax: Int64): Boolean;
begin
  Result := True;
end;

procedure InitializeWizard;
begin
  DownloadPage := CreateDownloadPage(SetupMessage(msgWizardPreparing), SetupMessage(msgPreparingDesc), @OnDownloadProgress);
end;

function NextButtonClick(CurPageID: Integer): Boolean;
begin
  Result := True;
  if (CurPageID = wpReady) and VCRedistNeeded then
  begin
    DownloadPage.Clear;
    DownloadPage.Add('{#VCUrl}', 'vc_redist.x64.exe', '');
    DownloadPage.Show;
    try
      try
        DownloadPage.Download;
        VCDownloaded := True;
      except
        if DownloadPage.AbortedByUser then
          Result := False
        else
          Result := SuppressibleMsgBox('Could not download the Microsoft Visual C++ Runtime:' + #13#10 + GetExceptionMessage + #13#10#13#10 +
            'Continue installing without it? (The app may not start unless the runtime is installed.)', mbError, MB_YESNO, IDNO) = IDYES;
      end;
    finally
      DownloadPage.Hide;
    end;
  end;
end;
