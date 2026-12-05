"""Write installer/requirements-lock.txt from the venv this runs in.

Run it with the dev venv after upgrading packages and checking the app still
works (python run_tests.py full):

    python installer/make_lock.py

torch/torchaudio and the NVIDIA libraries are left out (the installer picks
the CUDA or CPU build itself, see requirements-gpu.txt), and so are the test
tools.  yt-dlp is left unpinned on purpose: YouTube changes often.
"""
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SKIP = ("torch", "torchaudio", "nvidia-", "pytest", "coverage", "iniconfig", "pluggy",
        "pygments", "yt-dlp", "imageio-ffmpeg")
HEAD = """\
# Exact versions the installer puts in .venv (tested together on Windows 10,
# Python 3.11). torch/torchaudio are installed first from the PyTorch index that
# fits the PC (CUDA 12.6 or CPU), and the NVIDIA libraries for Whisper on the GPU
# come from requirements-gpu.txt, so neither is listed here.
# Refresh after upgrading the dev venv:  python installer/make_lock.py
"""
TAIL = """
# not pinned: YouTube changes often, so the newest yt-dlp is always installed
# ([default] adds yt-dlp-ejs, the JavaScript YouTube needs, run by Deno)
yt-dlp[default]
# ffmpeg for downloads when there is no system ffmpeg
imageio-ffmpeg
"""


def main():
    frozen = subprocess.run([sys.executable, "-m", "pip", "freeze"], check=True,
                            capture_output=True, text=True).stdout.splitlines()
    keep = [ln for ln in frozen if ln and not ln.startswith(("-e", "#"))
            and "@" not in ln and not ln.lower().startswith(SKIP)]
    out = os.path.join(HERE, "requirements-lock.txt")
    with open(out, "w", encoding="utf-8", newline="\n") as f:
        f.write(HEAD + "\n" + "\n".join(keep) + "\n" + TAIL)
    print(f"wrote {out}: {len(keep)} packages")


if __name__ == "__main__":
    main()
