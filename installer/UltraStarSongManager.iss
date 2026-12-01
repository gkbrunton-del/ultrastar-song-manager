; Inno Setup script for UltraStar Song Manager (built by .github/workflows/release.yml).
;
; The Setup program is small: it copies the app's Python files, then runs
; installer\install.ps1, which downloads Python 3.11 and the libraries into the
; app folder (the CUDA build of PyTorch when there is a suitable NVIDIA card).
; No admin rights needed; everything goes to %LOCALAPPDATA%\Programs.
;
; Build by hand:  iscc /DAppVersion=1.2.3 /DSrcDir=<exported source> installer\UltraStarSongManager.iss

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
Source: "{#SrcDir}\LICENSE"; DestDir: "{app}"; Flags: ignoreversion

[InstallDelete]
; old program files from an earlier version (the libraries in .venv are kept and updated)
Type: filesandordirs; Name: "{app}\ultrastar"

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\run.bat"; WorkingDir: "{app}"; IconFilename: "{app}\.venv\Scripts\pythonw.exe"; Flags: runminimized
Name: "{autoprograms}\{#AppName} - repair or update libraries"; Filename: "{app}\Install.bat"; WorkingDir: "{app}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\run.bat"; WorkingDir: "{app}"; IconFilename: "{app}\.venv\Scripts\pythonw.exe"; Flags: runminimized; Tasks: desktopicon

[Run]
; the console window shows the download progress; it can take 10-30 minutes
Filename: "powershell.exe"; Parameters: "-NoProfile -ExecutionPolicy Bypass -File ""{app}\installer\install.ps1"" -NoShortcuts -FromSetup -Torch {code:TorchChoice}"; WorkingDir: "{app}"; StatusMsg: "Downloading Python and the AI libraries (up to 3 GB). This can take a while; progress shows in the console window..."; Flags: waituntilterminated
Filename: "{app}\run.bat"; WorkingDir: "{app}"; Description: "Start {#AppName} now"; Flags: postinstall nowait skipifsilent shellexec runminimized

[UninstallRun]
; on PCs where uv's Python couldn't be used, install.ps1 put python.org's Python in .tools
Filename: "{app}\.tools\python-3.11.9-amd64.exe"; Parameters: "/uninstall /quiet"; Flags: skipifdoesntexist runhidden waituntilterminated; RunOnceId: "PythonOrg"

[UninstallDelete]
; the private Python and libraries the installer downloaded, and Python's caches
Type: filesandordirs; Name: "{app}\.venv"
Type: filesandordirs; Name: "{app}\.tools"
Type: filesandordirs; Name: "{app}\ultrastar"
Type: filesandordirs; Name: "{app}\__pycache__"

[Code]
function TorchChoice(Param: String): String;
begin
  if WizardIsTaskSelected('cpuonly') then
    Result := 'cpu'
  else
    Result := 'auto';
end;
