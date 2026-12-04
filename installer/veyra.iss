; Veyra Windows 安装脚本（Inno Setup 6）
; 由 tools\build-installer.ps1 调用 iscc 编译生成单文件安装包。

#ifndef AppVersion
  #define AppVersion "0.1.0"
#endif
#ifndef StageDir
  #define StageDir "..\dist\veyra-win64"
#endif
#ifndef OutputDir
  #define OutputDir "..\dist"
#endif

[Setup]
AppId={{7B2B1B68-3C2A-4D8E-9A74-4F92D9D6812A}
AppName=Veyra
AppVersion={#AppVersion}
AppPublisher=Veyra
AppPublisherURL=https://github.com/Eve10121/Veyra
DefaultDirName={localappdata}\Veyra
DefaultGroupName=Veyra
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir={#OutputDir}
OutputBaseFilename=Veyra-{#AppVersion}-win64-setup
SetupIconFile=..\assets\app.ico
Compression=lzma2/ultra64
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes
UninstallDisplayIcon={app}\Veyra.exe

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; GroupDescription: "Additional icons:"; Flags: unchecked

[Files]
Source: "{#StageDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\Veyra"; Filename: "{app}\Veyra.exe"; IconFilename: "{app}\assets\app.ico"
Name: "{autodesktop}\Veyra"; Filename: "{app}\Veyra.exe"; IconFilename: "{app}\assets\app.ico"; Tasks: desktopicon

[Run]
Filename: "{app}\Veyra.exe"; Description: "Launch Veyra"; Flags: nowait postinstall skipifsilent
