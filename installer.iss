; Xbox Drive Manager installer (Inno Setup 6) — per-user, no admin needed to install.
; The app itself requests Administrator at launch (raw disk access).
; Version is read from `build-release.ps1` via /DAppVer=<version>; default below.
#ifndef AppVer
  #define AppVer "1.4"
#endif

[Setup]
AppId={{C4D5E6F7-8A9B-4C1D-9E2F-3A4B5C6D7E8F}
AppName=Xbox Drive Manager
AppVersion={#AppVer}
AppVerName=Xbox Drive Manager {#AppVer}
AppPublisher=Loopayeh
AppPublisherURL=https://loopayeh.github.io/
AppSupportURL=https://github.com/Loopayeh/xbox-drive-manager/issues
AppUpdatesURL=https://github.com/Loopayeh/xbox-drive-manager/releases
DefaultDirName={autopf}\Xbox Drive Manager
DefaultGroupName=Xbox Drive Manager
DisableProgramGroupPage=yes
OutputDir=dist
OutputBaseFilename=XboxDriveManager-Setup-{#AppVer}
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
SetupIconFile=assets\logo.ico
UninstallDisplayIcon={app}\Xbox Drive Manager.exe
UninstallDisplayName=Xbox Drive Manager

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: checkedonce

[Files]
; folder build (EXE + _internal) — opens fast, no single-file extraction on every start
Source: "dist\XboxDriveManager-{#AppVer}-Folder\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "README.md"; DestDir: "{app}"; Flags: ignoreversion
Source: "GUIDE.md"; DestDir: "{app}"; Flags: ignoreversion
Source: "CHANGELOG.md"; DestDir: "{app}"; Flags: ignoreversion
Source: "LICENSE"; DestDir: "{app}"; Flags: ignoreversion
Source: "docs\screenshot.png"; DestDir: "{app}\docs"; Flags: ignoreversion
Source: "docs\screenshot-guide.png"; DestDir: "{app}\docs"; Flags: ignoreversion
Source: "docs\screenshot-about.png"; DestDir: "{app}\docs"; Flags: ignoreversion

[Icons]
Name: "{group}\Xbox Drive Manager"; Filename: "{app}\Xbox Drive Manager.exe"
Name: "{group}\Uninstall Xbox Drive Manager"; Filename: "{uninstallexe}"
Name: "{autodesktop}\Xbox Drive Manager"; Filename: "{app}\Xbox Drive Manager.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\Xbox Drive Manager.exe"; Description: "Launch Xbox Drive Manager"; Flags: nowait postinstall skipifsilent

[Code]
procedure SHChangeNotify(wEventID: Integer; uFlags: Cardinal; dwItem1, dwItem2: Cardinal);
  external 'SHChangeNotify@shell32.dll stdcall';

procedure CurStepChanged(CurStep: TSetupStep);
var
  ResultCode: Integer;
begin
  if CurStep = ssInstall then
  begin
    // close a running instance so files are not locked (silent, no prompt)
    try
      Exec('taskkill.exe', '/F /IM "Xbox Drive Manager.exe"', '', SW_HIDE,
           ewWaitUntilTerminated, ResultCode);
    except
    end;
  end;
  if CurStep = ssPostInstall then
  begin
    // refresh Explorer icon cache so the new icon shows immediately
    try
      SHChangeNotify($08000000, 0, 0, 0);
    except
    end;
  end;
end;
