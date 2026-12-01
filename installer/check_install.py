"""Run by install.ps1: do the app's libraries load?  Exit code 1 if not."""
import importlib
import sys

MODS = ["tkinter", "numpy", "librosa", "soundfile", "faster_whisper", "pyphen", "mutagen", "pygame",
        "cv2", "PIL", "sv_ttk", "demucs", "torchaudio", "yt_dlp", "imageio_ffmpeg"]


def main():
    bad = []
    for m in MODS:
        try:
            importlib.import_module(m)
        except Exception as e:          # noqa: BLE001 - reported to the user
            bad.append(f"{m}: {e}")
    import torch
    gpu = torch.cuda.get_device_name(0) if torch.cuda.is_available() else "none (CPU)"
    print(f"  torch {torch.__version__}, GPU: {gpu}")
    if bad:
        print("  could not load: " + "; ".join(bad))
        return 1
    print(f"  all {len(MODS)} libraries load")
    return 0


if __name__ == "__main__":
    sys.exit(main())
