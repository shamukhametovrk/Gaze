#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif
#ifndef AppGuid
  #define AppGuid "67E9206A-0C2F-4F85-9F3E-41C6E5B02E55"
#endif
#ifndef AgentExe
  #define AgentExe "dist\Gaze.exe"
#endif
#ifndef LauncherExe
  #define LauncherExe "dist\GazeLauncher.exe"
#endif
#ifndef UpdateExe
  #define UpdateExe "dist\GazeUpdate.exe"
#endif
#ifndef OutputDir
  #define OutputDir "dist"
#endif
#ifndef OutputBaseFilename
  #define OutputBaseFilename "Gaze-Setup-" + AppVersion + "-x64"
#endif

[Setup]
AppId={#AppGuid}
AppName=Gaze Windows Agent
AppVersion={#AppVersion}
AppPublisher=Gaze
DefaultDirName={localappdata}\Programs\Gaze
DefaultGroupName=Gaze
PrivilegesRequired=lowest
OutputDir={#OutputDir}
OutputBaseFilename={#OutputBaseFilename}
ArchitecturesInstallIn64BitMode=x64
ArchitecturesAllowed=x64
UninstallDisplayIcon={app}\GazeLauncher.exe
DisableProgramGroupPage=yes
CloseApplications=yes
RestartApplications=no
Compression=lzma2
SolidCompression=yes
WizardStyle=modern

[Tasks]
Name: "autostart"; Description: "Start Gaze when I sign in to Windows"; GroupDescription: "Startup:"; Flags: checkedonce

[Files]
Source: "{#LauncherExe}"; DestDir: "{app}"; DestName: "GazeLauncher.exe"; Flags: ignoreversion
Source: "{#UpdateExe}"; DestDir: "{app}"; DestName: "GazeUpdate.exe"; Flags: ignoreversion
Source: "{#AgentExe}"; DestDir: "{app}\versions\{#AppVersion}"; DestName: "Gaze.exe"; Flags: ignoreversion

[Icons]
Name: "{autoprograms}\Gaze"; Filename: "{app}\GazeLauncher.exe"

[Registry]
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "GazeWindowsAgent"; ValueData: """{app}\GazeLauncher.exe"" --background"; Tasks: autostart; Flags: uninsdeletevalue

[Run]
Filename: "{app}\GazeLauncher.exe"; Description: "Launch Gaze"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
Type: filesandordirs; Name: "{app}\versions"
Type: files; Name: "{app}\current.json"
Type: files; Name: "{app}\fallback.json"
Type: files; Name: "{app}\update-journal.json"
Type: files; Name: "{app}\.update-health-*.txt"
Type: files; Name: "{app}\*.tmp"

[Code]
var
  RemoveUserData: Boolean;

function InitializeSetup(): Boolean;
var
  ResultCode: Integer;
  ExistingDir: String;
begin
  ExistingDir := ExpandConstant('{localappdata}\Programs\Gaze');
  RegQueryStringValue(HKCU,
    'Software\Microsoft\Windows\CurrentVersion\Uninstall\{#AppGuid}_is1',
    'InstallLocation', ExistingDir);
  if FileExists(ExistingDir + '\GazeLauncher.exe') then begin
    if MsgBox('Gaze is already installed. Open it to check for updates?', mbConfirmation, MB_YESNO) = IDYES then
      ShellExec('', ExistingDir + '\GazeLauncher.exe', '', '', SW_SHOWNORMAL, ewNoWait, ResultCode);
    Result := False;
  end else
    Result := True;
end;

procedure CurStepChanged(CurStep: TSetupStep);
var
  SettingsPath: String;
  CurrentPath: String;
  AutoStartValue: String;
begin
  if CurStep = ssPostInstall then begin
    CurrentPath := ExpandConstant('{app}\current.json');
    if not FileExists(CurrentPath) then
      SaveStringToFile(CurrentPath, '{"version":"{#AppVersion}"}', False);
    SettingsPath := ExpandConstant('{localappdata}\Gaze\settings.json');
    if not FileExists(SettingsPath) then begin
      ForceDirectories(ExtractFileDir(SettingsPath));
      AutoStartValue := 'false';
      if WizardIsTaskSelected('autostart') then
        AutoStartValue := 'true';
      SaveStringToFile(SettingsPath, '{"autostart":' + AutoStartValue + '}', False);
    end;
  end;
end;

function InitializeUninstall(): Boolean;
var
  ResultCode: Integer;
begin
  RemoveUserData := False;
  if not UninstallSilent then begin
    if MsgBox('Remove Gaze? The local settings, session, and queued activity will be kept.', mbConfirmation, MB_OKCANCEL) <> IDOK then begin
      Result := False;
      exit;
    end;
    if MsgBox('Also delete local settings, saved session, and queued activity? Unsaved queued intervals will be lost.', mbConfirmation, MB_YESNO) = IDYES then begin
      if MsgBox('Permanently delete all local Gaze data, including unsent activity?', mbConfirmation, MB_YESNO) <> IDYES then begin
        Result := False;
        exit;
      end;
      RemoveUserData := True;
    end;
  end;
  if not Exec(ExpandConstant('{app}\GazeUpdate.exe'), '--shutdown', ExpandConstant('{app}'), SW_HIDE,
              ewWaitUntilTerminated, ResultCode) or (ResultCode <> 0) then begin
    MsgBox('Gaze could not close cleanly. Close it from the notification area and run uninstall again. No files or user data were removed.', mbError, MB_OK);
    Result := False;
    exit;
  end;
  Result := True;
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if (CurUninstallStep = usPostUninstall) and RemoveUserData then
    DelTree(ExpandConstant('{localappdata}\Gaze'), True, True, True);
end;
