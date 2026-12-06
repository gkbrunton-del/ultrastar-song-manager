"""Audio analysis: Demucs vocal isolation, tempo, loudness/vocal-activity mask."""
import glob
import os
import subprocess
import sys
import time

import numpy as np

from .core import HOP, HOP_S
from .gpu import _torch_cuda_status



# Demucs runs as a subprocess; it is stopped after this long (seconds): on
# the GPU a song takes well under a minute, on the CPU several minutes.
DEMUCS_TIMEOUT_S = {"GPU": 30 * 60, "CPU": 2 * 60 * 60}

def _demucs_error(r):
    """The lines of Demucs' output that say what went wrong, without its
    progress bars (which used to be all the log showed)."""
    lines = [ln.strip() for ln in ((r.stderr or "") + "\n" + (r.stdout or "")).splitlines()]
    lines = [ln for ln in lines if ln and "|" not in ln and "seconds/s" not in ln
             and not ln.startswith("%")]
    return (": " + " / ".join(lines[-4:])[-400:]) if lines else ""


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
        if label == "CPU" and has_cuda:
            log("  Falling back to the CPU: this is the slow part (several minutes, "
                "all cores busy).")
        log(f"Separating vocals with Demucs on {label}...")
        t0 = time.monotonic()
        cmd = [sys.executable, "-m", "demucs", "--two-stems=vocals", *extra,
               "-o", workdir, mp3]
        limit = DEMUCS_TIMEOUT_S[label]
        try:
            r = subprocess.run(cmd, capture_output=True, text=True,
                               encoding="utf-8", errors="replace", timeout=limit)
        except subprocess.TimeoutExpired:
            # stuck (a driver hang, a damaged file): give up rather than wait forever
            log(f"  Demucs on {label} was still running after {limit // 60} min - "
                "stopped. Using full mix.")
            return None
        except Exception as e:
            log(f"  Demucs could not start: {e}")
            return None
        hits = [h for h in glob.glob(os.path.join(workdir, "**", "vocals.*"), recursive=True)
                if os.path.getsize(h) > 0]
        if hits:
            log(f"  Demucs on {label} took {time.monotonic() - t0:.0f} s")
            if r.returncode != 0:
                # the vocals were written, then something failed on the way
                # out (a CUDA clean-up crash): the separation itself is done
                log(f"  Demucs on {label} exited with code {r.returncode} after writing "
                    "the vocals - using them" + _demucs_error(r))
            return hits[0]
        log(f"  Demucs on {label} failed (exit code {r.returncode})" + _demucs_error(r))
    log("  Demucs failed (is it installed? pip install demucs). Using full mix.")
    return None


def _header_seconds(path):
    """The length the file's own header claims (seconds), or None."""
    try:
        import mutagen
        f = mutagen.File(path)
        return float(f.info.length) if f is not None and f.info else None
    except Exception:
        return None


def _soundfile_load(path, sr):
    """librosa.load without its audioread fallback (deprecated, and on a
    damaged mp3 it gave up after a fraction of a second).  None on failure."""
    import warnings

    import librosa
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            # librosa warns, then falls back to audioread: stop at the warning
            warnings.filterwarnings("error", message="PySoundFile failed")
            y, _ = librosa.load(path, sr=sr, mono=True)
    except Exception:
        return None
    return np.asarray(y, dtype=np.float32)


def _ffmpeg_cmd(ffmpeg, path, sr):
    # -err_detect ignore_err: step over damaged frames instead of stopping
    return [ffmpeg, "-v", "error", "-nostdin", "-err_detect", "ignore_err", "-i", path,
            "-vn", "-ac", "1", "-ar", str(sr), "-f", "f32le", "-"]


def _ffmpeg_load(path, sr, ffmpeg=None):
    """Decode with ffmpeg, which resyncs past damaged blocks (a run of zero
    bytes) where libsndfile's mpg123 gives up.  None when there's no ffmpeg."""
    if ffmpeg is None:
        from .sources.audio_extract import find_ffmpeg
        ffmpeg = find_ffmpeg()
    if not ffmpeg:
        return None
    flags = 0x08000000 if os.name == "nt" else 0          # CREATE_NO_WINDOW
    try:
        r = subprocess.run(_ffmpeg_cmd(ffmpeg, path, sr), capture_output=True,
                           creationflags=flags, timeout=600)
    except Exception:
        return None
    if not r.stdout:                    # ffmpeg may exit non-zero yet decode it all
        return None
    n = len(r.stdout) // 4
    return np.frombuffer(r.stdout[:n * 4], dtype=np.float32).copy()


def load_audio(path, sr, log=print, ffmpeg=None):
    """-> (mono float32 at sr, rescued).  libsndfile first; when it can't read
    the file, or stops well short of the length the header claims (a damaged
    spot in the mp3), ffmpeg decodes it instead.  rescued is True when the
    ffmpeg audio was used.  An unreadable file gives an empty array: the caller
    decides what is too short."""
    y = _soundfile_load(path, sr)
    got = len(y) / sr if y is not None else 0.0
    want = _header_seconds(path)
    short = y is None or (want and got < 0.95 * want - 1.0)
    if not short:
        return y, False
    why = ("couldn't be read" if y is None else
           f"stopped after {got:.0f} s of {want:.0f} s")
    log(f"  The mp3 {why} with the normal decoder - trying ffmpeg...")
    alt = _ffmpeg_load(path, sr, ffmpeg)
    if alt is not None and len(alt) > (len(y) if y is not None else 0):
        got = len(alt) / sr
        if want and got < 0.8 * want:
            log(f"  ffmpeg decoded only {got:.0f} s of {want:.0f} s")
        else:
            log(f"  ffmpeg decoded {got:.0f} s - the file has a damaged spot, "
                "but the song can be used")
        return alt, True
    if alt is None:
        log("  (ffmpeg isn't available to try: winget install Gyan.FFmpeg)")
    return (y if y is not None else np.zeros(0, np.float32)), False


def clean_copy(path, out_wav, ffmpeg=None):
    """Rewrite a damaged mp3 as a clean WAV (full rate, stereo) for Demucs.
    -> out_wav, or None if ffmpeg failed."""
    if ffmpeg is None:
        from .sources.audio_extract import find_ffmpeg
        ffmpeg = find_ffmpeg()
    if not ffmpeg:
        return None
    flags = 0x08000000 if os.name == "nt" else 0
    cmd = [ffmpeg, "-v", "error", "-nostdin", "-y", "-err_detect", "ignore_err",
           "-i", path, "-vn", "-c:a", "pcm_s16le", out_wav]
    try:
        subprocess.run(cmd, capture_output=True, creationflags=flags, timeout=600)
    except Exception:
        return None
    return out_wav if os.path.isfile(out_wav) and os.path.getsize(out_wav) > 44 else None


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
