; Inno Setup script for Bandcamp Mini Player (PyInstaller onedir dist)
; Compile with Build_Inno_Installer.bat or:
;   "C:\Program Files (x86)\Inno Setup 6\ISCC.exe" installer\BeniBandcampPlayer.iss

#define MyAppName "Bandcamp Mini Player"
#define MyAppVersion "4.2.1"
#define MyAppVersionFull "4.2.1.0"
#define MyAppPublisher "bshurikan"
#define MyAppURL "https://github.com/bshurikan/Bandcamp-Mini-Player"
; Packaged launcher basename still matches the PyInstaller onedir output this release.
#define MyAppExeName "Beni's Bandcamp Player.exe"
#define MyAppSetupFileBase "BandcampMiniPlayer-Setup-4.2.1"
; Relative to this .iss file (installer\) — dist folder name follows packaged exe branding.
#define DistDir "..\dist\Beni's Bandcamp Player"
#define MyAppAssocName MyAppName
#define MyAppAssocExt ".bbp"
#define MyAppAssocKey StringChange(MyAppAssocName, " ", "") + MyAppAssocExt

[Setup]
; NOTE: Keep AppId stable across releases so upgrades replace the same install.
AppId={{8F4E2A91-3C56-4D7B-9E1F-2A0B9C8D7E6F}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} {#MyAppVersion}
AppPublisher={#MyAppPublisher}
AppPublisherURL={#MyAppURL}
AppSupportURL={#MyAppURL}/issues
AppUpdatesURL={#MyAppURL}/releases
; Per-user install (Discord-style): no UAC, writable folder for settings.json / Playlists / Logs / helper exes.
; Do NOT use {autopf} (Program Files) — this app writes beside the install dir at runtime.
DefaultDirName={localappdata}\{#MyAppName}
; Show destination page but default to LocalAppData with advanced opt-in for custom paths.
DisableDirPage=no
DefaultGroupName={#MyAppName}
AllowNoIcons=yes
LicenseFile=..\EULA.txt
OutputDir=..\dist\installer
OutputBaseFilename={#MyAppSetupFileBase}
SetupIconFile=..\Logo\icon.ico
UninstallDisplayIcon={app}\{#MyAppExeName}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog commandline
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=6.1sp1
CloseApplications=force
CloseApplicationsFilter=*.exe,*.dll
ChangesAssociations=no
; Start menu folder is not chosen on a separate wizard page — use the startmenu task on Additional Tasks.
DisableProgramGroupPage=yes
DisableWelcomePage=no
UsePreviousAppDir=yes
; Large PyInstaller folder — show install progress
ShowComponentSizes=no

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Messages]
WizardSelectDir=Install Location
SelectDirDesc=%n
SelectDirLabel3=Bandcamp Mini Player will be installed in the following folder:

[Tasks]
Name: "startmenu"; Description: "Create Start menu shortcuts"; GroupDescription: "{cm:AdditionalIcons}"
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"
Name: "safemodedesktopicon"; Description: "Create a desktop shortcut for Safe Mode for {#MyAppName}"; GroupDescription: "{cm:AdditionalIcons}"

[Files]
; Entire PyInstaller onedir output (exe + _internal + app files copied by copy_app_to_dist.py).
; Excludes runtime files that appear if the dist exe was launched in-place during smoke tests.
Source: "{#DistDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs; Excludes: "settings.json,~settings.json,settings.json.*,launcher_settings.json,update_status.json,update_download_flag.json,bandcamp_session.json,bandcamp_session*.json,results.sqlite,results.sqlite-*,album_theme_cache.json,tralbum_ids_cache.json,bandcamp_vanity_redirect_cache.json,.library_index_cache.json,.facet_index_*,instance.lock,*.lock,Playlists,Playlists\*,~Playlists,~Playlists\*,Backups,Backups\*,~Backups,~Backups\*,Logs,Logs\*,cover_art,cover_art\*,thumbnails,thumbnails\*,artist_thumbs,artist_thumbs\*,artist_bio,artist_bio\*,webengine_storage,webengine_storage\*"
; Runtime user files remain in {app} across upgrades because Inno only overwrites packaged files.

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: startmenu
Name: "{group}\Safe Mode for {#MyAppName}"; Filename: "{app}\Launch_Safe_Mode.bat"; IconFilename: "{app}\Logo\icon.ico"; WorkingDir: "{app}"; Tasks: startmenu
Name: "{group}\{cm:UninstallProgram,{#MyAppName}}"; Filename: "{uninstallexe}"; Tasks: startmenu
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon
Name: "{autodesktop}\Safe Mode for {#MyAppName}"; Filename: "{app}\Launch_Safe_Mode.bat"; IconFilename: "{app}\Logo\icon.ico"; WorkingDir: "{app}"; Tasks: safemodedesktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "{cm:LaunchProgram,{#StringChange(MyAppName, '&', '&&')}}"; Flags: nowait postinstall skipifsilent

; Dist folder is validated at compile time by [Files] Source entries.
; Display name has no apostrophe. Legacy install folder Beni''s still referenced for upgrades/uninstall purge.

[Code]
var
  UninstallRemoveData: Boolean;
  DirPageWarningLabel: TLabel;
  DirPageAdvancedCheck: TNewCheckBox;

procedure DirPageAdvancedCheckClick(Sender: TObject);
begin
  WizardForm.DirEdit.Enabled := DirPageAdvancedCheck.Checked;
  WizardForm.DirBrowseButton.Enabled := DirPageAdvancedCheck.Checked;
  DirPageWarningLabel.Visible := DirPageAdvancedCheck.Checked;
  if not DirPageAdvancedCheck.Checked then
    WizardForm.DirEdit.Text := ExpandConstant('{localappdata}\Bandcamp Mini Player');
end;

procedure InitializeWizard;
var
  BrowseLabelH: Integer;
begin
  BrowseLabelH := WizardForm.SelectDirBrowseLabel.Height + ScaleY(4);
  WizardForm.SelectDirBrowseLabel.Visible := False;
  WizardForm.SelectDirBrowseLabel.Height := 0;
  WizardForm.DirEdit.Top := WizardForm.DirEdit.Top - BrowseLabelH;
  WizardForm.DirBrowseButton.Top := WizardForm.DirBrowseButton.Top - BrowseLabelH;

  WizardForm.DirEdit.Enabled := False;
  WizardForm.DirBrowseButton.Enabled := False;

  DirPageAdvancedCheck := TNewCheckBox.Create(WizardForm);
  DirPageAdvancedCheck.Parent := WizardForm.DirEdit.Parent;
  DirPageAdvancedCheck.Left := WizardForm.DirEdit.Left;
  DirPageAdvancedCheck.Top := WizardForm.DirEdit.Top + WizardForm.DirEdit.Height + ScaleY(12);
  DirPageAdvancedCheck.Width := WizardForm.DirEdit.Width;
  DirPageAdvancedCheck.Height := ScaleY(17);
  DirPageAdvancedCheck.Caption := 'Choose different location (advanced)';
  DirPageAdvancedCheck.Checked := False;
  DirPageAdvancedCheck.OnClick := @DirPageAdvancedCheckClick;

  DirPageWarningLabel := TLabel.Create(WizardForm);
  DirPageWarningLabel.Parent := WizardForm.DirEdit.Parent;
  DirPageWarningLabel.Left := WizardForm.DirEdit.Left;
  DirPageWarningLabel.Top := DirPageAdvancedCheck.Top + DirPageAdvancedCheck.Height + ScaleY(4);
  DirPageWarningLabel.Width := WizardForm.DirEdit.Width;
  DirPageWarningLabel.AutoSize := False;
  DirPageWarningLabel.WordWrap := True;
  DirPageWarningLabel.Height := ScaleY(32);
  DirPageWarningLabel.Caption :=
    'Warning: Default …\AppData\ location recommended (Read only locations like' + #13#10 +
    '…\Program Files\ may cause issues with app updates and data management).';
  DirPageWarningLabel.Font.Color := $000080FF;
  DirPageWarningLabel.Visible := False;
end;

const
  UninstallRegKey =
    'Software\Microsoft\Windows\CurrentVersion\Uninstall\' +
    '{8F4E2A91-3C56-4D7B-9E1F-2A0B9C8D7E6F}_is1';
  UninstallUiSwitch = '/BBPUNINSTALLUI';

function CmdLineParamExists(const Param: String): Boolean;
var
  I: Integer;
begin
  Result := False;
  for I := 1 to ParamCount do
    if CompareText(ParamStr(I), Param) = 0 then
      Result := True;
end;

procedure PatchUninstallStringForCustomUi;
var
  S: String;
begin
  if RegQueryStringValue(HKCU, UninstallRegKey, 'UninstallString', S) then
  begin
    if Pos('/SILENT', UpperCase(S)) = 0 then
      S := S + ' /SILENT';
    if Pos(UpperCase(UninstallUiSwitch), UpperCase(S)) = 0 then
      S := S + ' ' + UninstallUiSwitch;
    RegWriteStringValue(HKCU, UninstallRegKey, 'UninstallString', S);
  end;
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if CurStep = ssPostInstall then
    PatchUninstallStringForCustomUi;
end;

function LocalLegacyAppDir: String;
begin
  Result := ExpandConstant('{localappdata}') + '\Beni''s Bandcamp Player';
end;

function LocalAppDir: String;
begin
  Result := ExpandConstant('{localappdata}') + '\Bandcamp Mini Player';
end;

function LocalBandcampToolsDir: String;
begin
  Result := ExpandConstant('{localappdata}') + '\Bandcamp Tools';
end;

function RoamingBandcampToolsDir: String;
begin
  Result := ExpandConstant('{userappdata}') + '\Bandcamp Tools';
end;

function TryDeleteDir(const Dir: String): Boolean;
begin
  Result := True;
  if Dir = '' then
    Exit;
  if not DirExists(Dir) then
    Exit;
  if not DelTree(Dir, True, True, True) then
  begin
    Result := False;
    Log('Failed to remove directory: ' + Dir);
  end
  else
    Log('Removed directory: ' + Dir);
end;

procedure PurgeUserData;
begin
  TryDeleteDir(LocalAppDir);
  TryDeleteDir(LocalLegacyAppDir);
  TryDeleteDir(LocalBandcampToolsDir);
  TryDeleteDir(RoamingBandcampToolsDir);
end;

function ShouldPurgeUserData: Boolean;
begin
  Result := UninstallRemoveData;
end;

function AskUninstallWithOptionalDataRemoval: Boolean;
var
  Form: TSetupForm;
  IntroLabel, RemoveDataLabel: TLabel;
  RemoveDataCheck: TNewCheckBox;
  OkButton, CancelButton: TNewButton;
  FormWidth, FormHeight, Pad, InnerW, BtnW, BtnGap, BtnRowW, BtnH: Integer;
  IntroH, CheckTop, CheckRowH, CheckLblLeft, BtnTop: Integer;
begin
  Result := False;
  { Layout sizes are client pixels. Create at 0,0 then assign ClientWidth/Height so the frame hugs content. }
  Pad := ScaleX(16);
  BtnW := ScaleX(88);
  BtnGap := ScaleX(12);
  BtnH := ScaleY(23);
  BtnRowW := BtnW + BtnW + BtnGap;
  FormWidth := ScaleX(322);
  InnerW := FormWidth - (Pad * 2);
  IntroH := ScaleY(36);
  CheckTop := Pad + IntroH + ScaleY(10);
  CheckRowH := ScaleY(32);
  CheckLblLeft := Pad + ScaleX(22);
  BtnTop := CheckTop + CheckRowH + ScaleY(12);
  FormHeight := BtnTop + BtnH + ScaleY(10);
  Form := CreateCustomForm(0, 0, False, False);
  Form.ClientWidth := FormWidth;
  Form.ClientHeight := FormHeight;
  Form.Position := poScreenCenter;
  Form.BorderStyle := bsDialog;
  Form.Caption := 'Uninstall Bandcamp Mini Player';

  IntroLabel := TLabel.Create(Form);
  IntroLabel.Parent := Form;
  IntroLabel.Left := Pad;
  IntroLabel.Top := Pad;
  IntroLabel.Width := InnerW;
  IntroLabel.Height := IntroH;
  IntroLabel.AutoSize := False;
  IntroLabel.WordWrap := True;
  IntroLabel.Caption :=
    FmtMessage(SetupMessage(msgConfirmUninstall), ['Bandcamp Mini Player']);

  RemoveDataCheck := TNewCheckBox.Create(Form);
  RemoveDataCheck.Parent := Form;
  RemoveDataCheck.Left := Pad;
  RemoveDataCheck.Top := CheckTop + ScaleY(8);
  RemoveDataCheck.Width := ScaleX(17);
  RemoveDataCheck.Height := ScaleY(17);
  RemoveDataCheck.Caption := '';

  RemoveDataLabel := TLabel.Create(Form);
  RemoveDataLabel.Parent := Form;
  RemoveDataLabel.Left := CheckLblLeft;
  RemoveDataLabel.Top := CheckTop;
  RemoveDataLabel.Width := FormWidth - CheckLblLeft - Pad;
  RemoveDataLabel.Height := CheckRowH;
  RemoveDataLabel.AutoSize := False;
  RemoveDataLabel.WordWrap := True;
  RemoveDataLabel.Caption :=
    'Also remove my saved data (settings, playlists, cover art, logs, and cache)';

  OkButton := TNewButton.Create(Form);
  OkButton.Parent := Form;
  OkButton.Caption := 'Uninstall';
  OkButton.ModalResult := mrOk;
  OkButton.Default := True;
  OkButton.Width := BtnW;
  OkButton.Height := BtnH;
  OkButton.Top := BtnTop;
  OkButton.Left := (FormWidth - BtnRowW) div 2;

  CancelButton := TNewButton.Create(Form);
  CancelButton.Parent := Form;
  CancelButton.Caption := 'Cancel';
  CancelButton.ModalResult := mrCancel;
  CancelButton.Cancel := True;
  CancelButton.Width := BtnW;
  CancelButton.Height := BtnH;
  CancelButton.Top := BtnTop;
  CancelButton.Left := OkButton.Left + BtnW + BtnGap;

  if Form.ShowModal = mrOk then
  begin
    UninstallRemoveData := RemoveDataCheck.Checked;
    Result := True;
  end;
end;

function InitializeUninstall: Boolean;
var
  ResultCode: Integer;
begin
  UninstallRemoveData := ExpandConstant('{param:REMOVEDATA|}') = '1';
  if UninstallRemoveData then
  begin
    Result := True;
    Exit;
  end;

  { Manual unins000.exe (no /SILENT): relaunch once so we can skip the built-in confirm. }
  if (not UninstallSilent) and (not CmdLineParamExists(UninstallUiSwitch)) then
  begin
    ShellExec(
      '', ExpandConstant('{uninstallexe}'),
      '/SILENT ' + UninstallUiSwitch, '', SW_SHOWNORMAL, ewNoWait, ResultCode);
    Result := False;
    Exit;
  end;

  { True silent uninstall (no custom UI switch) — no prompts. }
  if UninstallSilent and (not CmdLineParamExists(UninstallUiSwitch)) then
  begin
    Result := True;
    Exit;
  end;

  Result := AskUninstallWithOptionalDataRemoval;
end;

procedure ShowUninstallCompleteMessage;
var
  Msg: String;
begin
  Msg := FmtMessage(SetupMessage(msgUninstalledAll), ['Bandcamp Mini Player']);
  if ShouldPurgeUserData then
    Msg :=
      Msg + #13#10#13#10 +
      'Your saved settings, playlists, and cache were also removed.';
  MsgBox(Msg, mbInformation, MB_OK);
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if (CurUninstallStep = usPostUninstall) and ShouldPurgeUserData then
    PurgeUserData;

  { /SILENT also hides the built-in uninstall-complete message — show our own for custom UI runs. }
  if (CurUninstallStep = usDone) and CmdLineParamExists(UninstallUiSwitch) then
    ShowUninstallCompleteMessage;
end;
