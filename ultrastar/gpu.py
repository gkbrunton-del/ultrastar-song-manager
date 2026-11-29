"""Make pip-installed CUDA DLLs visible on Windows; ask torch about CUDA."""
import glob
import os
import subprocess
import sys


def _register_nvidia_dlls():
    """Make pip-installed CUDA libs (nvidia-cublas-cu12, nvidia-cudnn-cu12)
    visible to CTranslate2 / faster-whisper on Windows."""
    found = []
    if os.name != "nt":
        return found
    import site
    roots = set(sys.path) | set(site.getsitepackages())
    for root in roots:
        cands = glob.glob(os.path.join(root, "nvidia", "*", "bin"))
        cands += glob.glob(os.path.join(root, "torch", "lib"))
        for d in cands:
            if d in found:
                continue
            found.append(d)
            try:
                os.add_dll_directory(d)
            except (OSError, AttributeError):
                pass
            os.environ["PATH"] = d + os.pathsep + os.environ.get("PATH", "")
    return found


DLL_DIRS = _register_nvidia_dlls()


def _torch_cuda_status():
    """Ask a child process (keeps torch out of this one): (available, info)."""
    code = ("import torch;print(torch.cuda.is_available());"
            "print(torch.__version__);"
            "print(torch.cuda.get_device_name(0) if torch.cuda.is_available() else '')")
    try:
        r = subprocess.run([sys.executable, "-c", code], capture_output=True,
                           text=True, timeout=120)
        out = r.stdout.split("\n")
        return out[0].strip() == "True", f"torch {out[1].strip()} {out[2].strip()}".strip()
    except Exception as e:
        return False, f"torch check failed: {e}"
