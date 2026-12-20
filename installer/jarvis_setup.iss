; Inno Setup 6 script for JARVIS Desktop (per-user installer, no admin required).
;
; Compile with:
;   "C:\Program Files (x86)\Inno Setup 6\ISCC.exe" /DMyAppVersion=1.0.0 installer\jarvis_setup.iss

#ifndef MyAppVersion
  #define MyAppVersion "1.0.0"
#endif

#define MyAppName "Jarvis"
#define MyAppPublisher "JARVIS"
#define MyAppExeName "Jarvis.exe"
#define MyAppDataDirName "Jarvis"
#define MyRunRegKey "Software\Microsoft\Windows\CurrentVersion\Run"
#define MyRunValueName "JarvisAssistant"

[Setup]
; Fixed AppId GUID ensures future versions upgrade cleanly in place
; without overwriting user data stored in %LOCALAPPDATA%\Jarvis.
AppId={{7E4A9D2C-6B18-4F3A-9C51-2D8E0F4B7A63}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} {#MyAppVersion}
AppPublisher={#MyAppPublisher}
DefaultDirName={localappdata}\Programs\{#MyAppName}
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
AllowNoIcons=yes

; Per-user install: zero UAC / Administrator password prompt
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog

OutputDir=..\release
OutputBaseFilename=Jarvis-Setup-{#MyAppVersion}
SetupIconFile=..\pc_agent\assets\jarvis.ico
UninstallDisplayIcon={app}\{#MyAppExeName}
UninstallDisplayName={#MyAppName}

Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
CloseApplications=yes
RestartApplications=no

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
; Bundle the PyInstaller --onedir build output cleanly
Source: "..\dist\Jarvis\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; IconFilename: "{app}\{#MyAppExeName}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; IconFilename: "{app}\{#MyAppExeName}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "{cm:LaunchProgram,{#StringChange(MyAppName, '&', '&&')}}"; Flags: nowait postinstall skipifsilent

[Code]
procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  DataDir: string;
begin
  if CurUninstallStep = usPostUninstall then
  begin
    { Remove user-level HKCU auto-start entry if enabled }
    RegDeleteValue(HKCU, '{#MyRunRegKey}', '{#MyRunValueName}');

    { Ask before deleting user data stored in %LOCALAPPDATA%\Jarvis (default: No) }
    DataDir := ExpandConstant('{localappdata}\{#MyAppDataDirName}');
    if (not UninstallSilent) and DirExists(DataDir) then
    begin
      if MsgBox(
        'Do you also want to delete your personal Jarvis data (settings, memory database, logs, and ProjectFiles) in:' + #13#10 + #13#10 + DataDir + #13#10 + #13#10 + 'Choose No to keep your data for a future reinstall or upgrade.',
        mbConfirmation,
        MB_YESNO or MB_DEFBUTTON2
      ) = IDYES then
      begin
        DelTree(DataDir, True, True, True);
      end;
    end;
  end;
end;
