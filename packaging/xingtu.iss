; 星图看图 — Windows installer script (Inno Setup 6.7+)
; Build with: tools\build_installer.ps1

#define MyAppName "星图"
#define MyAppVersion "0.5.0"
#define MyAppPublisher "星图"
#define MyAppExeName "XingTu.exe"

[Setup]
AppId={{6B7B4A1E-3F6B-4D2B-8E94-2C8B10D4A7F1}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} {#MyAppVersion}
AppPublisher={#MyAppPublisher}
AppComments=星图 · 把每一帧，收进星河。本地看图工具
AppCopyright=Copyright (C) 2026 星图
DefaultDirName={autopf}\XingTu
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputDir=..\release
#ifdef TestMode
OutputBaseFilename=XingTu-Setup-Test-{#MyAppVersion}
#else
OutputBaseFilename=XingTu-Setup-{#MyAppVersion}
#endif
SetupIconFile=..\assets\xingtu.ico
UninstallDisplayIcon={app}\{#MyAppExeName}
UninstallDisplayName={#MyAppName}
Compression=lzma2/ultra64
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
AllowNoIcons=yes
ChangesAssociations=yes
CloseApplications=yes
RestartApplications=no
SetupLogging=yes
#ifdef TestMode
; The sandbox cannot write the HKCU Uninstall key, so the sandbox-only test
; build is not uninstallable; production builds keep Inno's normal uninstaller.
Uninstallable=no
#endif
VersionInfoVersion=0.5.0.0
VersionInfoProductName={#MyAppName}
VersionInfoProductVersion={#MyAppVersion}
VersionInfoDescription=星图安装程序
VersionInfoCompany=星图
VersionInfoOriginalFileName=XingTu-Setup-{#MyAppVersion}.exe

[Languages]
Name: "chinesesimplified"; MessagesFile: "compiler:Languages\ChineseSimplified.isl"

[Tasks]
Name: "desktopicon"; Description: "创建桌面快捷方式"; GroupDescription: "附加任务："; Flags: checkedonce
Name: "associations"; Description: "把星图注册为图片、PSD、AI、PDF 的默认打开程序（Windows 11 可能还需在“默认应用”里确认一次）"; GroupDescription: "附加任务："; Flags: checkedonce

[Files]
Source: "..\dist\XingTu\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "..\使用说明.txt"; DestDir: "{app}"; Flags: ignoreversion isreadme
Source: "..\README.md"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\LICENSE"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\THIRD_PARTY_NOTICES.md"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\licenses\*"; DestDir: "{app}\licenses"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "..\docs\screenshots\*"; DestDir: "{app}\docs\screenshots"; Flags: ignoreversion

#ifndef TestMode
[Icons]
Name: "{autoprograms}\{#MyAppName}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; WorkingDir: "{app}"; Comment: "星图 · 本地看图工具"
Name: "{autoprograms}\{#MyAppName}\使用说明"; Filename: "{app}\使用说明.txt"; WorkingDir: "{app}"
Name: "{autoprograms}\{#MyAppName}\卸载{#MyAppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; WorkingDir: "{app}"; Comment: "星图 · 本地看图工具"; Tasks: desktopicon
#endif

[Run]
#ifndef TestMode
Filename: "{app}\{#MyAppExeName}"; Parameters: "--register-defaults"; StatusMsg: "正在注册星图文件关联…"; Flags: runhidden; Tasks: associations
#endif
Filename: "{app}\{#MyAppExeName}"; Description: "立即启动星图"; Flags: nowait postinstall skipifsilent

#ifndef TestMode
[Registry]
; 1) Our own ProgIDs. These are used when Windows asks "how do you want to open this file?"
Root: HKA; Subkey: "Software\Classes\XingTu.Image"; ValueType: string; ValueName: ""; ValueData: "星图图片"; Flags: uninsdeletekey
Root: HKA; Subkey: "Software\Classes\XingTu.Image\DefaultIcon"; ValueType: string; ValueName: ""; ValueData: "{app}\XingTu.exe,0"
Root: HKA; Subkey: "Software\Classes\XingTu.Image\shell\open\command"; ValueType: string; ValueName: ""; ValueData: """{app}\XingTu.exe"" ""%1"""
Root: HKA; Subkey: "Software\Classes\XingTu.PSD"; ValueType: string; ValueName: ""; ValueData: "星图 PSD 图像"; Flags: uninsdeletekey
Root: HKA; Subkey: "Software\Classes\XingTu.PSD\DefaultIcon"; ValueType: string; ValueName: ""; ValueData: "{app}\XingTu.exe,0"
Root: HKA; Subkey: "Software\Classes\XingTu.PSD\shell\open\command"; ValueType: string; ValueName: ""; ValueData: """{app}\XingTu.exe"" ""%1"""
Root: HKA; Subkey: "Software\Classes\XingTu.AI"; ValueType: string; ValueName: ""; ValueData: "星图 AI 图像"; Flags: uninsdeletekey
Root: HKA; Subkey: "Software\Classes\XingTu.AI\DefaultIcon"; ValueType: string; ValueName: ""; ValueData: "{app}\XingTu.exe,0"
Root: HKA; Subkey: "Software\Classes\XingTu.AI\shell\open\command"; ValueType: string; ValueName: ""; ValueData: """{app}\XingTu.exe"" ""%1"""
Root: HKA; Subkey: "Software\Classes\XingTu.PDF"; ValueType: string; ValueName: ""; ValueData: "星图 PDF 文档"; Flags: uninsdeletekey
Root: HKA; Subkey: "Software\Classes\XingTu.PDF\DefaultIcon"; ValueType: string; ValueName: ""; ValueData: "{app}\XingTu.exe,0"
Root: HKA; Subkey: "Software\Classes\XingTu.PDF\shell\open\command"; ValueType: string; ValueName: ""; ValueData: """{app}\XingTu.exe"" ""%1"""

; 2) Applications\XingTu.exe entry, shown in "Open with".
Root: HKA; Subkey: "Software\Classes\Applications\XingTu.exe"; ValueType: string; ValueName: "FriendlyAppName"; ValueData: "星图"; Flags: uninsdeletekey
Root: HKA; Subkey: "Software\Classes\Applications\XingTu.exe\DefaultIcon"; ValueType: string; ValueName: ""; ValueData: "{app}\XingTu.exe,0"
Root: HKA; Subkey: "Software\Classes\Applications\XingTu.exe\shell\open\command"; ValueType: string; ValueName: ""; ValueData: """{app}\XingTu.exe"" ""%1"""

; 3) Add 星图 to the Open-with list for each supported extension, without forcing a default.
Root: HKA; Subkey: "Software\Classes\.jpg\OpenWithProgids"; ValueType: string; ValueName: "XingTu.Image"; ValueData: ""; Flags: uninsdeletevalue
Root: HKA; Subkey: "Software\Classes\.jpeg\OpenWithProgids"; ValueType: string; ValueName: "XingTu.Image"; ValueData: ""; Flags: uninsdeletevalue
Root: HKA; Subkey: "Software\Classes\.jpe\OpenWithProgids"; ValueType: string; ValueName: "XingTu.Image"; ValueData: ""; Flags: uninsdeletevalue
Root: HKA; Subkey: "Software\Classes\.jfif\OpenWithProgids"; ValueType: string; ValueName: "XingTu.Image"; ValueData: ""; Flags: uninsdeletevalue
Root: HKA; Subkey: "Software\Classes\.jpe\OpenWithProgids"; ValueType: string; ValueName: "XingTu.Image"; ValueData: ""; Flags: uninsdeletevalue
Root: HKA; Subkey: "Software\Classes\.jfif\OpenWithProgids"; ValueType: string; ValueName: "XingTu.Image"; ValueData: ""; Flags: uninsdeletevalue
Root: HKA; Subkey: "Software\Classes\.png\OpenWithProgids"; ValueType: string; ValueName: "XingTu.Image"; ValueData: ""; Flags: uninsdeletevalue
Root: HKA; Subkey: "Software\Classes\.webp\OpenWithProgids"; ValueType: string; ValueName: "XingTu.Image"; ValueData: ""; Flags: uninsdeletevalue
Root: HKA; Subkey: "Software\Classes\.gif\OpenWithProgids"; ValueType: string; ValueName: "XingTu.Image"; ValueData: ""; Flags: uninsdeletevalue
Root: HKA; Subkey: "Software\Classes\.bmp\OpenWithProgids"; ValueType: string; ValueName: "XingTu.Image"; ValueData: ""; Flags: uninsdeletevalue
Root: HKA; Subkey: "Software\Classes\.tif\OpenWithProgids"; ValueType: string; ValueName: "XingTu.Image"; ValueData: ""; Flags: uninsdeletevalue
Root: HKA; Subkey: "Software\Classes\.tiff\OpenWithProgids"; ValueType: string; ValueName: "XingTu.Image"; ValueData: ""; Flags: uninsdeletevalue
Root: HKA; Subkey: "Software\Classes\.ico\OpenWithProgids"; ValueType: string; ValueName: "XingTu.Image"; ValueData: ""; Flags: uninsdeletevalue
Root: HKA; Subkey: "Software\Classes\.psd\OpenWithProgids"; ValueType: string; ValueName: "XingTu.PSD"; ValueData: ""; Flags: uninsdeletevalue
Root: HKA; Subkey: "Software\Classes\.ai\OpenWithProgids"; ValueType: string; ValueName: "XingTu.AI"; ValueData: ""; Flags: uninsdeletevalue
Root: HKA; Subkey: "Software\Classes\.pdf\OpenWithProgids"; ValueType: string; ValueName: "XingTu.PDF"; ValueData: ""; Flags: uninsdeletevalue

Root: HKA; Subkey: "Software\Classes\Applications\XingTu.exe\SupportedTypes"; ValueType: string; ValueName: ".jpg"; ValueData: ""
Root: HKA; Subkey: "Software\Classes\Applications\XingTu.exe\SupportedTypes"; ValueType: string; ValueName: ".jpeg"; ValueData: ""
Root: HKA; Subkey: "Software\Classes\Applications\XingTu.exe\SupportedTypes"; ValueType: string; ValueName: ".jpe"; ValueData: ""
Root: HKA; Subkey: "Software\Classes\Applications\XingTu.exe\SupportedTypes"; ValueType: string; ValueName: ".jfif"; ValueData: ""
Root: HKA; Subkey: "Software\Classes\Applications\XingTu.exe\SupportedTypes"; ValueType: string; ValueName: ".png"; ValueData: ""
Root: HKA; Subkey: "Software\Classes\Applications\XingTu.exe\SupportedTypes"; ValueType: string; ValueName: ".webp"; ValueData: ""
Root: HKA; Subkey: "Software\Classes\Applications\XingTu.exe\SupportedTypes"; ValueType: string; ValueName: ".gif"; ValueData: ""
Root: HKA; Subkey: "Software\Classes\Applications\XingTu.exe\SupportedTypes"; ValueType: string; ValueName: ".bmp"; ValueData: ""
Root: HKA; Subkey: "Software\Classes\Applications\XingTu.exe\SupportedTypes"; ValueType: string; ValueName: ".tif"; ValueData: ""
Root: HKA; Subkey: "Software\Classes\Applications\XingTu.exe\SupportedTypes"; ValueType: string; ValueName: ".tiff"; ValueData: ""
Root: HKA; Subkey: "Software\Classes\Applications\XingTu.exe\SupportedTypes"; ValueType: string; ValueName: ".ico"; ValueData: ""
Root: HKA; Subkey: "Software\Classes\Applications\XingTu.exe\SupportedTypes"; ValueType: string; ValueName: ".psd"; ValueData: ""
Root: HKA; Subkey: "Software\Classes\Applications\XingTu.exe\SupportedTypes"; ValueType: string; ValueName: ".ai"; ValueData: ""
Root: HKA; Subkey: "Software\Classes\Applications\XingTu.exe\SupportedTypes"; ValueType: string; ValueName: ".pdf"; ValueData: ""

; 4) Windows 10/11 "Default apps" listing.
Root: HKA; Subkey: "Software\XingTu\Capabilities"; ValueType: string; ValueName: "ApplicationName"; ValueData: "星图"; Flags: uninsdeletekey
Root: HKA; Subkey: "Software\XingTu\Capabilities"; ValueType: string; ValueName: "ApplicationDescription"; ValueData: "星图 · 把每一帧，收进星河。本地看图工具"
Root: HKA; Subkey: "Software\XingTu\Capabilities"; ValueType: string; ValueName: "ApplicationIcon"; ValueData: "{app}\XingTu.exe,0"
Root: HKA; Subkey: "Software\XingTu\Capabilities\FileAssociations"; ValueType: string; ValueName: ".jpg"; ValueData: "XingTu.Image"
Root: HKA; Subkey: "Software\XingTu\Capabilities\FileAssociations"; ValueType: string; ValueName: ".jpeg"; ValueData: "XingTu.Image"
Root: HKA; Subkey: "Software\XingTu\Capabilities\FileAssociations"; ValueType: string; ValueName: ".jpe"; ValueData: "XingTu.Image"
Root: HKA; Subkey: "Software\XingTu\Capabilities\FileAssociations"; ValueType: string; ValueName: ".jfif"; ValueData: "XingTu.Image"
Root: HKA; Subkey: "Software\XingTu\Capabilities\FileAssociations"; ValueType: string; ValueName: ".png"; ValueData: "XingTu.Image"
Root: HKA; Subkey: "Software\XingTu\Capabilities\FileAssociations"; ValueType: string; ValueName: ".webp"; ValueData: "XingTu.Image"
Root: HKA; Subkey: "Software\XingTu\Capabilities\FileAssociations"; ValueType: string; ValueName: ".gif"; ValueData: "XingTu.Image"
Root: HKA; Subkey: "Software\XingTu\Capabilities\FileAssociations"; ValueType: string; ValueName: ".bmp"; ValueData: "XingTu.Image"
Root: HKA; Subkey: "Software\XingTu\Capabilities\FileAssociations"; ValueType: string; ValueName: ".tif"; ValueData: "XingTu.Image"
Root: HKA; Subkey: "Software\XingTu\Capabilities\FileAssociations"; ValueType: string; ValueName: ".tiff"; ValueData: "XingTu.Image"
Root: HKA; Subkey: "Software\XingTu\Capabilities\FileAssociations"; ValueType: string; ValueName: ".ico"; ValueData: "XingTu.Image"
Root: HKA; Subkey: "Software\XingTu\Capabilities\FileAssociations"; ValueType: string; ValueName: ".psd"; ValueData: "XingTu.PSD"
Root: HKA; Subkey: "Software\XingTu\Capabilities\FileAssociations"; ValueType: string; ValueName: ".ai"; ValueData: "XingTu.AI"
Root: HKA; Subkey: "Software\XingTu\Capabilities\FileAssociations"; ValueType: string; ValueName: ".pdf"; ValueData: "XingTu.PDF"
Root: HKA; Subkey: "Software\RegisteredApplications"; ValueType: string; ValueName: "XingTu"; ValueData: "Software\XingTu\Capabilities"; Flags: uninsdeletevalue

; 5) App Paths for the Run dialog / shell.
Root: HKA; Subkey: "Software\Microsoft\Windows\CurrentVersion\App Paths\XingTu.exe"; ValueType: string; ValueName: ""; ValueData: "{app}\XingTu.exe"; Flags: uninsdeletekey
Root: HKA; Subkey: "Software\Microsoft\Windows\CurrentVersion\App Paths\XingTu.exe"; ValueType: string; ValueName: "Path"; ValueData: "{app}"
#endif

[UninstallDelete]
Type: filesandordirs; Name: "{localappdata}\XingTu"
