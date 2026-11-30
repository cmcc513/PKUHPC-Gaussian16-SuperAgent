; Inno Setup script for the installer package.
; The app requires elevation, so the installer runs elevated too and the shortcut is
; shared by all users of the machine.
; Build the one-folder distribution first:
;   powershell -ExecutionPolicy Bypass -File scripts\build_windows.ps1 -SkipTests

#define MyAppName "PKUHPC-Gaussian16-SuperAgent"
#define MyAppVersion "0.3.0"
#define MyAppPublisher "PKU HPC Gaussian Workbench"
#define MyAppExeName "PKUHPC-Gaussian16-SuperAgent.exe"

[Setup]
AppId={{7B1C0A9E-4E52-4C4B-9C6A-9A5B7E2D6F10}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
DefaultDirName={autopf}\{#MyAppName}
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
PrivilegesRequired=admin
OutputDir=..\dist
OutputBaseFilename=PKUHPC-Gaussian16-SuperAgent-Setup-{#MyAppVersion}
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
SetupIconFile=..\src\pkuhpc_g16\resources\icons\app.ico
CloseApplications=yes
ArchitecturesInstallIn64BitMode=x64compatible
UninstallDisplayIcon={app}\{#MyAppExeName}

[Languages]
Name: "chinesesimplified"; MessagesFile: "compiler:Languages\ChineseSimplified.isl"
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "创建桌面快捷方式"; GroupDescription: "附加任务"; Flags: unchecked

[Files]
Source: "..\dist\{#MyAppName}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "启动 {#MyAppName}"; Flags: nowait postinstall skipifsilent

[Code]
function InitializeSetup(): Boolean;
begin
  Result := True;
end;

