"""Line a new video up with a song's music: the #VIDEOGAP for a replacement video.

A song folder's mp3 usually comes from one YouTube upload; a better video for
the song (Inventory > Replace Video, Music Search) may start a little earlier
or later.  Both still carry the same recording, so the offset is where their
sound matches best: the onset envelopes (when notes start) of the first two
minutes are cross-correlated, which also works when the video's mix or level
differs a little.

    gap, sure = video_offset("Song.mp3", "download.webm")   # seconds, 0-1
    # player.video_time(t, gap): song time t shows video frame t + gap
"""
import os
import subprocess

import numpy as np

SR = 8000            # plenty for note onsets, quick to decode
HOP = 80             # 10 ms frames
MAX_S = 150.0        # seconds of each file compared
MAX_LAG_S = 60.0     # the video may be this much ahead of or behind the music
MIN_SURE = 0.35      # below this the match isn't trusted


def decode(path, ffmpeg=None, seconds=MAX_S):
    """First `seconds` of any audio/video file -> mono float32 at SR.  Uses
    ffmpeg (the same one downloads use), else librosa."""
    if ffmpeg:
        cmd = [ffmpeg, "-v", "error", "-nostdin", "-i", path, "-t", str(seconds),
               "-vn", "-ac", "1", "-ar", str(SR), "-f", "f32le", "-"]
        flags = 0x08000000 if os.name == "nt" else 0          # CREATE_NO_WINDOW
        r = subprocess.run(cmd, capture_output=True, creationflags=flags, timeout=300)
        if r.returncode != 0:
            raise RuntimeError(r.stderr.decode(errors="replace").strip()[-300:]
                               or f"ffmpeg exit {r.returncode}")
        return np.frombuffer(r.stdout, dtype=np.float32).copy()
    import librosa
    y, _ = librosa.load(path, sr=SR, mono=True, duration=seconds)
    return y


def envelope(y):
    """Onset strength, 10 ms frames, normalised (zero mean, unit spread)."""
    import librosa
    env = librosa.onset.onset_strength(y=y, sr=SR, hop_length=HOP)
    env = env - env.mean()
    sd = env.std()
    return env / sd if sd > 0 else env


def best_lag(a, b, max_lag):
    """-> (lag, score): b[n + lag] matches a[n] best; score = correlation
    (about 1 for the same recording, near 0 for unrelated sound)."""
    n = len(a) + len(b)
    size = 1 << (n - 1).bit_length()
    fa, fb = np.fft.rfft(a, size), np.fft.rfft(b, size)
    xc = np.fft.irfft(np.conj(fa) * fb, size)        # xc[k] = sum a[n] b[n + k]
    lags = np.concatenate([np.arange(0, max_lag + 1), np.arange(-max_lag, 0)])
    vals = xc[lags % size]
    # each lag's overlap length, so short overlaps don't win by luck
    overlap = np.array([max(1, min(len(a), len(b) - k) if k >= 0 else min(len(a) + k, len(b)))
                        for k in lags], dtype=float)
    ok = overlap >= min(len(a), len(b)) * 0.5
    score = np.where(ok, vals / overlap, -np.inf)
    i = int(np.argmax(score))
    return int(lags[i]), float(score[i])


def video_offset(music, video, ffmpeg=None):
    """-> (#VIDEOGAP seconds, how sure 0-1) for showing `video` with the song
    whose audio is `music`; (0.0, sure) when sure < MIN_SURE."""
    a = envelope(decode(music, ffmpeg))
    b = envelope(decode(video, ffmpeg))
    if len(a) < 100 or len(b) < 100:
        return 0.0, 0.0
    lag, score = best_lag(a, b, int(MAX_LAG_S * SR / HOP))
    sure = max(0.0, min(1.0, score))
    if sure < MIN_SURE:
        return 0.0, sure
    return round(lag * HOP / SR, 2), sure
