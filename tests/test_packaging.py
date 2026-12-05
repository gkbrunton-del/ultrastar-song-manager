"""Release packaging: the installer script, lock file and Inno Setup script
agree with the repository (nothing here downloads or installs anything)."""
import os
import re

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
INST = os.path.join(ROOT, "installer")


def read(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


def names(text):
    out = set()
    for ln in text.splitlines():
        ln = ln.split("#", 1)[0].strip()
        if ln and not ln.startswith("-"):
            out.add(re.split(r"[=<>\[ ;]", ln, 1)[0].lower().replace("_", "-"))
    return out


def test_lock_covers_every_requirement_but_torch():
    lock = names(read("installer", "requirements-lock.txt"))
    need = names(read("requirements.txt"))
    assert need - lock == set(), "requirements.txt packages missing from the lock"
    assert not {"torch", "torchaudio"} & lock          # the installer picks the build
    assert not any(n.startswith("nvidia-") for n in lock)
    assert not {"pytest", "pytest-cov"} & lock
    assert "imageio-ffmpeg" in lock and "yt-dlp" in lock
    pinned = [ln for ln in read("installer", "requirements-lock.txt").splitlines()
              if ln and not ln.startswith("#")]
    loose = [ln for ln in pinned if "==" not in ln]
    assert sorted(loose) == ["imageio-ffmpeg", "yt-dlp[default]"]


def test_setup_script_files_exist():
    iss = read("installer", "UltraStarSongManager.iss")
    for src in re.findall(r'Source: "\{#SrcDir\}\\([^"*]+)"', iss):
        assert os.path.exists(os.path.join(ROOT, src)), src
    for f in ("LicenseFile", "InfoBeforeFile"):
        path = re.search(f"{f}={{#SrcDir}}\\\\(.+)", iss).group(1).strip()
        assert os.path.isfile(os.path.join(ROOT, path)), path


def test_shipped_files_are_not_export_ignored():
    attrs = read(".gitattributes")
    ignored = [ln.split()[0].rstrip("/") for ln in attrs.splitlines()
               if ln.strip().endswith("export-ignore")]
    iss = read("installer", "UltraStarSongManager.iss")
    shipped = re.findall(r'Source: "\{#SrcDir\}\\([^"\\*]+)', iss)
    assert shipped and not set(shipped) & set(ignored)


def test_scripts_are_ascii_with_windows_line_ends():
    # Windows PowerShell 5.1 reads a BOM-less script as the ANSI code page
    for name in ("installer/install.ps1", "run.bat", "Install.bat"):
        with open(os.path.join(ROOT, name), "rb") as f:
            data = f.read()
        assert max(data) < 128, name
        assert data.count(b"\n") == data.count(b"\r\n"), name


def test_installer_uses_the_tested_torch_and_python():
    ps = read("installer", "install.ps1")
    assert '$TorchVersion = "2.7.1"' in ps and "/whl/cu126" in ps and "/whl/cpu" in ps
    assert "python install 3.11" in ps and "-m venv --copies" in ps
    # Windows may refuse uv's 3.11 folder link (os error 448): fallbacks that keep tkinter
    assert "Get-PythonOrg" in ps and "only-system" in ps and "Test-Tk" in ps and "Test-Venv" in ps
    assert "python-3.11.9-amd64.exe" in read("installer", "UltraStarSongManager.iss")
    assert '$PythonOrg = "3.11.9"' in ps
    readme = read("README.md")
    assert "Install.bat" in readme and "528.33" in readme and "528.33" in ps


def test_run_bat_prefers_the_apps_own_venv():
    bat = read("run.bat")
    assert bat.index(r'set "VENV=%~dp0.venv"') < bat.index('set "VENV=%USM_VENV%"')
    assert "Gordon" not in bat


def test_setup_downloads_hidden_with_a_progress_bar():
    iss = read("installer", "UltraStarSongManager.iss")
    ps = read("installer", "install.ps1")
    assert "ExecAndLogOutput('powershell.exe'" in iss and "SW_HIDE" in iss
    assert "-Gui" in iss and "CreateOutputProgressPage" in iss
    assert '"@@ ' in iss and "'@@FAIL '" in iss                  # the lines the script writes
    assert 'Write-Host "@@ $Percent $Text"' in ps and 'Write-Host "@@FAIL $text"' in ps
    assert "Read-Host" not in ps.split("elseif ($FromSetup)")[0].split("function Fail")[1]
    # uv must not put python3.11.exe on the PATH or in the registry
    assert '$env:UV_PYTHON_INSTALL_BIN = "0"' in ps and '$env:UV_PYTHON_INSTALL_REGISTRY = "0"' in ps
    assert "$null = $p.Handle" in ps                             # keeps uv's exit code


def test_user_guide_ships_with_the_zip_setup_and_app():
    guide = read("USER_GUIDE.html")
    for part in ("Installing", "song library", "Replace Video", "ListenBrainz token",
                 "USDB login", "Install.bat", "When something goes wrong"):
        assert part in guide, part
    iss = read("installer", "UltraStarSongManager.iss")
    assert r'Source: "{#SrcDir}\USER_GUIDE.html"' in iss and "User Guide" in iss
    assert "USER_GUIDE" not in read(".gitattributes")          # in the zip too
    from ultrastar import gui
    assert gui.user_guide().endswith("USER_GUIDE.html")
