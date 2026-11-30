"""Audio analysis: Demucs vocal isolation, tempo, loudness/vocal-activity mask."""
import glob
import os
import subprocess
import sys

import numpy as np

from .core import HOP, HOP_S
from .gpu import _torch_cuda_status


def separate_vocals(mp3, workdir, log):
    """Demucs vocal isolation: GPU first (if PyTorch has CUDA), then CPU."""
    has_cuda, info = _torch_cuda_status()
    attempts = []
    if has_cuda:
        # --segment keeps VRAM use small enough for 3-4 GB cards
        attempts.append(("GPU", ["-d", "cuda", "--segment", "6", "--overlap", "0.1"]))
    else:
        log(f"  PyTorch has no CUDA support ({info}) - Demucs will be slow.")
        log("  Fix: pip install torch torchaudio --index-url "
            "https://download.pytorch.org/whl/cu126")
    attempts.append(("CPU", ["-d", "cpu", "--overlap", "0.1"]))
    for label, extra in attempts:
        log(f"Separating vocals with Demucs on {label}...")
        cmd = [sys.executable, "-m", "demucs", "--two-stems=vocals", *extra,
               "-o", workdir, mp3]
        try:
            r = subprocess.run(cmd, capture_output=True, text=True,
                               encoding="utf-8", errors="replace")
        except Exception as e:
            log(f"  Demucs could not start: {e}")
            return None
        hits = glob.glob(os.path.join(workdir, "**", "vocals.*"), recursive=True)
        if r.returncode == 0 and hits:
            return hits[0]
        log(f"  Demucs on {label} failed: " + (r.stderr or "")[-300:].strip())
    log("  Demucs failed (is it installed? pip install demucs). Using full mix.")
    return None


def estimate_bpm(y, sr, log):
    import librosa
    tempo, _ = librosa.beat.beat_track(y=y, sr=sr)
    tempo = float(np.atleast_1d(tempo)[0])
    log(f"Detected tempo ~{tempo:.1f} BPM")
    bpm = tempo * 4
    while bpm < 240:
        bpm *= 2
    while bpm > 480:
        bpm /= 2
    return round(bpm, 2)


def frame_rms(y, frame=1024, hop=HOP):
    pad = np.pad(y.astype(np.float64), (frame // 2, frame // 2))
    n = 1 + len(y) // hop
    idx = np.arange(n) * hop
    c = np.concatenate([[0.0], np.cumsum(pad ** 2)])
    return np.sqrt(np.maximum(c[idx + frame] - c[idx], 0) / frame)


def activity_mask(y, voiced, log):
    """True where somebody is really singing (voiced pitch + energy), used to
    stop words being placed in instrumental intros/solos."""
    rms = frame_rms(y)
    n = min(len(rms), len(voiced))
    db = 20 * np.log10(rms[:n] + 1e-8)
    thr = np.percentile(db, 95) - 30
    near_voiced = np.convolve(voiced[:n].astype(float), np.ones(21), "same") > 0
    act = (db > thr) & near_voiced
    frac = float(act.mean())
    log(f"  vocal activity: {frac * 100:.0f}% of the song")
    if frac > 0.95:
        log("  (vocals not isolated - activity filtering disabled)")
        return None
    return act


def active_frac(act, s, e):
    if act is None:
        return 1.0
    i0 = int(s / HOP_S)
    i1 = max(int(e / HOP_S), i0 + 1)
    seg = act[i0:i1]
    return float(seg.mean()) if len(seg) else 0.0
