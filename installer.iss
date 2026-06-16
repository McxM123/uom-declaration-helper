; Inno Setup Script for UoM Quick Apply
#define MyAppName "UoM 快速申报"
#define MyAppVersion "1.0.0"
#define MyAppPublisher "UoM Auto"
#define MyAppExeName "UoM_GUI.exe"
#define MyScriptName "UoM_Script.exe"

[Setup]
AppId={{UoM-Quick-Apply-2026}}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
DefaultDirName={autopf}\UoMQuickApply
DefaultGroupName={#MyAppName}
OutputDir=installer
OutputBaseFilename=UoM-Setup-x64
Compression=lzma2
SolidCompression=yes
WizardStyle=modern

[Languages]
Name: "chinesesimplified"; MessagesFile: "compiler:Languages\ChineseSimplified.isl"

[Tasks]
Name: "desktopicon"; Description: "创建桌面快捷方式"; GroupDescription: "附加任务:"

[Files]
Source: "dist\UoM_GUI.exe"; DestDir: "{app}"; Flags: ignoreversion
Source: "dist\UoM_Script.exe"; DestDir: "{app}"; Flags: ignoreversion
Source: "config\config.json"; DestDir: "{app}\config"; Flags: ignoreversion
Source: "README.md"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{group}\UoM 快速申报"; Filename: "{app}\{#MyAppExeName}"
Name: "{group}\UoM 一键脚本"; Filename: "{app}\{#MyScriptName}"
Name: "{autodesktop}\UoM 快速申报"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon
Name: "{autodesktop}\UoM 一键脚本"; Filename: "{app}\{#MyScriptName}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "立即运行 UoM 快速申报"; Flags: nowait postinstall skipifsilent
