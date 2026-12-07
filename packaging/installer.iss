; Inno Setup script for DocFill (free: https://jrsoftware.org/isinfo.php)
; Built automatically by build_app.bat when Inno Setup 6 is installed.
#ifndef MyAppVersion
  #define MyAppVersion "1.4.0"
#endif

[Setup]
AppId={{8D3C2A1E-5B7F-4C2D-9A11-3F6E2B7C9D01}
AppName=DocFill
AppVersion={#MyAppVersion}
AppVerName=DocFill {#MyAppVersion}
AppPublisher=DocFill
; Installs for the current user only – no administrator rights needed.
PrivilegesRequired=lowest
DefaultDirName={localappdata}\Programs\DocFill
DefaultGroupName=DocFill
DisableProgramGroupPage=yes
OutputDir=..\dist
OutputBaseFilename=DocFill-{#MyAppVersion}-Setup
SetupIconFile=docfill.ico
UninstallDisplayIcon={app}\DocFill.exe
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes

[Languages]
Name: "en"; MessagesFile: "compiler:Default.isl"
Name: "de"; MessagesFile: "compiler:Languages\German.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[Files]
Source: "..\dist\DocFill\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\DocFill"; Filename: "{app}\DocFill.exe"
Name: "{autodesktop}\DocFill"; Filename: "{app}\DocFill.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\DocFill.exe"; Description: "{cm:LaunchProgram,DocFill}"; Flags: nowait postinstall skipifsilent
; after an automatic update (silent install) DocFill starts again by itself
Filename: "{app}\DocFill.exe"; Flags: nowait postinstall skipifnotsilent

; Forms, register and printer settings live in %LOCALAPPDATA%\DocFill and are kept when uninstalling.
