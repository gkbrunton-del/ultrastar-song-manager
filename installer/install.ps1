<#
.SYNOPSIS
  Sets up UltraStar Song Manager: a private Python 3.11 and every library it
  needs, in the app's own folder. Nothing is installed system-wide.

.DESCRIPTION
  1. Gets uv (a fast Python installer, one small exe) into .tools\, unless uv
     is already on the PATH.
  2. Uses uv to download Python 3.11 into .tools\python (else uses a Python 3.11
     on the PC, else python.org's installer) and makes .venv with it.
  3. Installs PyTorch: the CUDA 12.6 build when the PC has an NVIDIA graphics
     card with a recent enough driver (much faster), else the CPU build.
  4. Installs the rest at the tested versions (installer\requirements-lock.txt).
  5. Checks that the app's libraries load, and makes Start menu / Desktop
     shortcuts (unless -NoShortcuts).

  Run it again at any time to repair or update the libraries (yt-dlp, which
  YouTube downloads depend on, is updated to the newest version each time).

.PARAMETER Torch
  auto (default): CUDA if an NVIDIA GPU is found, else CPU.  gpu / cpu: force.

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File installer\install.ps1
  powershell -ExecutionPolicy Bypass -File installer\install.ps1 -Torch cpu
#>
param(
    [ValidateSet("auto", "gpu", "cpu")] [string] $Torch = "auto",
    [switch] $NoShortcuts,
    [switch] $FromSetup,     # run by Install.bat-style console Setup: wait for a key on errors
    [switch] $Gui            # run hidden by the Setup program: "@@ <percent> <text>" lines
                             # drive its progress bar; never waits for a key
)

$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"      # Invoke-WebRequest is very slow with it
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

$App = Split-Path -Parent $PSScriptRoot
$Tools = Join-Path $App ".tools"
$Venv = Join-Path $App ".venv"
$Py = Join-Path $Venv "Scripts\python.exe"
$TorchVersion = "2.7.1"
$CudaIndex = "https://download.pytorch.org/whl/cu126"
$CpuIndex = "https://download.pytorch.org/whl/cpu"
$MinDriver = [version]"528.33"   # oldest Windows driver for CUDA 12.x builds
$PythonOrg = "3.11.9"              # fallback: python.org installer (last 3.11 with one)
$MinVramMb = 2800                # Whisper 'medium' + Demucs fit in 3 GB

function Say($text) { Write-Host $text -ForegroundColor Cyan }
function Step([int] $Percent, [string] $Text) {
    # progress for the Setup program's bar (a plain line in the console)
    if ($Gui) { Write-Host "@@ $Percent $Text" } else { Say $Text }
}
function Note($text) { Write-Host "  $text" }
function Fail($text) {
    Write-Host ""
    Write-Host "Setup could not finish: $text" -ForegroundColor Red
    Write-Host "Run Install.bat in $App to try again; the README's Troubleshooting section has more."
    if ($Gui) { Write-Host "@@FAIL $text" }
    elseif ($FromSetup) { Write-Host ""; Read-Host "Press Enter to close this window" | Out-Null }
    exit 1
}

function Find-Gpu {
    # -> @{Name; Driver; VramMb} of the first NVIDIA GPU, or $null
    $cmd = Get-Command nvidia-smi -ErrorAction SilentlyContinue
    if ($cmd) { $smi = $cmd.Source } else {
        $smi = Join-Path $env:ProgramFiles "NVIDIA Corporation\NVSMI\nvidia-smi.exe"
        if (-not (Test-Path $smi)) { return $null }
    }
    $ErrorActionPreference = "Continue"     # stderr from nvidia-smi is not fatal
    try {
        $line = & $smi --query-gpu=name,driver_version,memory.total `
            --format=csv,noheader,nounits 2>$null | Select-Object -First 1
    } catch { return $null }
    if (-not $line) { return $null }
    $f = $line -split ","
    if ($f.Count -lt 3) { return $null }
    try { $drv = [version]($f[1].Trim()) } catch { $drv = [version]"0.0" }
    return @{ Name = $f[0].Trim(); Driver = $drv; VramMb = [int]($f[2].Trim()) }
}

function Get-Uv {
    $onPath = Get-Command uv -ErrorAction SilentlyContinue
    if ($onPath) { return $onPath.Source }
    $uv = Join-Path $Tools "uv.exe"
    if (Test-Path $uv) { return $uv }
    New-Item -ItemType Directory -Force $Tools | Out-Null
    $zip = Join-Path $Tools "uv.zip"
    $url = "https://github.com/astral-sh/uv/releases/latest/download/uv-x86_64-pc-windows-msvc.zip"
    Note "downloading uv from $url"
    Invoke-WebRequest -UseBasicParsing -Uri $url -OutFile $zip
    Expand-Archive -Force $zip (Join-Path $Tools "uv-unpacked")
    $exe = Get-ChildItem (Join-Path $Tools "uv-unpacked") -Recurse -Filter uv.exe | Select-Object -First 1
    if (-not $exe) { Fail "the uv download had no uv.exe in it." }
    Copy-Item $exe.FullName $uv -Force
    Remove-Item -Recurse -Force $zip, (Join-Path $Tools "uv-unpacked")
    return $uv
}

function Invoke-Uv([string[]] $UvArgs) {
    & $script:Uv @UvArgs
    if ($LASTEXITCODE -ne 0) { Fail "uv $($UvArgs -join ' ') failed (exit code $LASTEXITCODE)." }
}

function Get-FolderMb([string] $Dir) {
    if (-not (Test-Path $Dir)) { return 0 }
    $sum = (Get-ChildItem $Dir -Recurse -File -ErrorAction SilentlyContinue |
            Measure-Object Length -Sum).Sum
    if (-not $sum) { return 0 }
    return [int]($sum / 1MB)
}

function Invoke-UvWatched([string[]] $UvArgs, [int] $From, [int] $To, [string] $What,
                          [int] $DownloadMb, [int] $ExpectMb) {
    # a long uv download: progress from how much uv's cache has grown (the
    # downloads plus their unpacked files, about $ExpectMb MB in all); uv itself
    # shows no progress when its output isn't a console
    $out = Join-Path $Tools "uv-out.txt"
    $err = Join-Path $Tools "uv-err.txt"
    $start = Get-FolderMb $env:UV_CACHE_DIR
    $argLine = ($UvArgs | ForEach-Object { if ($_ -match '[\s"]') { '"' + ($_ -replace '"', '\"') + '"' } else { $_ } }) -join " "
    $p = Start-Process -FilePath $script:Uv -ArgumentList $argLine -NoNewWindow -PassThru `
        -RedirectStandardOutput $out -RedirectStandardError $err
    $null = $p.Handle          # without this, Windows PowerShell loses the exit code
    $last = -1
    while (-not $p.WaitForExit(2000)) {
        $mb = [Math]::Max(0, (Get-FolderMb $env:UV_CACHE_DIR) - $start)
        # the download is most of the wait; unpacking (the rest of the growth) is quick
        $f = 0.9 * [Math]::Min(1.0, $mb / [double]$DownloadMb) +
             0.1 * [Math]::Min(1.0, [Math]::Max(0, $mb - $DownloadMb) / [double]($ExpectMb - $DownloadMb))
        $pct = $From + [int](($To - $From) * $f)
        if ($pct -ne $last -or $Gui) {
            Step $pct ("{0}... {1}%" -f $What, [int](100 * $f))
            $last = $pct
        }
    }
    $p.WaitForExit()
    Write-Host ("(uv's cache grew by {0:N0} MB)" -f ((Get-FolderMb $env:UV_CACHE_DIR) - $start))
    foreach ($f in @($out, $err)) {
        if (Test-Path $f) { Get-Content $f | ForEach-Object { Write-Host $_ }; Remove-Item $f -Force }
    }
    if ($p.ExitCode -ne 0) { Fail "uv $($UvArgs -join ' ') failed (exit code $($p.ExitCode))." }
}

function Get-PythonOrg {
    # python.org's installer, quietly, for this user only, into .tools\python311
    $dir = Join-Path $Tools "python311"
    $exe = Join-Path $dir "python.exe"
    if (Test-Path $exe) { return $exe }
    New-Item -ItemType Directory -Force $Tools | Out-Null
    $setup = Join-Path $Tools "python-$PythonOrg-amd64.exe"
    $url = "https://www.python.org/ftp/python/$PythonOrg/python-$PythonOrg-amd64.exe"
    Note "downloading Python $PythonOrg from $url"
    Invoke-WebRequest -UseBasicParsing -Uri $url -OutFile $setup
    $argList = @("/quiet", "InstallAllUsers=0", "TargetDir=`"$dir`"", "Include_launcher=0",
                 "InstallLauncherAllUsers=0", "PrependPath=0", "Shortcuts=0", "AssociateFiles=0",
                 "Include_doc=0", "Include_test=0", "Include_tcltk=1", "Include_pip=1")
    $p = Start-Process -FilePath $setup -ArgumentList $argList -Wait -PassThru
    if (-not (Test-Path $exe)) {
        Fail "Python's installer did not finish (exit code $($p.ExitCode)). If Python 3.11 is already installed on this PC, run Install.bat again."
    }
    return $exe
}

function Test-Tk([string] $Python) {
    $ErrorActionPreference = "Continue"
    & $Python -c "import tkinter, venv" *> $null
    $ok = $LASTEXITCODE -eq 0
    $ErrorActionPreference = "Stop"
    return $ok
}

function Test-Venv {
    # can uv use .venv?  (it can't when the venv points at a folder link Windows
    # refuses to follow: "untrusted mount point", os error 448)
    if (-not (Test-Path $Py)) { return $false }
    $ErrorActionPreference = "Continue"
    & $script:Uv pip list --python $Py *> $null
    $ok = $LASTEXITCODE -eq 0
    $ErrorActionPreference = "Stop"
    return $ok
}

function New-Venv {
    # The base Python, in order: uv's download (its real cpython-3.11.N folder, not
    # the cpython-3.11 folder link uv adds, which some PCs refuse to follow), a
    # Python 3.11 already on the PC, python.org's installer.  Each must have tkinter.
    # The venv is made by that Python itself (python -m venv --copies), so it points
    # at a real folder.
    $ErrorActionPreference = "Continue"
    & $script:Uv python install 3.11
    if ($LASTEXITCODE -ne 0) { Note "(uv's Python set-up reported a problem; looking for its files anyway)" }
    $ErrorActionPreference = "Stop"
    $cands = @()
    $managed = Join-Path $Tools "python"
    if (Test-Path $managed) {
        $cands += Get-ChildItem $managed -Directory -Filter "cpython-3.11.*-windows-x86_64-none" |
            Sort-Object { [version](($_.Name -split "-")[1]) } -Descending |
            ForEach-Object { Join-Path $_.FullName "python.exe" } | Where-Object { Test-Path $_ }
    }
    $ErrorActionPreference = "Continue"
    $sys = & $script:Uv python find 3.11 --python-preference only-system 2>$null
    $found = $LASTEXITCODE -eq 0
    $ErrorActionPreference = "Stop"
    if ($found -and $sys) { $cands += $sys.Trim() }
    $base = $cands | Where-Object { Test-Tk $_ } | Select-Object -First 1
    if (-not $base) { $base = Get-PythonOrg }
    Note "using $base"
    if (Test-Path $Venv) { Remove-Item -Recurse -Force $Venv }
    & $base -m venv --copies $Venv
    if ($LASTEXITCODE -ne 0 -or -not (Test-Path $Py)) { Fail "could not make the .venv folder." }
    if (-not (Test-Venv)) { Fail "the new .venv can't be used (see the messages above)." }
}

function New-Shortcut($Path, $Target, $Arguments, $Icon) {
    $sh = New-Object -ComObject WScript.Shell
    $s = $sh.CreateShortcut($Path)
    $s.TargetPath = $Target
    $s.Arguments = $Arguments
    $s.WorkingDirectory = $App
    $s.WindowStyle = 7                     # the console starts minimised
    if ($Icon) { $s.IconLocation = $Icon }
    $s.Save()
}

try {
    Write-Host ""
    Write-Host "UltraStar Song Manager setup" -ForegroundColor White
    Write-Host "Folder: $App"
    if (-not [Environment]::Is64BitOperatingSystem) { Fail "a 64-bit Windows is needed." }

    # everything uv downloads stays in the app folder, so removing it removes everything
    $env:UV_PYTHON_INSTALL_DIR = Join-Path $Tools "python"
    $env:UV_CACHE_DIR = Join-Path $Tools "cache"
    $env:UV_LINK_MODE = "copy"
    $env:UV_HTTP_TIMEOUT = "300"           # torch wheels are big
    $env:UV_PYTHON_INSTALL_BIN = "0"       # no python3.11.exe in ~\.local\bin
    $env:UV_PYTHON_INSTALL_REGISTRY = "0"  # and no Windows registry entry for it

    Step 2 "Getting uv..."
    $script:Uv = Get-Uv
    Note "using $script:Uv"

    Step 6 "Getting Python 3.11..."
    if (Test-Venv) {
        Note "already there"
    } else {
        New-Venv
    }

    Step 12 "Checking the graphics card..."
    $gpu = Find-Gpu
    $useGpu = $false
    if ($Torch -eq "gpu") {
        $useGpu = $true
    } elseif ($Torch -eq "auto" -and $gpu) {
        Note "found $($gpu.Name), driver $($gpu.Driver), $($gpu.VramMb) MB"
        if ($gpu.Driver -lt $MinDriver) {
            Note "the NVIDIA driver is older than ${MinDriver}: using the CPU build."
            Note "Update the driver (nvidia.com/drivers) and run Install.bat again for the faster GPU build."
        } elseif ($gpu.VramMb -lt $MinVramMb) {
            Note "this card has less than 3 GB of memory: using the CPU build."
        } else {
            $useGpu = $true
        }
    } elseif ($Torch -eq "auto") {
        Note "no NVIDIA graphics card found: using the CPU build (works, but generating takes longer)."
    }
    $index = if ($useGpu) { $CudaIndex } else { $CpuIndex }
    $build = if ($useGpu) { "CUDA 12.6 (GPU, about 2.5 GB download)" } else { "CPU (about 250 MB download)" }
    Note "installing torch $TorchVersion, $build"
    # --reinstall-package: switching between the GPU and CPU builds needs a real reinstall
    $torchDl = if ($useGpu) { 2600 } else { 260 }      # MB downloaded
    $torchMb = if ($useGpu) { 6500 } else { 1210 }     # cache growth: downloaded + unpacked
    Invoke-UvWatched @("pip", "install", "--python", $Py, "--index-url", $index,
                       "--reinstall-package", "torch", "--reinstall-package", "torchaudio",
                       "torch==$TorchVersion", "torchaudio==$TorchVersion") `
        15 60 $(if ($useGpu) { "Downloading PyTorch (about 2.5 GB)" } else { "Downloading PyTorch (about 250 MB)" }) $torchDl $torchMb

    Step 60 "Downloading Whisper, librosa and the other libraries..."
    Invoke-UvWatched @("pip", "install", "--python", $Py, "-r", (Join-Path $PSScriptRoot "requirements-lock.txt")) `
        60 85 "Downloading Whisper, librosa and the other libraries" 330 830
    Step 85 "Updating yt-dlp..."
    Invoke-Uv @("pip", "install", "--python", $Py, "--upgrade", "yt-dlp[default]")
    if ($useGpu) {
        Invoke-UvWatched @("pip", "install", "--python", $Py, "-r", (Join-Path $PSScriptRoot "requirements-gpu.txt")) `
            86 94 "Downloading NVIDIA libraries for Whisper" 1100 2600
    }

    Step 95 "Checking that everything loads..."
    & $Py (Join-Path $PSScriptRoot "check_install.py")
    if ($LASTEXITCODE -ne 0) { Fail "some libraries did not load (see above)." }
    if ($useGpu) {
        & $Py -c "import torch, sys; sys.exit(0 if torch.cuda.is_available() else 1)"
        if ($LASTEXITCODE -ne 0) {
            Note "WARNING: the GPU build is installed but PyTorch can't use the card."
            Note "The app still works on the CPU. Updating the NVIDIA driver usually fixes it."
        }
    }
    # the downloaded wheels aren't needed once installed (native stderr must not
    # count as an error here: Windows PowerShell turns redirected stderr into errors)
    $ErrorActionPreference = "Continue"
    & $script:Uv cache clean *> $null
    $ErrorActionPreference = "Stop"

    if (-not $NoShortcuts) {
        $run = Join-Path $App "run.bat"
        $icon = Join-Path $Venv "Scripts\pythonw.exe"
        $menu = Join-Path ([Environment]::GetFolderPath("Programs")) "UltraStar Song Manager.lnk"
        $desk = Join-Path ([Environment]::GetFolderPath("Desktop")) "UltraStar Song Manager.lnk"
        New-Shortcut $menu $run "" $icon
        New-Shortcut $desk $run "" $icon
        Note "shortcuts: Start menu and Desktop"
    }

    Write-Host ""
    Write-Host "Done. Start the app with run.bat or the UltraStar Song Manager shortcut." -ForegroundColor Green
    Write-Host "The first song you generate downloads the speech and vocal models (about 2 GB, once)."
    Step 100 "Done"
    if ($FromSetup -and -not $Gui) { Start-Sleep -Seconds 3 }
    exit 0
} catch {
    Fail $_.Exception.Message
}
