; Inno Setup script for UltraStar Song Manager (built by .github/workflows/release.yml).
;
; The Setup program is small: it copies the app's Python files, then runs
; installer\install.ps1, which downloads Python 3.11 and the libraries into the
; app folder (the CUDA build of PyTorch when there is a suitable NVIDIA card).
; No admin rights needed; everything goes to %LOCALAPPDATA%\Programs.
;
; Build by hand:  iscc /DAppVersion=1.2.3 /DSrcDir=<exported source> installer\UltraStarSongManager.iss

#if VER < EncodeVer(6, 3, 0)
  #error Inno Setup 6.3 or newer is needed (ExecAndLogOutput)
#endif
#define AppName "UltraStar Song Manager"
#ifndef AppVersion
  #define AppVersion "0.0.0-dev"
#endif
#ifndef SrcDir
  #define SrcDir ".."
#endif
#ifndef OutDir
  #define OutDir "..\dist"
#endif

[Setup]
AppId={{6F0E2C1A-6C2B-4B8D-9E53-2B8F2E7C9A41}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher=UltraStar Song Manager
DefaultDirName={localappdata}\Programs\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
OutputDir={#OutDir}
OutputBaseFilename=UltraStarSongManager-Setup-{#AppVersion}
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
UninstallDisplayName={#AppName}
LicenseFile={#SrcDir}\LICENSE
InfoBeforeFile={#SrcDir}\installer\before-install.txt

[Tasks]
Name: "desktopicon"; Description: "Create a &Desktop shortcut"; GroupDescription: "Shortcuts:"
Name: "cpuonly"; Description: "Don't use the NVIDIA graphics card (CPU only: smaller download, slower generating)"; GroupDescription: "Graphics card:"; Flags: unchecked

[Files]
Source: "{#SrcDir}\ultrastar\*"; DestDir: "{app}\ultrastar"; Flags: recursesubdirs ignoreversion; Excludes: "__pycache__\*,*.pyc"
Source: "{#SrcDir}\installer\*"; DestDir: "{app}\installer"; Flags: recursesubdirs ignoreversion; Excludes: "*.iss"
Source: "{#SrcDir}\ultrastar_song_manager.py"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#SrcDir}\ultrastar_maker.py"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#SrcDir}\compare_ultrastar.py"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#SrcDir}\run.bat"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#SrcDir}\Install.bat"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#SrcDir}\requirements.txt"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#SrcDir}\README.md"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#SrcDir}\USER_GUIDE.html"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#SrcDir}\LICENSE"; DestDir: "{app}"; Flags: ignoreversion

[InstallDelete]
; old program files from an earlier version (the libraries in .venv are kept and updated)
Type: filesandordirs; Name: "{app}\ultrastar"

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\run.bat"; WorkingDir: "{app}"; IconFilename: "{app}\.venv\Scripts\pythonw.exe"; Flags: runminimized
Name: "{autoprograms}\{#AppName} - repair or update libraries"; Filename: "{app}\Install.bat"; WorkingDir: "{app}"
Name: "{autoprograms}\{#AppName} - User Guide"; Filename: "{app}\USER_GUIDE.html"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\run.bat"; WorkingDir: "{app}"; IconFilename: "{app}\.venv\Scripts\pythonw.exe"; Flags: runminimized; Tasks: desktopicon

[Run]
; Python and the libraries are downloaded in CurStepChanged below (hidden, with a progress bar)
Filename: "{app}\run.bat"; WorkingDir: "{app}"; Description: "Start {#AppName} now"; Flags: postinstall nowait skipifsilent shellexec runminimized; Check: ComponentsOk
Filename: "{app}\USER_GUIDE.html"; Description: "Open the User Guide"; Flags: postinstall nowait skipifsilent shellexec unchecked

[UninstallRun]
; on PCs where uv's Python couldn't be used, install.ps1 put python.org's Python in .tools
Filename: "{app}\.tools\python-3.11.9-amd64.exe"; Parameters: "/uninstall /quiet"; Flags: skipifdoesntexist runhidden waituntilterminated; RunOnceId: "PythonOrg"

[UninstallDelete]
; the private Python and libraries the installer downloaded, and Python's caches
Type: filesandordirs; Name: "{app}\.venv"
Type: filesandordirs; Name: "{app}\.tools"
Type: filesandordirs; Name: "{app}\ultrastar"
Type: filesandordirs; Name: "{app}\__pycache__"
Type: files; Name: "{app}\install.log"

[Code]
// After the files are copied, installer\install.ps1 runs hidden and downloads
// Python and the libraries; its "@@ <percent> <text>" lines drive a progress
// page, every line goes to {app}\install.log, and a failure is shown in a box.
var
  ProgressPage: TOutputProgressWizardPage;
  LogFile, FailText, StepText: String;
  LastLines: TStringList;
  InstallOk: Boolean;

function TorchChoice(Param: String): String;
begin
  if WizardIsTaskSelected('cpuonly') then
    Result := 'cpu'
  else
    Result := 'auto';
end;

function ComponentsOk: Boolean;
begin
  Result := InstallOk;
end;

procedure InitializeWizard;
begin
  ProgressPage := CreateOutputProgressPage('Downloading the AI components',
    'Python, PyTorch, Whisper and the other libraries go into the app''s folder. ' +
    'This takes 5 to 30 minutes, depending on your connection.');
  LastLines := TStringList.Create;
end;

procedure InstallLog(const S: String; const Error, FirstLine: Boolean);
var
  Rest: String;
  Sp, Pct: Integer;
begin
  SaveStringToFile(LogFile, S + #13#10, True);
  if Copy(S, 1, 7) = '@@FAIL ' then
    FailText := Copy(S, 8, Length(S))
  else if Copy(S, 1, 3) = '@@ ' then
  begin
    Rest := Copy(S, 4, Length(S));
    Sp := Pos(' ', Rest);
    if Sp > 0 then
    begin
      Pct := StrToIntDef(Copy(Rest, 1, Sp - 1), -1);
      if Pct >= 0 then
        ProgressPage.SetProgress(Pct, 100);
      StepText := Copy(Rest, Sp + 1, Length(Rest));
      ProgressPage.SetText(StepText, '');
    end;
  end
  else if Trim(S) <> '' then
  begin
    ProgressPage.SetText(StepText, Trim(S));
    LastLines.Add(Trim(S));
    if LastLines.Count > 8 then
      LastLines.Delete(0);
  end;
end;

procedure CurStepChanged(CurStep: TSetupStep);
var
  ResultCode: Integer;
  Params, Msg: String;
begin
  if CurStep <> ssPostInstall then
    Exit;
  LogFile := ExpandConstant('{app}\install.log');
  SaveStringToFile(LogFile, '', False);
  FailText := '';
  StepText := 'Starting...';
  Params := '-NoProfile -ExecutionPolicy Bypass -File "' +
    ExpandConstant('{app}\installer\install.ps1') + '" -NoShortcuts -Gui -Torch ' +
    TorchChoice('');
  ProgressPage.SetText(StepText, '');
  ProgressPage.SetProgress(0, 100);
  ProgressPage.Show;
  try
    if not ExecAndLogOutput('powershell.exe', Params, ExpandConstant('{app}'), SW_HIDE,
                            ewWaitUntilTerminated, ResultCode, @InstallLog) then
      ResultCode := -1;
  finally
    ProgressPage.Hide;
  end;
  InstallOk := ResultCode = 0;
  if not InstallOk then
  begin
    if FailText = '' then
      FailText := LastLines.Text;
    Msg := 'The app was copied, but downloading its components did not finish:' + #13#10#13#10 +
      FailText + #13#10#13#10 +
      'Check the internet connection, then run "{#AppName} - repair or update libraries" ' +
      'from the Start menu (or Install.bat in ' + ExpandConstant('{app}') + ').' + #13#10 +
      'The full log is ' + LogFile + '.';
    SuppressibleMsgBox(Msg, mbError, MB_OK, IDOK);
  end;
end;
