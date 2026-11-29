#!/usr/bin/env python3
"""
UltraStar Maker - generate UltraStar karaoke .txt files from an MP3.

Pipeline
  1. (optional) isolate vocals with Demucs
  2. detect tempo (UltraStar BPM = 4 x musical BPM)
  3. get words + timestamps: Whisper (faster-whisper), optionally aligned to
     lyrics you supply (plain text, one sung line per text line)
  4. split words into syllables (pyphen)
  5. track pitch (librosa pYIN) and assign a semitone to every syllable
     (0 = C4, as in UltraStar); long syllables are split into "~" melisma notes
  6. write  <out>/<Artist - Title>/<Artist - Title>.txt  (+ copy of the mp3)

Usage
  python ultrastar_maker.py                      -> GUI
  python ultrastar_maker.py song.mp3 [--lyrics lyrics.txt|.lrc] [--no-demucs] ...
  python ultrastar_maker.py --preview chart.txt [--ref validated.txt]
"""
import argparse
import difflib
import glob
import os
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
from dataclasses import dataclass, field

import numpy as np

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

SR = 16000          # analysis sample rate
HOP = 160           # 10 ms pitch frames
HOP_S = HOP / SR
BEAT_NUM = 15.0     # UltraStar: seconds per beat = 15 / BPM  (NOT 60 / BPM)
PITCH_BASE = 48     # UltraStar tone 0 = MIDI 48 (verified against reference songs)
# all output and working files go here: "UltraStar Songs" next to this script
DEFAULT_OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "UltraStar Songs")


# --------------------------------------------------------------------------
# data
# --------------------------------------------------------------------------
@dataclass
class Word:
    text: str
    start: float = 0.0
    end: float = 0.0
    line: float = -1
    seg_end: bool = False
    prob: float = 1.0
    extra: bool = False


@dataclass
class Note:
    t0: float
    t1: float
    pitch: object      # int or None
    text: str
    line: float
    kind: str = ":"
    b0: int = 0
    b1: int = 0
    pf: object = None   # un-rounded pitch (for key snapping)


@dataclass
class Options:
    mp3: str
    out_dir: str = DEFAULT_OUT
    lyrics: str = ""
    title: str = ""
    artist: str = ""
    language: str = "en"
    model: str = "small"
    use_demucs: bool = True
    golden: bool = True
    golden_fraction: float = 0.07  # share of sung beats made golden (~13% of points)
    max_line_words: int = 8        # split longer lyric lines
    keep_backing: bool = False     # keep "(backing vocals)" from the lyrics
    octave_shift: int = 0
    bpm: float = 0.0           # 0 = auto
    fetch_lyrics: bool = True  # look up lyrics online if no lyrics file given
    include_extras: bool = True  # keep sung words missing from the lyrics (ad-libs)
    use_synced: bool = True      # use time-synced (LRC) lyrics when available
    snap_key: bool = True        # snap notes to the detected musical key
    extra: dict = field(default_factory=dict)


# --------------------------------------------------------------------------
# audio helpers
# --------------------------------------------------------------------------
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
            r = subprocess.run(cmd, capture_output=True, text=True)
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


def track_pitch(y, log):
    import librosa
    log("Tracking pitch (pYIN)...")
    f0, voiced, _ = librosa.pyin(
        y, fmin=librosa.note_to_hz("C2"), fmax=librosa.note_to_hz("C6"),
        sr=SR, frame_length=2048, hop_length=HOP)
    midi = np.full_like(f0, np.nan)
    ok = ~np.isnan(f0)
    midi[ok] = librosa.hz_to_midi(f0[ok])
    times = librosa.times_like(f0, sr=SR, hop_length=HOP)
    voiced = voiced & ok
    # correct a recording that is tuned sharp/flat (e.g. old tape-speed masters)
    idx = np.where(voiced)[0]
    if len(idx) > 300:
        frac = midi[idx] - np.round(midi[idx])
        off = float(np.angle(np.mean(np.exp(2j * np.pi * frac))) / (2 * np.pi))
        midi = midi - off
        log(f"  tuning offset {off * 100:+.0f} cents (corrected)")
    return times, midi, voiced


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


# --------------------------------------------------------------------------
# words / lyrics
# --------------------------------------------------------------------------
def norm(tok):
    return re.sub(r"[^\w']", "", tok.lower())


def transcribe(y, opts, log, prompt=None):
    from faster_whisper import WhisperModel
    lang = opts.language if opts.language and opts.language != "auto" else None

    def run(device, compute):
        log(f"Loading Whisper model '{opts.model}' on {device} "
            "(downloads on first use)...")
        model = WhisperModel(opts.model, device=device, compute_type=compute)
        log("Transcribing with word timestamps...")
        segs, _info = model.transcribe(
            y.astype(np.float32), language=lang, word_timestamps=True,
            condition_on_previous_text=False, initial_prompt=prompt,
            vad_filter=False, beam_size=5)
        out = []
        for s in segs:   # generator: GPU errors surface here
            ws = s.words or []
            for i, w in enumerate(ws):
                t = w.word.strip()
                if t:
                    out.append(Word(t, w.start, w.end, seg_end=(i == len(ws) - 1),
                                    prob=float(getattr(w, 'probability', 1.0))))
        return out

    try:
        words = run("auto", "auto")
    except Exception as e:
        log(f"  GPU transcription failed ({e}); retrying on CPU...")
        words = run("cpu", "int8")
    log(f"  {len(words)} words transcribed")
    return words


def strip_backing(line):
    """Drop inline (backing vocals) / echoes, as hand-made charts do:
    "I said maybe (I said maybe)" -> "I said maybe"."""
    out = re.sub(r"\s*\([^()]*\)", "", line)
    return re.sub(r"\s+", " ", out).strip()


def parse_lyrics(text, keep_backing=False):
    lines = []
    for ln in text.splitlines():
        ln = ln.strip()
        if not ln or re.fullmatch(r"\[.*\]|\(.*\)", ln):
            continue
        if not keep_backing:
            ln = strip_backing(ln)
        if ln:
            lines.append(ln.split())
    return lines


_LRC_TS = re.compile(r"\[(\d+):(\d{1,2}(?:[.:]\d+)?)\]")
_LRC_WORD = re.compile(r"<\d+:\d{1,2}(?:[.:]\d+)?>")


def parse_lrc(text):
    """LRC text -> [(seconds, line_text)] sorted by time (empty lines kept as
    markers, because they tell us where the previous line ends)."""
    out = []
    for ln in text.splitlines():
        stamps = _LRC_TS.findall(ln)
        if not stamps:
            continue
        body = _LRC_WORD.sub("", _LRC_TS.sub("", ln)).strip()
        for m, s in stamps:
            out.append((int(m) * 60 + float(s.replace(":", ".")), body))
    out.sort(key=lambda x: x[0])
    return out


def lrc_to_lines(entries, keep_backing=False):
    """-> (lyric_lines, windows): token lists and the (start, end) seconds in
    which each line is sung according to the LRC clock."""
    lines, windows = [], []
    for i, (t, body) in enumerate(entries):
        if not body or re.fullmatch(r"\[.*\]|\(.*\)", body):
            continue
        if not keep_backing:
            body = strip_backing(body)
            if not body:
                continue
        end = next((entries[k][0] for k in range(i + 1, len(entries))
                    if entries[k][0] > t), t + 8.0)
        lines.append(body.split())
        windows.append((t, min(end, t + 20.0)))
    return lines, windows


def read_lyrics(path, keep_backing=False):
    """-> (lines, windows or None).  .lrc / timestamped files give windows."""
    with open(path, encoding="utf-8", errors="replace") as f:
        text = f.read()
    if len(_LRC_TS.findall(text)) >= 3:
        lines, windows = lrc_to_lines(parse_lrc(text), keep_backing)
        if len(lines) >= 3:
            return lines, windows
    return parse_lyrics(text, keep_backing), None


def fetch_lyrics(artist, title, duration, log):
    """Look up lyrics on LRCLIB (https://lrclib.net), a free open API.
    -> {'plain': str|None, 'synced': str|None} or None"""
    import json
    import urllib.error
    import urllib.parse
    import urllib.request

    def get(url):
        req = urllib.request.Request(url, headers={"User-Agent": "UltraStarMaker/1.0"})
        with urllib.request.urlopen(req, timeout=15) as r:
            return json.loads(r.read().decode("utf-8"))

    base = "https://lrclib.net/api/"
    log(f"Looking up lyrics on LRCLIB: {artist} - {title}")
    try:
        cands = []
        try:
            cands.append(get(base + "get?" + urllib.parse.urlencode({
                "artist_name": artist, "track_name": title,
                "duration": int(round(duration))})))
        except urllib.error.HTTPError:
            pass
        res = get(base + "search?" + urllib.parse.urlencode(
            {"track_name": title, "artist_name": artist}))
        cands += [r for r in res if isinstance(r, dict)]
        cands = [c for c in cands if c.get("plainLyrics") or c.get("syncedLyrics")]
        if not cands:
            log("  No lyrics found online.")
            return None
        cands.sort(key=lambda r: abs((r.get("duration") or 0) - duration))
        best = cands[0]
        if not best.get("syncedLyrics"):      # prefer a synced one of about the same length
            for c in cands[1:]:
                if c.get("syncedLyrics") and abs((c.get("duration") or 0) - duration) <= 3:
                    best = c
                    break
        log(f"  Found: {best.get('artistName')} - {best.get('trackName')}"
            f"  ({'time-synced' if best.get('syncedLyrics') else 'plain'})")
        return {"plain": best.get("plainLyrics"), "synced": best.get("syncedLyrics")}
    except Exception as e:
        log(f"  Lyrics lookup failed: {e}")
        return None


def tighten(s, e, act, gap=0.5):
    """Shrink [s, e] to the singing inside it: start at the first active frame,
    stop at the first silence longer than `gap` seconds."""
    if act is None:
        return s, e
    i0 = int(s / HOP_S)
    i1 = max(int(e / HOP_S), i0 + 1)
    idx = np.flatnonzero(act[i0:i1])
    if len(idx) == 0:
        return s, e
    gapn, prev = int(gap / HOP_S), idx[0]
    for k in idx[1:]:
        if k - prev > gapn:
            break
        prev = k
    return (i0 + idx[0]) * HOP_S, max((i0 + prev + 1) * HOP_S, (i0 + idx[0]) * HOP_S + 0.05)


def spread(wts, left, right, act):
    """Place items with weights `wts` between left..right, proportionally to
    vocal activity (so nothing lands in a guitar solo); linear if no activity."""
    if right <= left + 0.05:
        right = left + 0.15 * len(wts)
    i0, i1 = int(left / HOP_S), int(right / HOP_S)
    seg = act[i0:i1].astype(float) if act is not None else None
    if seg is not None and seg.sum() >= 5:
        cum = np.cumsum(seg) / seg.sum()

        def at(f):
            return (i0 + int(np.searchsorted(cum, min(max(f, 1e-9), 1.0)))) * HOP_S
    else:
        def at(f):
            return left + (right - left) * f
    tot, acc, out = float(sum(wts)), 0.0, []
    for w in wts:
        s = at(acc / tot)
        acc += w
        e = at(acc / tot)
        out.append(tighten(s, max(e, s + 0.05), act))
    return out


def align_tokens(a, b, match=3, mismatch=-1, gap=-1):
    """Global (Needleman-Wunsch) alignment of lyric tokens `a` with heard
    tokens `b` -> difflib-style opcodes.  Unlike difflib's greedy longest-
    block matching, this can't jump a whole chorus to the wrong repeat just
    because that repeat matches a few words longer."""
    n, m = len(a), len(b)
    score = np.zeros((n + 1, m + 1), dtype=np.int32)
    score[:, 0] = np.arange(n + 1) * gap
    score[0, :] = np.arange(m + 1) * gap
    bt = np.zeros((n + 1, m + 1), dtype=np.int8)   # 0 diag, 1 up (skip a), 2 left (skip b)
    bt[1:, 0], bt[0, 1:] = 1, 2
    bv = np.array([hash(x) for x in b], dtype=np.int64)
    for i in range(1, n + 1):
        eq = bv == hash(a[i - 1])
        diag = score[i - 1, :-1] + np.where(eq, match, mismatch)
        up = score[i - 1, 1:] + gap
        row = score[i]
        brow = bt[i]
        for j in range(1, m + 1):           # left moves depend on this row
            d, u, l = diag[j - 1], up[j - 1], row[j - 1] + gap
            # ties: skip a heard word first, so that lyrics match the
            # *earliest* equally good repeat (extra repeats are usually
            # sung at the end, in the outro)
            if l >= d and l >= u:
                row[j], brow[j] = l, 2
            elif d >= u:
                row[j], brow[j] = d, 0
            else:
                row[j], brow[j] = u, 1
    pairs, i, j = [], n, m                  # traceback -> (i or None, j or None)
    while i > 0 or j > 0:
        t = bt[i, j]
        if t == 0:
            i, j = i - 1, j - 1
            pairs.append((i, j, a[i] == b[j]))
        elif t == 1:
            i -= 1
            pairs.append((i, None, False))
        else:
            j -= 1
            pairs.append((None, j, False))
    pairs.reverse()
    ops, ia, jb, k = [], 0, 0, 0
    while k < len(pairs):
        if pairs[k][2]:
            k2 = k
            while k2 < len(pairs) and pairs[k2][2]:
                k2 += 1
            ops.append(("equal", ia, ia + k2 - k, jb, jb + k2 - k))
            ia, jb, k = ia + k2 - k, jb + k2 - k, k2
            continue
        k2 = k
        while k2 < len(pairs) and not pairs[k2][2]:
            k2 += 1
        na = sum(1 for p in pairs[k:k2] if p[0] is not None)
        nb = sum(1 for p in pairs[k:k2] if p[1] is not None)
        tag = "replace" if na and nb else "delete" if na else "insert"
        ops.append((tag, ia, ia + na, jb, jb + nb))
        ia, jb, k = ia + na, jb + nb, k2
    return ops


def drop_isolated_anchors(toks, firm, slack=3.0, per_word=1.5):
    """Within one lyric line the Whisper anchors must sit together in time.
    Split each line's anchors into clusters wherever two neighbours are further
    apart than the words between them could take, keep the biggest cluster
    (the later one on a tie: stray early hits are usually intro noise) and
    drop the rest.  Fixes e.g. a first word 'heard' 25 s early in an intro.
    Modifies `firm` in place; returns the number of anchors dropped."""
    by_line = {}
    for k, (li, _) in enumerate(toks):
        if firm[k] is not None:
            by_line.setdefault(li, []).append(k)
    dropped = 0
    for ks in by_line.values():
        ks = sorted(ks, key=lambda k: firm[k][0])
        clusters = [[ks[0]]]
        for a, b in zip(ks, ks[1:]):
            gap = firm[b][0] - firm[a][1]
            if gap > slack + per_word * max(abs(b - a) - 1, 0):
                clusters.append([b])
            else:
                clusters[-1].append(b)
        if len(clusters) == 1:
            continue
        keep = max(range(len(clusters)), key=lambda c: (len(clusters[c]), c))
        for c, ks2 in enumerate(clusters):
            if c != keep:
                for k in ks2:
                    firm[k] = None
                    dropped += 1
    return dropped


def estimate_lrc_offset(toks, firm, windows, min_lines=3, search=15.0):
    """Clock offset (seconds, audio minus LRC) between Whisper and the LRC.

    Finds the range of shifts that puts the most anchors inside their own
    line's window.  Inside that range it uses the median of (first-word
    anchor - line start) when at least `min_lines` lines have their first
    word anchored; otherwise 0 if the range allows it, else the range's
    centre.  -> (offset, number of first-word matches); (0, 0) if no anchors."""
    anchors = [(firm[k][0], windows[li]) for k, (li, _) in enumerate(toks)
               if firm[k] is not None]
    diffs, seen = [], set()
    for k, (li, _) in enumerate(toks):
        if li not in seen:
            seen.add(li)
            if firm[k] is not None:
                diffs.append(firm[k][0] - windows[li][0])
    if not anchors:
        return 0.0, 0
    st = np.array([a[0] for a in anchors])
    ws = np.array([a[1][0] for a in anchors])
    we = np.array([a[1][1] for a in anchors])
    grid = np.round(np.arange(-search, search + 1e-9, 0.05), 2)
    score = np.array([np.count_nonzero((st >= ws + o - 0.25) & (st <= we + o)) for o in grid])
    best = grid[score == score.max()]
    runs, cur = [], [best[0]]            # contiguous stretches of best shifts
    for o in best[1:]:
        if o - cur[-1] <= 0.051:
            cur.append(o)
        else:
            runs.append(cur)
            cur = [o]
    runs.append(cur)
    run = max(runs, key=len)
    lo, hi = run[0] - 0.25, run[-1] + 0.25
    if len(diffs) >= min_lines:
        return float(min(max(np.median(diffs), lo), hi)), len(diffs)
    return (0.0 if lo <= 0.0 <= hi else float(np.median(run))), len(diffs)


def _span(count):
    """Generous time `count` unanchored words need (seconds)."""
    return 0.6 * count + 0.4


def align_lyrics(lyric_lines, asr, act, audio_end, include_extras=True,
                 windows=None, log=None):
    """Give every lyric word a time.  Words Whisper heard are anchors; the rest
    are spread over the *singing* between anchors.  With `windows` (from
    time-synced lyrics) every line is also confined to its own time window."""
    toks = [(li, t) for li, ln in enumerate(lyric_lines) for t in ln]
    n = len(toks)
    first_idx = {}
    for idx, (li, _) in enumerate(toks):
        first_idx.setdefault(li, idx)
    a = [norm(t) or f"\0a{i}" for i, (_, t) in enumerate(toks)]
    b = [norm(w.text) or f"\0b{i}" for i, w in enumerate(asr)]
    times, firm, hint, extras = [None] * n, [None] * n, [None] * n, []
    for tag, i1, i2, j1, j2 in align_tokens(a, b):
        if tag == "equal":
            for k in range(i2 - i1):
                s, e = asr[j1 + k].start, asr[j1 + k].end
                if active_frac(act, s, e) >= 0.25:
                    times[i1 + k] = firm[i1 + k] = (s, e)
        elif tag == "replace":
            s, e = asr[j1].start, asr[j2 - 1].end
            if (i2 - i1) <= 2 * (j2 - j1) + 1 and active_frac(act, s, e) >= 0.25:
                for k in range(i1, i2):
                    hint[k] = (s, e)
        elif tag == "insert" and include_extras:
            for j in range(j1, j2):
                w = asr[j]
                if w.prob >= 0.4 and active_frac(act, w.start, w.end) >= 0.5:
                    extras.append((i1, w))

    iso = drop_isolated_anchors(toks, firm)
    for k in range(n):
        if firm[k] is None:
            times[k] = None
    if log and iso:
        log(f"  {iso} Whisper anchors ignored (far from the rest of their line)")

    win = None
    if windows and len(windows) >= len(first_idx):
        win = list(windows)
        # 1. the LRC clock may be offset from this recording: measure it
        off, nfirst = estimate_lrc_offset(toks, firm, win)
        win = [(s + off, e + off) for s, e in win]
        if log:
            log(f"  synced lyrics: {nfirst} line starts matched Whisper, "
                f"clock offset {off:+.2f}s")
        # 2. an anchor that falls outside its line's window is a mis-hearing
        tol, dropped = 1.5, 0
        for k in range(n):
            if firm[k] is not None:
                ws, we = win[toks[k][0]]
                if firm[k][0] < ws - tol or firm[k][1] > we + tol:
                    times[k] = firm[k] = None
                    dropped += 1
        if log and dropped:
            log(f"  {dropped} Whisper anchors ignored (outside their line's window)")

    prev_end, k = 0.0, 0
    while k < n:
        if times[k] is not None:
            prev_end = times[k][1]
            k += 1
            continue
        h, j, li = hint[k], k, toks[k][0]
        while (j < n and times[j] is None and hint[j] == h
               and (win is None or toks[j][0] == li)):
            j += 1
        nxt = next((firm[m][0] for m in range(j, n) if firm[m] is not None), audio_end)
        left, right = prev_end, nxt
        if win is not None:
            ws, we = win[li]
            left, right = max(left, ws - 0.3), min(right, we + 0.3)
        if h:
            l2, r2 = max(left, h[0]), min(right, h[1])
            if r2 > l2 + 0.05 * (j - k):
                left, right = l2, r2
        if right <= left + 0.05 * (j - k):
            if win is not None:
                left, right = win[li]
            else:
                left, right = prev_end, max(nxt, prev_end + 0.15 * (j - k))
        # Words that finish the previous anchor's line hug that anchor, and
        # words that start the next anchor's line hug it, instead of being
        # smeared across a long gap (e.g. an instrumental intro).
        prev_line = toks[k - 1][0] if k > 0 else None
        next_line = toks[j][0] if j < n and firm[j] is not None else None
        head, tail = k, j
        if not (prev_line is not None and prev_line == next_line
                and all(toks[m][0] == prev_line for m in range(k, j))):
            while head < j and toks[head][0] == prev_line:
                head += 1
            while tail > head and toks[tail - 1][0] == next_line:
                tail -= 1
        parts = []
        lo, hi = left, right
        if head > k:
            e = min(right, left + _span(head - k))
            parts.append((k, head, left, e))
            lo = e
        if tail < j:
            s0 = max(lo, right - _span(j - tail))
            parts.append((tail, j, s0, right))
            hi = s0
        if tail > head:
            if hi <= lo + 0.05 * (tail - head):
                lo, hi = left, right
            if not any(firm[m] is not None for m in range(j, n)):
                # nothing heard after this: don't stretch the last lines to
                # the end of the track (fade-outs, outro guitar)
                hi = min(hi, lo + 1.5 * _span(tail - head))
            parts.append((head, tail, lo, hi))
        for a, b, l2, r2 in parts:
            wts = [max(2, len(toks[m][1])) for m in range(a, b)]
            for m, tm in zip(range(a, b), spread(wts, l2, r2, act)):
                times[m] = tm
        prev_end = max(times[m][1] for m in range(k, j))
        k = j
    words = [Word(t, s, e, line=li) for (li, t), (s, e) in zip(toks, times)]
    for before, w in extras:
        prev_line = toks[before - 1][0] if before > 0 else -1
        words.append(Word(w.text, w.start, w.end, line=prev_line + 0.5,
                          prob=w.prob, extra=True))
    words.sort(key=lambda w: w.start)
    return words


def assign_lines(words, pause=0.7, max_words=8):
    ln, count = 0, 0
    for i, w in enumerate(words):
        if i > 0 and (words[i - 1].seg_end or w.start - words[i - 1].end > pause
                      or count >= max_words):
            ln += 1
            count = 0
        w.line = ln
        count += 1


def fix_overlaps(words):
    prev_end = 0.0
    for w in words:
        if w.start < prev_end:
            w.start = prev_end
        if w.end < w.start + 0.08:
            w.end = w.start + 0.08
        prev_end = w.end


# --------------------------------------------------------------------------
# syllables
# --------------------------------------------------------------------------
_pyphen_cache = {}


def syllabify(word, lang):
    m = re.match(r"^(\W*)(.*?)(\W*)$", word)
    pre, core, post = m.group(1), m.group(2), m.group(3)
    parts = [core] if core else [word]
    try:
        import pyphen
        if lang not in _pyphen_cache:
            try:
                _pyphen_cache[lang] = pyphen.Pyphen(lang=lang if lang != "en" else "en_US")
            except KeyError:
                _pyphen_cache[lang] = pyphen.Pyphen(lang="en_US")
        if core:
            parts = _pyphen_cache[lang].inserted(core, hyphen="\x00").split("\x00")
    except ImportError:
        pass
    parts[0] = pre + parts[0]
    parts[-1] = parts[-1] + post
    return parts


# --------------------------------------------------------------------------
# pitch -> notes
# --------------------------------------------------------------------------
def trim_to_voiced(w, times, voiced):
    i0, i1 = np.searchsorted(times, w.start), np.searchsorted(times, w.end)
    idx = np.where(voiced[i0:i1])[0]
    if len(idx) >= 3:
        ns, ne = times[i0 + idx[0]], times[i0 + idx[-1]] + HOP_S
        if ne - ns >= 0.08:
            w.start, w.end = ns, ne


def split_pitch_segments(frames, tol=1.8, min_run=12):
    """Split a long syllable into stable-pitch runs (each >= min_run frames)."""
    segs, cur, pend = [], [], []
    for t, m in frames:
        if not cur:
            cur = [(t, m)]
            continue
        med = np.median([x[1] for x in cur])
        if abs(m - med) <= tol:
            cur += pend
            pend = []
            cur.append((t, m))
        else:
            pend.append((t, m))
            pm = np.median([x[1] for x in pend])
            if len(pend) >= min_run and all(abs(x[1] - pm) <= tol for x in pend):
                segs.append(cur)
                cur, pend = pend, []
            elif len(pend) >= min_run * 2:
                cur += pend
                pend = []
    cur += pend
    if cur:
        segs.append(cur)
    return segs


def seg_pitch(seg):
    """Median of the central 60% of a segment (ignores onset/offset glides)."""
    ms = [m for _, m in seg]
    lo = len(ms) // 5
    hi = max(lo + 1, len(ms) - len(ms) // 5)
    return float(np.median(ms[lo:hi]))


def fold_octaves(notes, win=6, thr=8):
    """Pull isolated octave errors back next to their neighbours."""
    ps = [n.pitch for n in notes]
    for i, n in enumerate(notes):
        nb = ps[max(0, i - win):i] + ps[i + 1:i + 1 + win]
        if len(nb) < 4:
            continue
        med = float(np.median(nb))
        if abs(ps[i] - med) > thr:
            f = ps[i] - 12 * round((ps[i] - med) / 12)
            if abs(f - med) < abs(ps[i] - med):
                if n.pf is not None:
                    n.pf += f - ps[i]
                ps[i] = n.pitch = int(f)


def build_notes(words, times, midi, voiced, lang, octave_shift, melisma_min=0.9):
    notes = []
    words = sorted(words, key=lambda w: w.start)
    first_in_line = {}
    for w in words:
        first_in_line.setdefault(w.line, w)
    for w in words:
        trim_to_voiced(w, times, voiced)
    fix_overlaps(words)

    for w in words:
        syls = syllabify(w.text, lang)
        wts = [len(s) + 2 for s in syls]
        tot, acc = sum(wts), 0
        for si, syl in enumerate(syls):
            t0 = w.start + (w.end - w.start) * acc / tot
            acc += wts[si]
            t1 = w.start + (w.end - w.start) * acc / tot
            lead = " " if (si == 0 and first_in_line[w.line] is not w) else ""
            i0 = int(np.searchsorted(times, t0))
            i1 = max(int(np.searchsorted(times, t1)), i0 + 1)
            frames = [(times[i], midi[i]) for i in range(i0, min(i1, len(times)))
                      if voiced[i]]
            if t1 - t0 >= melisma_min and len(frames) > 24:
                segs = split_pitch_segments(frames)
                # merge neighbours that round to the same semitone
                merged = [segs[0]]
                for sg in segs[1:]:
                    if round(seg_pitch(sg)) == round(seg_pitch(merged[-1])):
                        merged[-1] = merged[-1] + sg
                    else:
                        merged.append(sg)
                segs = merged
            else:
                segs = [frames] if frames else []
            if not segs:
                notes.append(Note(t0, t1, None, lead + syl, w.line))
                continue
            bounds = [t0]
            for a, b in zip(segs, segs[1:]):
                bounds.append((a[-1][0] + b[0][0]) / 2)
            bounds.append(t1)
            for k, seg in enumerate(segs):
                pf = seg_pitch(seg) - PITCH_BASE + 12 * octave_shift
                notes.append(Note(bounds[k], bounds[k + 1], int(round(pf)),
                                  (lead + syl) if k == 0 else "~", w.line, pf=pf))
    # fill unpitched notes
    last = None
    for n in notes:
        if n.pitch is None:
            n.pitch = last
        else:
            last = n.pitch
    nxt = next((n.pitch for n in notes if n.pitch is not None), 0)
    for n in notes:
        if n.pitch is None:
            n.pitch = nxt
    fold_octaves(notes)
    return notes


KEY_NAMES = "C C# D D# E F F# G G# A A# B".split()
MAJOR_PCS = (0, 2, 4, 5, 7, 9, 11)       # major scale == its relative minor


def estimate_key(midi, voiced, act=None):
    """Which of the 12 diatonic scales holds the most singing?  Uses every
    voiced frame of the vocal track.  -> (tonic, best_fraction, runner_up)"""
    n = len(midi) if act is None else min(len(midi), len(act))
    mask = voiced[:n].copy()
    if act is not None:
        mask &= act[:n]
    m = midi[:n][mask]
    m = m[~np.isnan(m)]
    if len(m) < 300:
        return None
    hist = np.bincount(np.round(m).astype(int) % 12, minlength=12).astype(float)
    scores = [sum(hist[(t + d) % 12] for d in MAJOR_PCS) / hist.sum() for t in range(12)]
    order = np.argsort(scores)[::-1]
    return int(order[0]), float(scores[order[0]]), float(scores[order[1]])


def snap_to_key(notes, tonic):
    """Move out-of-scale notes to the nearest scale tone (judged on the
    un-rounded pitch).  Long, steady chromatic notes are left alone."""
    scale = {(tonic + d) % 12 for d in MAJOR_PCS}
    changed = 0
    for n in notes:
        if n.pitch % 12 in scale:
            continue
        pf = n.pf if n.pf is not None else float(n.pitch)
        if (n.t1 - n.t0) >= 0.6 and abs(pf - n.pitch) <= 0.2:
            continue
        cands = [c for c in (n.pitch - 1, n.pitch + 1) if c % 12 in scale]
        if cands:
            n.pitch = min(cands, key=lambda c: (abs(c - pf), c))
            changed += 1
    return changed


def quantize(notes, gap_s, bpm, min_len=2):
    bl = BEAT_NUM / bpm
    prev_end = 0
    for n in notes:
        b0 = max(int(round((n.t0 - gap_s) / bl)), prev_end)
        b1 = max(int(round((n.t1 - gap_s) / bl)), b0 + min_len)
        n.b0, n.b1 = b0, b1
        prev_end = b1


def _words_of(line_notes):
    """Split one line's notes into words: [[note, ...], ...]."""
    words = []
    for i, n in enumerate(line_notes):
        t = n.text
        if i == 0 or (t.startswith(" ") and t.strip() not in ("~", "-")):
            words.append([n])
        else:
            words[-1].append(n)
    return words


def _norm_line(line_notes):
    return re.sub(r"[^a-z0-9 ]", "", "".join(
        n.text for n in line_notes if n.text.strip() not in ("~", "-")).lower()).strip()


def group_lines(notes):
    """Consecutive notes sharing a line id -> [[note, ...], ...] in order."""
    out = []
    for n in notes:
        if out and out[-1][-1].line == n.line:
            out[-1].append(n)
        else:
            out.append([n])
    return out


def mark_golden(notes, target=0.07, title=""):
    """Golden notes the way hand-made charts use them: a few phrase-ending
    runs (usually the last 1-3 words of a line) on the hard or memorable bits,
    spread over the song, worth roughly 10-15% of the score.

    Golden beats score double, so `target` = 7% of sung beats gives about
    13% of the points.  Phrases are ranked by long held notes, high pitch,
    big leaps, melisma and hook lines (repeated lines / the song title); no two
    neighbouring lines and no repeated lyric line is picked twice."""
    for n in notes:
        if n.kind == "*":
            n.kind = ":"
    lines = group_lines(notes)
    sung = [n for n in notes if n.kind in ":*"]
    total = sum(n.b1 - n.b0 for n in sung)
    if not lines or total <= 0:
        return 0
    lens = sorted(n.b1 - n.b0 for n in sung)
    med_len = max(lens[len(lens) // 2], 1)
    ps = np.array([n.pitch for n in sung], dtype=float)
    p_med, p_sd = float(np.median(ps)), float(np.std(ps)) or 1.0
    texts = [_norm_line(l) for l in lines]
    counts = {}
    for t in texts:
        counts[t] = counts.get(t, 0) + 1
    title_words = {w for w in re.sub(r"[^a-z0-9 ]", "", title.lower()).split() if len(w) > 2}

    cands = []
    cap = max(0.2 * target * total, 8)            # no single phrase eats the budget
    for li, ln in enumerate(lines):
        words = [[n for n in w if n.kind == ":"] for w in _words_of(ln)]
        words = [w for w in words if w]
        if len(words) < 2:                        # lone ad-libs make poor golden lines
            continue
        pw = []                                   # trailing words of the line
        for w in reversed(words):
            if pw and sum(n.b1 - n.b0 for x in [w] + pw for n in x) > cap:
                break
            pw.insert(0, w)
            notes_n = sum(len(x) for x in pw)
            beats = sum(n.b1 - n.b0 for x in pw for n in x)
            if (notes_n >= 3 and beats >= 6) or len(pw) >= 3 or notes_n >= 8:
                break
        phrase = [n for w in pw for n in w]
        if sum(n.b1 - n.b0 for n in phrase) > 2 * cap:
            continue
        beats = sum(n.b1 - n.b0 for n in phrase)
        held = max(n.b1 - n.b0 for n in phrase) / med_len
        high = (np.mean([n.pitch for n in phrase]) - p_med) / p_sd
        jump = max([abs(a.pitch - b.pitch) for a, b in zip(phrase, phrase[1:])] or [0])
        melisma = sum(1 for n in phrase if n.text.strip() == "~")
        hook = (counts[texts[li]] >= 2) + bool(title_words & set(texts[li].split()))
        score = (0.5 * min(held, 4) + 0.7 * max(high, 0) + 0.15 * min(jump, 7)
                 + 0.3 * min(melisma, 3) + 0.8 * hook)
        cands.append((score, li, phrase, beats))
    cands.sort(key=lambda c: -c[0])
    picked, used_text, got = set(), set(), 0
    for score, li, phrase, beats in cands:
        if got >= target * total:
            break
        if li - 1 in picked or li + 1 in picked or texts[li] in used_text:
            continue
        if got + beats > target * total * 1.3 and got > 0:
            continue
        for n in phrase:
            n.kind = "*"
        picked.add(li)
        used_text.add(texts[li])
        got += beats
    return len(picked)


def tidy_lines(notes, max_words=8, min_words=3):
    """Renumber lines in order, fold ad-lib 'lines' that sit inside another
    line back into it, and split lines longer than `max_words` words at the
    most natural point (a pause or a comma, near the middle)."""
    lines = group_lines(notes)
    merged = []
    for i, ln in enumerate(lines):
        if (merged and i + 1 < len(lines) and lines[i + 1][0].line == merged[-1][0].line
                and ln[0].line != merged[-1][0].line):
            for n in ln:                          # ad-lib in the middle of a line
                n.line = merged[-1][0].line
                if n is ln[0] and not n.text.startswith(" ") and n.text.strip() != "~":
                    n.text = " " + n.text
            merged[-1].extend(ln)
        elif merged and ln[0].line == merged[-1][0].line:
            merged[-1].extend(ln)
        else:
            merged.append(list(ln))

    def split(ln):
        words = _words_of(ln)
        if len(words) <= max_words:
            return [ln]
        best, best_i = None, None
        for i in range(min_words, len(words) - min_words + 1):
            prev, nxt = words[i - 1], words[i]
            pause = nxt[0].t0 - prev[-1].t1
            comma = prev[-1].text.rstrip().endswith((",", ";", ":", "!", "?")) or any(
                n.text.rstrip().endswith((",", ";", ":", "!", "?")) for n in prev)
            balance = abs(i - len(words) / 2) / len(words)
            sc = 4 * min(pause, 1.0) + 1.5 * comma - 2 * balance
            if best is None or sc > best:
                best, best_i = sc, i
        if best_i is None:
            return [ln]
        a = [n for w in words[:best_i] for n in w]
        b = [n for w in words[best_i:] for n in w]
        return split(a) + split(b)

    out_lines = [part for ln in merged for part in split(ln)]
    for li, ln in enumerate(out_lines):
        for n in ln:
            n.line = li
        if ln[0].text.startswith(" "):
            ln[0].text = ln[0].text.lstrip()
    return len(out_lines)


HEADER_ORDER = ("TITLE", "ARTIST", "LANGUAGE", "EDITION", "GENRE", "YEAR", "CREATOR",
                "MP3", "COVER", "BACKGROUND", "VIDEO", "VIDEOGAP", "START", "END",
                "PREVIEWSTART", "BPM", "GAP")


def write_txt(path, opts, notes, bpm, gap_ms, mp3_name, meta):
    hdr = {"TITLE": opts.title, "ARTIST": opts.artist,
           "LANGUAGE": meta.get("language", "English"),
           "GENRE": meta.get("genre"), "YEAR": meta.get("year"),
           "MP3": mp3_name, "BPM": f"{bpm:.2f}", "GAP": str(gap_ms)}
    for k, v in (meta.get("tags") or {}).items():   # carried-over / detected tags
        if v and not hdr.get(k.upper()):
            hdr[k.upper()] = v
    lines = [f"#{k}:{hdr[k]}" for k in HEADER_ORDER if hdr.get(k)]
    cur = notes[0].line
    for i, n in enumerate(notes):
        if n.line != cur:
            prev = notes[i - 1]
            lines.append(f"- {(prev.b1 + n.b0) // 2}")
            cur = n.line
        lines.append(f"{n.kind} {n.b0} {n.b1 - n.b0} {n.pitch} {n.text}")
    lines.append("E")
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(lines) + "\n")


# --------------------------------------------------------------------------
# main pipeline
# --------------------------------------------------------------------------
LANGS = {"en": "English", "de": "German", "es": "Spanish", "fr": "French",
         "it": "Italian", "pt": "Portuguese", "nl": "Dutch", "pl": "Polish",
         "sv": "Swedish", "ja": "Japanese", "ko": "Korean"}


def clean_title(artist, title):
    """Strip a leading 'Artist - ' from the title (tags often include it)."""
    if not artist or not title:
        return title
    pat = r"^\s*" + re.escape(artist.strip()) + r"\s*[-\u2013\u2014:]\s*"
    cleaned = re.sub(pat, "", title, count=1, flags=re.IGNORECASE)
    return cleaned.strip() or title


def read_tags(path):
    meta = {}
    try:
        import mutagen
        f = mutagen.File(path, easy=True)
        if f:
            for k, dst in (("title", "title"), ("artist", "artist"),
                           ("genre", "genre"), ("date", "year")):
                if f.get(k):
                    meta[dst] = str(f[k][0])[:4] if k == "date" else str(f[k][0])
    except Exception:
        pass
    if meta.get("title") and meta.get("artist"):
        meta["title"] = clean_title(meta["artist"], meta["title"])
    return meta


IMAGE_EXT = (".jpg", ".jpeg", ".png")
VIDEO_EXT = (".mp4", ".avi", ".mkv", ".webm", ".mpg", ".mpeg", ".divx", ".flv", ".mov", ".m4v")
CARRY_TAGS = ("EDITION", "GENRE", "YEAR", "CREATOR", "COVER", "BACKGROUND", "VIDEO",
              "VIDEOGAP", "START", "END", "PREVIEWSTART")
FILE_TAGS = ("COVER", "BACKGROUND", "VIDEO")


def read_header(path):
    """#TAG:value pairs of an UltraStar chart, or None if it isn't one."""
    hdr = {}
    try:
        with open(path, "rb") as f:
            raw = f.read(64 * 1024)
    except OSError:
        return None
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("cp1252", errors="replace")
    for ln in text.splitlines():
        if ln.startswith("#"):
            k, _, v = ln[1:].partition(":")
            hdr[k.strip().upper()] = v.strip()
        elif ln.strip():
            break
    return hdr if "BPM" in hdr and "TITLE" in hdr else None


def _same_song(hdr, artist, title):
    a = hdr.get("ARTIST", "").casefold().strip()
    t = clean_title(hdr.get("ARTIST", ""), hdr.get("TITLE", "")).casefold().strip()
    return a == artist.casefold().strip() and t == title.casefold().strip()


def _embedded_cover(mp3):
    """(bytes, ext) of cover art embedded in the audio file, or None."""
    try:
        import mutagen
        f = mutagen.File(mp3)
        if f is None or f.tags is None:
            return None
        if hasattr(f.tags, "getall"):                       # ID3 (mp3)
            pics = f.tags.getall("APIC")
            if pics:
                pic = next((p for p in pics if getattr(p, "type", 0) == 3), pics[0])
                return pic.data, ".png" if "png" in (pic.mime or "") else ".jpg"
        if getattr(f, "pictures", None):                    # FLAC
            pic = f.pictures[0]
            return pic.data, ".png" if "png" in (pic.mime or "") else ".jpg"
        covr = f.tags.get("covr") if hasattr(f.tags, "get") else None   # MP4/M4A
        if covr:
            return bytes(covr[0]), ".png" if getattr(covr[0], "imageformat", 0) == 14 else ".jpg"
    except Exception:
        return None
    return None


def collect_tags(mp3, out, name, own_txt, artist, title, log):
    """Header tags the bare pipeline can't know: carried over from an existing
    chart of the same song in the output folder (e.g. a hand-made one), plus
    cover art and video found next to the song (copied into the output
    folder) or embedded in the audio file."""
    tags = {}
    donors = []
    for fn in sorted(os.listdir(out)):
        p = os.path.join(out, fn)
        if not fn.lower().endswith(".txt") or not os.path.isfile(p):
            continue
        hdr = read_header(p)
        if hdr and _same_song(hdr, artist, title):
            is_own = os.path.abspath(p) == os.path.abspath(own_txt)
            donors.append((is_own, -sum(k in hdr for k in CARRY_TAGS), fn, hdr))
    for _, _, fn, hdr in sorted(donors):
        for k in CARRY_TAGS:
            v = hdr.get(k)
            if not v or k in tags:
                continue
            if k in FILE_TAGS and not os.path.isfile(os.path.join(out, v)):
                continue
            tags[k] = v
    if donors and tags:
        log(f"  header tags carried over from {sorted(donors)[0][2]}: {', '.join(tags)}")

    src_dir = os.path.dirname(os.path.abspath(mp3))
    base = os.path.splitext(os.path.basename(mp3))[0]

    def find(exts, stems):
        for d in (out, src_dir):
            for stem in stems:
                for ext in exts:
                    for e in (ext, ext.upper()):
                        p = os.path.join(d, stem + e)
                        if os.path.isfile(p):
                            return p
        return None

    def bring(p):
        """Copy p into the output folder as '<name><ext>'; return its file name."""
        dst = os.path.join(out, name + os.path.splitext(p)[1].lower())
        if os.path.abspath(os.path.dirname(p)) == os.path.abspath(out):
            return os.path.basename(p)
        if not os.path.exists(dst):
            log(f"  copying {os.path.basename(p)} into the song folder")
            shutil.copyfile(p, dst)
        return os.path.basename(dst)

    if "COVER" not in tags:
        p = find(IMAGE_EXT, (name, base, name + " [CO]", base + " [CO]",
                             "cover", "folder", "front", "Cover", "Folder", "Front"))
        if p:
            tags["COVER"] = bring(p)
        else:
            art = _embedded_cover(mp3)
            if art:
                fn = name + art[1]
                with open(os.path.join(out, fn), "wb") as f:
                    f.write(art[0])
                tags["COVER"] = fn
                log("  cover art taken from the audio file's tags")
    if "BACKGROUND" not in tags:
        p = find(IMAGE_EXT, (name + " [BG]", base + " [BG]"))
        if p:
            tags["BACKGROUND"] = bring(p)
    if "VIDEO" not in tags:
        p = find(VIDEO_EXT, (name, base))
        if p:
            tags["VIDEO"] = bring(p)
            tags.setdefault("VIDEOGAP", "0")
    return tags


def generate(opts, log=print):
    import librosa
    meta = read_tags(opts.mp3)
    base = os.path.splitext(os.path.basename(opts.mp3))[0]
    if not opts.title:
        opts.title = meta.get("title") or (base.split(" - ", 1)[-1])
    if not opts.artist:
        opts.artist = meta.get("artist") or (base.split(" - ", 1)[0] if " - " in base else "Unknown")
    # tags/filenames often hold "Artist - Title" in the title field
    opts.title = clean_title(opts.artist, opts.title)
    meta["language"] = LANGS.get(opts.language, opts.language)
    if os.name == "nt":
        has_cublas = any(os.path.exists(os.path.join(d, "cublas64_12.dll"))
                         for d in DLL_DIRS)
        log(f"CUDA DLL folders registered: {len(DLL_DIRS)}; "
            f"cublas64_12.dll {'found' if has_cublas else 'NOT found'}")
        for d in DLL_DIRS:
            log("  " + d)

    log(f"Loading {opts.mp3}")
    mix, _ = librosa.load(opts.mp3, sr=SR, mono=True)
    vocals = mix
    work_root = os.path.join(opts.out_dir, ".work")    # Demucs scratch files
    os.makedirs(work_root, exist_ok=True)
    tmp = tempfile.mkdtemp(prefix="usmaker_", dir=work_root)
    try:
        if opts.use_demucs:
            vp = separate_vocals(opts.mp3, tmp, log)
            if vp:
                vocals, _ = librosa.load(vp, sr=SR, mono=True)
        bpm = opts.bpm or estimate_bpm(mix, SR, log)
        times, midi, voiced = track_pitch(vocals, log)
        act = activity_mask(vocals, voiced, log)
        audio_end = len(vocals) / SR

        lyric_lines, windows = None, None
        fetched = None
        if opts.lyrics:
            lyric_lines, windows = read_lyrics(opts.lyrics, opts.keep_backing)
            if windows and not opts.use_synced:
                log("  lyrics file has timestamps - ignored (synced lyrics off)")
                windows = None
        elif opts.fetch_lyrics:
            fetched = fetch_lyrics(opts.artist, opts.title, len(mix) / SR, log)
            if fetched and fetched.get("synced") and opts.use_synced:
                entries = parse_lrc(fetched["synced"])
                lines, wins = lrc_to_lines(entries, opts.keep_backing)
                if len(lines) >= 3:
                    lyric_lines, windows = lines, wins
                    log(f"  using time-synced lyrics ({len(lines)} timed lines)")
            if lyric_lines is None and fetched and fetched.get("plain"):
                lyric_lines = parse_lyrics(fetched["plain"], opts.keep_backing)
            if lyric_lines is None and fetched and fetched.get("synced"):
                lyric_lines, windows = lrc_to_lines(parse_lrc(fetched["synced"]),
                                                    opts.keep_backing)
                if not opts.use_synced:
                    windows = None
        prompt = " ".join(" ".join(l) for l in lyric_lines)[:400] if lyric_lines else None
        asr = transcribe(vocals, opts, log, prompt)
        if not asr:
            raise RuntimeError("No speech/singing detected by Whisper.")
        if lyric_lines:
            log("Aligning supplied lyrics to transcription...")
            words = align_lyrics(lyric_lines, asr, act, audio_end, opts.include_extras,
                                 windows, log)
            log(f"  {sum(1 for w in words if w.extra)} extra sung words kept (not in lyrics)")
        else:
            words = [w for w in asr if active_frac(act, w.start, w.end) >= 0.25]
            log(f"  dropped {len(asr) - len(words)} words heard where nobody is singing")
            assign_lines(words)
        notes = build_notes(words, times, midi, voiced,
                            opts.language, opts.octave_shift)
        if opts.snap_key:
            key = estimate_key(midi, voiced, act)
            if key is None:
                log("Key: not enough singing to detect - pitches left as measured")
            else:
                tonic, f1, f2 = key
                log(f"Key: {KEY_NAMES[tonic]} major / {KEY_NAMES[(tonic + 9) % 12]} minor "
                    f"({f1 * 100:.0f}% of singing in scale, next best {f2 * 100:.0f}%)")
                if f1 >= 0.85 and f1 - f2 >= 0.02:
                    log(f"  snapped {snap_to_key(notes, tonic)} out-of-scale notes")
                else:
                    log("  key not clear enough - pitches left as measured")
        nlines = tidy_lines(notes, max_words=opts.max_line_words)
        log(f"{nlines} lyric lines (max {opts.max_line_words} words each)")
        gap_s = notes[0].t0
        quantize(notes, gap_s, bpm)
        if opts.golden:
            k = mark_golden(notes, opts.golden_fraction, opts.title)
            log(f"Golden notes on {k} phrases")

        name = re.sub(r'[<>:"/\\|?*]', "_", f"{opts.artist} - {opts.title}")
        out = os.path.join(opts.out_dir, name)
        os.makedirs(out, exist_ok=True)
        dst_mp3 = os.path.join(out, name + ".mp3")
        if not (os.path.exists(dst_mp3) and os.path.samefile(opts.mp3, dst_mp3)):
            shutil.copyfile(opts.mp3, dst_mp3)
        txt = os.path.join(out, name + ".txt")
        meta["tags"] = collect_tags(opts.mp3, out, name, txt, opts.artist, opts.title, log)
        if fetched:
            for ext, key_ in (("txt", "plain"), ("lrc", "synced")):
                if fetched.get(key_):
                    with open(os.path.join(out, f"fetched_lyrics.{ext}"), "w",
                              encoding="utf-8") as f:
                        f.write(fetched[key_])
        write_txt(txt, opts, notes, bpm, int(round(gap_s * 1000)), name + ".mp3", meta)
        log(f"Done: {len(notes)} notes -> {txt}")
        return txt
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# --------------------------------------------------------------------------
# preview: piano roll with playback, optional reference chart overlay
# --------------------------------------------------------------------------
def load_ultrastar(path):
    """Read an UltraStar .txt -> dict(notes, lines, mp3, title, end)."""
    hdr, notes, breaks = {}, [], []
    with open(path, "rb") as f:
        raw = f.read()
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:          # older charts are often Windows-1252
        text = raw.decode("cp1252", errors="replace")
    for ln in text.splitlines():
        if ln.startswith("#"):
            k, _, v = ln[1:].partition(":")
            hdr[k.strip().upper()] = v.strip()
        elif len(ln) > 2 and ln[0] in ":*FRG" and ln[1] == " ":
            p = ln.split(" ", 4)
            if len(p) >= 4:
                try:
                    notes.append((p[0], int(p[1]), int(p[2]), int(p[3]),
                                  p[4] if len(p) > 4 else ""))
                except ValueError:
                    pass
        elif ln.startswith("-") and len(ln.split()) >= 2:
            try:
                breaks.append(int(ln.split()[1]))
            except ValueError:
                pass
        elif ln.strip() == "E":
            break
    if not hdr.get("BPM"):
        raise ValueError(f"{os.path.basename(path)} has no #BPM line - not an UltraStar chart?")
    bpm = float(hdr["BPM"].replace(",", "."))
    gap = float(hdr.get("GAP", "0").replace(",", ".")) / 1000.0
    bl = BEAT_NUM / bpm
    out = [dict(kind=k, start=gap + b * bl, end=gap + (b + l) * bl, pitch=p, text=t)
           for k, b, l, p, t in notes]
    cuts = [gap + b * bl for b in breaks]
    lines, cur, ci = [], [], 0
    for n in out:
        while ci < len(cuts) and n["start"] >= cuts[ci] and cur:
            lines.append(cur)
            cur, ci = [], ci + 1
        cur.append(n)
    if cur:
        lines.append(cur)
    line_info = [(l[0]["start"], l[-1]["end"],
                  "".join(n["text"] for n in l if n["text"].strip() != "~").strip())
                 for l in lines]
    mp3 = hdr.get("MP3") or hdr.get("AUDIO") or ""
    if mp3:
        mp3 = os.path.join(os.path.dirname(os.path.abspath(path)), mp3)
    return dict(notes=out, lines=line_info, cuts=cuts, mp3=mp3,
                end=max((n["end"] for n in out), default=0.0))


def preview_geometry(song, pps, row_h, pmin, pmax, top=22):
    """Pixel rectangles for every note: [(x0, y0, x1, y1, note)]."""
    rects = []
    for n in song["notes"]:
        y = top + (pmax - n["pitch"]) * row_h
        rects.append((n["start"] * pps, y, max(n["end"] * pps, n["start"] * pps + 2),
                      y + row_h - 1, n))
    return rects


class PreviewWindow:
    BG, GRID, TXT = "#1e1e24", "#2e2e38", "#d8d8df"
    NOTE, GOLD, FREE, REF, CUR = "#4f8ef7", "#f5c542", "#8a8a95", "#ff7a59", "#ff4040"
    LANE, TOP = 28, 22

    def __init__(self, master, path, ref_path=None):
        import tkinter as tk
        from tkinter import ttk
        self.tk = tk
        self.song = load_ultrastar(path)
        self.ref = load_ultrastar(ref_path) if ref_path else None
        allnotes = self.song["notes"] + (self.ref["notes"] if self.ref else [])
        if not allnotes:
            raise ValueError("no notes found in " + path)
        self.pmin = min(n["pitch"] for n in allnotes) - 1
        self.pmax = max(n["pitch"] for n in allnotes) + 1
        self.row_h, self.pps = 12, 80.0
        self.duration = max(n["end"] for n in allnotes) + 2.0
        self.base, self.playing, self.started, self.alive = 0.0, False, False, True
        self.pg, self.audio_msg = None, ""
        self._init_audio()

        self.win = tk.Toplevel(master) if master is not None else tk.Tk()
        title = "Preview - " + os.path.basename(path)
        if ref_path:
            title += "  (outlined = " + os.path.basename(ref_path) + ")"
        self.win.title(title)
        self.win.geometry("1150x540")
        bar = ttk.Frame(self.win)
        bar.pack(fill="x", padx=4, pady=3)
        # takefocus=False: a focused button would also act on Space, so the
        # window's Space binding and the button would toggle twice
        self.play_btn = ttk.Button(bar, text="Play  (Space)", command=self.toggle,
                                   takefocus=False)
        self.play_btn.pack(side="left")
        ttk.Button(bar, text="|<", width=3, command=lambda: self.seek(0),
                   takefocus=False).pack(side="left", padx=2)
        ttk.Button(bar, text="Zoom -", width=7, command=lambda: self.zoom(0.7),
                   takefocus=False).pack(side="left")
        ttk.Button(bar, text="Zoom +", width=7, command=lambda: self.zoom(1.4),
                   takefocus=False).pack(side="left")
        self.show_text = tk.BooleanVar(value=True)
        ttk.Checkbutton(bar, text="Syllables", variable=self.show_text,
                        command=self.redraw, takefocus=False).pack(side="left", padx=8)
        self.time_lbl = ttk.Label(bar, text="0:00.0", width=8)
        self.time_lbl.pack(side="left")
        self.info_lbl = ttk.Label(bar, text=self.audio_msg or "click the roll to seek; "
                                  "Ctrl+wheel zooms; arrows seek 5 s")
        self.info_lbl.pack(side="left", padx=8)
        self.line_lbl = ttk.Label(self.win, text="", font=("Segoe UI", 13))
        self.line_lbl.pack(fill="x", padx=8)
        body = ttk.Frame(self.win)
        body.pack(fill="both", expand=True)
        self.axis = tk.Canvas(body, width=46, bg=self.BG, highlightthickness=0)
        self.axis.pack(side="left", fill="y")
        self.cv = tk.Canvas(body, bg=self.BG, highlightthickness=0)
        self.cv.pack(side="left", fill="both", expand=True)
        hbar = ttk.Scrollbar(self.win, orient="horizontal", command=self.cv.xview)
        hbar.pack(fill="x")
        self.cv.configure(xscrollcommand=hbar.set)
        self.cursor = None
        self.redraw()

        w = self.win
        w.bind("<space>", lambda e: self.toggle())
        w.bind("<Left>", lambda e: self.seek(self.position() - 5))
        w.bind("<Right>", lambda e: self.seek(self.position() + 5))
        self.cv.bind("<Button-1>", lambda e: self.seek(self.cv.canvasx(e.x) / self.pps))
        self.cv.bind("<MouseWheel>", self._wheel)
        self.cv.bind("<Configure>", self._resized)
        self._resize_job = None
        w.bind("<Destroy>", self._destroyed)
        self.cv.focus_set()
        self.tick()

    # ---- audio --------------------------------------------------------
    def _init_audio(self):
        mp3 = self.song["mp3"]
        if not mp3 or not os.path.exists(mp3):
            self.audio_msg = "audio file not found - display only"
            return
        try:
            import pygame
            pygame.mixer.init()
            pygame.mixer.music.load(mp3)
            self.pg = pygame
        except ImportError:
            self.audio_msg = "for playback:  pip install pygame"
        except Exception as e:
            self.audio_msg = f"audio unavailable: {e}"

    def position(self):
        if self.pg and self.started:
            p = self.pg.mixer.music.get_pos()
            if p >= 0:
                return self.base + p / 1000.0
            if self.playing:                      # reached the end
                self.playing, self.started = False, False
                self.base = self.duration
                self.play_btn.config(text="Play  (Space)")
        return self.base

    def _play_from(self, t):
        """Start playback at t seconds (formats without seeking start at 0)."""
        try:
            self.pg.mixer.music.play(start=t)
            self.base = t
        except self.pg.error:
            self.pg.mixer.music.play()
            self.base = 0.0
            self.info_lbl.config(text="this audio format can't seek - playing from the start")

    def toggle(self):
        if not self.pg:
            self.info_lbl.config(text=self.audio_msg)
            return
        m = self.pg.mixer.music
        if not self.started:
            if self.base >= self.duration - 0.5:  # at the end: start over
                self.base = 0.0
            self._play_from(self.base)
            self.started, self.playing = True, True
        elif self.playing:
            m.pause()
            self.playing = False
        else:
            m.unpause()
            self.playing = True
        self.play_btn.config(text="Pause  (Space)" if self.playing else "Play  (Space)")

    def seek(self, t):
        t = max(0.0, min(t, self.duration))
        self.base = t
        if self.pg:
            self._play_from(t)
            t = self.base
            self.started = True
            if not self.playing:
                self.pg.mixer.music.pause()
        self.draw_cursor(t)

    # ---- drawing ------------------------------------------------------
    def zoom(self, f):
        t = self.position()
        self.pps = max(15.0, min(600.0, self.pps * f))
        self.redraw()
        total = self.duration * self.pps
        self.cv.xview_moveto(max(0.0, (t * self.pps - 200) / total))

    def _resized(self, e):
        """Stretch the semitone rows to fill the window height."""
        rows = self.pmax - self.pmin + 1
        row_h = int(min(max((e.height - self.TOP - self.LANE) / rows, 8), 28))
        if row_h != self.row_h:
            self.row_h = row_h
            if self._resize_job:
                self.win.after_cancel(self._resize_job)
            self._resize_job = self.win.after(80, self._redraw_after_resize)

    def _redraw_after_resize(self):
        self._resize_job = None
        if self.alive:
            self.redraw()

    def _wheel(self, e):
        if e.state & 0x4:                          # Ctrl held
            self.zoom(1.15 if e.delta > 0 else 0.87)
        else:
            self.cv.xview_scroll(-1 if e.delta > 0 else 1, "units")

    def redraw(self):
        cv, ax = self.cv, self.axis
        cv.delete("all")
        ax.delete("all")
        W = self.duration * self.pps
        H = self.TOP + (self.pmax - self.pmin + 1) * self.row_h + self.LANE
        cv.configure(scrollregion=(0, 0, W, H))
        ax.configure(height=H)
        for p in range(self.pmin, self.pmax + 1):
            y = self.TOP + (self.pmax - p) * self.row_h
            midi = p + PITCH_BASE
            c_row = midi % 12 == 0
            cv.create_line(0, y + self.row_h, W, y + self.row_h,
                           fill="#40404c" if c_row else self.GRID)
            ax.create_text(42, y + self.row_h / 2, anchor="e", fill=self.TXT,
                           font=("Segoe UI", 7),
                           text=f"{KEY_NAMES[midi % 12]}{midi // 12 - 1}")
        step = 1 if self.pps >= 120 else 5
        for s in range(0, int(self.duration) + 1, step):
            x = s * self.pps
            cv.create_line(x, self.TOP - 4, x, H - self.LANE, fill=self.GRID)
            cv.create_text(x + 2, 2, anchor="nw", fill="#8a8a95", font=("Segoe UI", 7),
                           text=f"{s // 60}:{s % 60:02d}")
        for t in self.song["cuts"]:
            cv.create_line(t * self.pps, self.TOP, t * self.pps, H - self.LANE,
                           fill="#5a5a68", dash=(2, 3))
        if self.ref:                               # reference chart: outlines
            for x0, y0, x1, y1, n in preview_geometry(self.ref, self.pps, self.row_h,
                                                      self.pmin, self.pmax, self.TOP):
                cv.create_rectangle(x0, y0, x1, y1, outline=self.REF, width=2)
        last_text_x = -1e9
        for x0, y0, x1, y1, n in preview_geometry(self.song, self.pps, self.row_h,
                                                  self.pmin, self.pmax, self.TOP):
            fill = self.GOLD if n["kind"] == "*" else self.FREE if n["kind"] in "FR" else self.NOTE
            cv.create_rectangle(x0, y0, x1, y1, fill=fill, outline="")
            txt = n["text"].strip()
            if self.show_text.get() and txt and txt != "~" and x0 > last_text_x:
                cv.create_text(x0 + 1, H - self.LANE + 4, anchor="nw", fill=self.TXT,
                               font=("Segoe UI", 8), text=txt)
                last_text_x = x0 + 6.5 * len(txt) + 4
        self.cursor = cv.create_line(0, 0, 0, H, fill=self.CUR, width=2)
        self.draw_cursor(self.position())

    def draw_cursor(self, t):
        if self.cursor is None:
            return
        H = self.TOP + (self.pmax - self.pmin + 1) * self.row_h + self.LANE
        x = t * self.pps
        self.cv.coords(self.cursor, x, 0, x, H)
        self.time_lbl.config(text=f"{int(t) // 60}:{t % 60:04.1f}")
        for s, e, text in self.song["lines"]:
            if s - 0.3 <= t <= e + 0.3:
                self.line_lbl.config(text=text)
                break

    def tick(self):
        if not self.alive:
            return
        t = self.position()
        self.draw_cursor(t)
        if self.playing:
            total = self.duration * self.pps
            left, right = (v * total for v in self.cv.xview())
            x = t * self.pps
            if x > right - 80 or x < left:
                self.cv.xview_moveto(max(0.0, (x - 120) / total))
        self.win.after(40, self.tick)

    def _destroyed(self, e):
        if e.widget is self.win and self.alive:
            self.alive = False
            if self.pg:
                try:
                    self.pg.mixer.music.stop()
                except Exception:
                    pass


def show_preview(path, ref=None, master=None):
    w = PreviewWindow(master, path, ref)
    if master is None:
        w.win.mainloop()


# --------------------------------------------------------------------------
# GUI
# --------------------------------------------------------------------------
def run_gui():
    import tkinter as tk
    from tkinter import filedialog, ttk, scrolledtext

    root = tk.Tk()
    root.title("UltraStar Maker")
    root.geometry("860x600")
    q = queue.Queue()
    v = {k: tk.StringVar() for k in ("mp3", "lyrics", "title", "artist", "out")}
    v["out"].set(DEFAULT_OUT)
    lang = tk.StringVar(value="en")
    model = tk.StringVar(value="small")
    demucs = tk.BooleanVar(value=True)
    golden = tk.BooleanVar(value=True)
    fetchv = tk.BooleanVar(value=True)
    extrasv = tk.BooleanVar(value=True)
    syncedv = tk.BooleanVar(value=True)
    snapv = tk.BooleanVar(value=True)
    backingv = tk.BooleanVar(value=False)
    last = {"txt": None}
    octv = tk.IntVar(value=0)
    bpmv = tk.StringVar(value="")

    def row(r, label, var, browse=None):
        ttk.Label(root, text=label).grid(row=r, column=0, sticky="e", padx=6, pady=3)
        ttk.Entry(root, textvariable=var, width=60).grid(row=r, column=1, sticky="we")
        if browse:
            ttk.Button(root, text="...", width=3, command=browse).grid(row=r, column=2, padx=4)

    def pick_mp3():
        p = filedialog.askopenfilename(filetypes=[("Audio", "*.mp3 *.wav *.flac *.ogg *.m4a")])
        if p:
            v["mp3"].set(p)
            m = read_tags(p)
            v["title"].set(m.get("title", ""))
            v["artist"].set(m.get("artist", ""))

    def pick_lyrics():
        p = filedialog.askopenfilename(filetypes=[("Lyrics", "*.txt *.lrc"), ("All", "*.*")])
        if p:
            v["lyrics"].set(p)

    def pick_out():
        p = filedialog.askdirectory()
        if p:
            v["out"].set(p)

    row(0, "Song file", v["mp3"], pick_mp3)
    row(1, "Lyrics (optional)", v["lyrics"], pick_lyrics)
    row(2, "Title", v["title"])
    row(3, "Artist", v["artist"])
    row(4, "Output folder", v["out"], pick_out)
    ttk.Label(root, text="Language").grid(row=5, column=0, sticky="e")
    ttk.Combobox(root, textvariable=lang, values=["auto"] + list(LANGS), width=8).grid(row=5, column=1, sticky="w")
    ttk.Label(root, text="Whisper model").grid(row=6, column=0, sticky="e")
    ttk.Combobox(root, textvariable=model, width=12,
                 values=["tiny", "base", "small", "medium", "large-v3"]).grid(row=6, column=1, sticky="w")
    ttk.Label(root, text="Octave shift (0 = standard)").grid(row=7, column=0, sticky="e")
    ttk.Spinbox(root, from_=-3, to=3, textvariable=octv, width=5).grid(row=7, column=1, sticky="w")
    ttk.Label(root, text="UltraStar BPM (blank=auto)").grid(row=8, column=0, sticky="e")
    ttk.Entry(root, textvariable=bpmv, width=10).grid(row=8, column=1, sticky="w")
    opts_f = ttk.Frame(root)
    opts_f.grid(row=9, column=1, columnspan=2, rowspan=3, sticky="w")  # 4 rows inside
    for i, (text, var) in enumerate((
            ("Isolate vocals (Demucs, better but slow)", demucs),
            ("Keep ad-libs not in the lyrics (nah nah, ooh)", extrasv),
            ("Mark golden notes", golden),
            ("Look up lyrics online if none supplied (LRCLIB)", fetchv),
            ("Use time-synced lyrics (LRC) when available", syncedv),
            ("Snap to key (out-of-scale short notes)", snapv),
            ("Keep (backing vocals) from the lyrics", backingv))):
        ttk.Checkbutton(opts_f, text=text, variable=var).grid(
            row=i // 2, column=i % 2, sticky="w", padx=(0, 16))
    logbox = scrolledtext.ScrolledText(root, height=15)
    logbox.grid(row=13, column=0, columnspan=3, sticky="nsew", padx=6, pady=6)
    root.grid_rowconfigure(13, weight=1)
    root.grid_columnconfigure(1, weight=1)

    def log(msg):
        q.put(str(msg))

    def work(o):
        txt = ""
        try:
            txt = generate(o, log) or ""
        except Exception as e:
            import traceback
            log("ERROR: " + str(e))
            log(traceback.format_exc())
        q.put("__done__" + txt)

    def open_preview(chart, ref=None):
        try:
            show_preview(chart, ref, master=root)
        except Exception as e:
            import traceback
            log(f"Preview failed: {e}")
            log(traceback.format_exc())

    def preview_last():
        if last["txt"]:
            open_preview(last["txt"])

    def preview_existing():
        chart = filedialog.askopenfilename(title="Chart to preview",
                                           filetypes=[("UltraStar", "*.txt")])
        if not chart:
            return
        ref = filedialog.askopenfilename(
            title="Reference chart to overlay (optional - Cancel to skip)",
            initialdir=os.path.dirname(chart), filetypes=[("UltraStar", "*.txt")])
        open_preview(chart, ref or None)

    def start():
        if not v["mp3"].get():
            return
        btn.config(state="disabled")
        o = Options(mp3=v["mp3"].get(), out_dir=v["out"].get(), lyrics=v["lyrics"].get(),
                    title=v["title"].get(), artist=v["artist"].get(), language=lang.get(),
                    model=model.get(), use_demucs=demucs.get(), golden=golden.get(),
                    octave_shift=octv.get(), bpm=float(bpmv.get() or 0),
                    fetch_lyrics=fetchv.get(), include_extras=extrasv.get(),
                    use_synced=syncedv.get(), snap_key=snapv.get(),
                    keep_backing=backingv.get())
        threading.Thread(target=work, args=(o,), daemon=True).start()

    btns = ttk.Frame(root)
    btns.grid(row=12, column=0, columnspan=3, pady=6)
    btn = ttk.Button(btns, text="Generate", command=start)
    btn.pack(side="left", padx=4)
    prev_btn = ttk.Button(btns, text="Preview", command=preview_last, state="disabled")
    prev_btn.pack(side="left", padx=4)
    ttk.Button(btns, text="Preview existing file...",
               command=preview_existing).pack(side="left", padx=4)

    def poll():
        try:
            while True:
                m = q.get_nowait()
                if m.startswith("__done__"):
                    btn.config(state="normal")
                    if m[8:]:
                        last["txt"] = m[8:]
                        prev_btn.config(state="normal")
                else:
                    logbox.insert("end", m + "\n")
                    logbox.see("end")
        except queue.Empty:
            pass
        root.after(150, poll)

    poll()
    root.mainloop()


def main():
    if len(sys.argv) == 1:
        return run_gui()
    ap = argparse.ArgumentParser(description="Generate UltraStar txt from an MP3")
    ap.add_argument("mp3", nargs="?")
    ap.add_argument("--lyrics", default="", help="plain text or .lrc (time-synced) lyrics")
    ap.add_argument("--out", default=DEFAULT_OUT,
                    help=f"output folder (default: {DEFAULT_OUT})")
    ap.add_argument("--golden-fraction", type=float, default=0.07,
                    help="share of sung beats marked golden (default 0.07, about 13%% of points)")
    ap.add_argument("--max-line-words", type=int, default=8,
                    help="split lyric lines longer than this (default 8)")
    ap.add_argument("--keep-backing", action="store_true",
                    help="keep (backing vocals) in brackets from the lyrics; "
                         "by default they are left out, as in hand-made charts")
    ap.add_argument("--title", default="")
    ap.add_argument("--artist", default="")
    ap.add_argument("--language", default="en")
    ap.add_argument("--model", default="small")
    ap.add_argument("--no-demucs", action="store_true")
    ap.add_argument("--no-golden", action="store_true")
    ap.add_argument("--no-extras", action="store_true",
                    help="drop sung words that are not in the lyrics (ad-libs)")
    ap.add_argument("--no-fetch-lyrics", action="store_true",
                    help="don't look up lyrics online when --lyrics isn't given")
    ap.add_argument("--no-synced", action="store_true",
                    help="ignore LRC timestamps (from --lyrics or LRCLIB); use plain lyrics")
    ap.add_argument("--no-snap", action="store_true",
                    help="don't snap out-of-key notes to the detected scale")
    ap.add_argument("--preview", metavar="FILE", nargs="?", const=True, default=None,
                    help="open the preview window for FILE (an UltraStar .txt); with an "
                         "mp3 and no FILE, preview the generated chart")
    ap.add_argument("--ref", metavar="FILE", default=None,
                    help="reference chart to overlay in the preview (e.g. a 'Good' chart)")
    ap.add_argument("--octave", type=int, default=0)
    ap.add_argument("--bpm", type=float, default=0.0, help="UltraStar BPM; one beat = 15/BPM seconds")
    a = ap.parse_args()
    if isinstance(a.preview, str):
        if a.mp3:
            ap.error("--preview FILE previews an existing chart; to preview a new one "
                     "put --preview (no FILE) after the mp3")
        return show_preview(a.preview, a.ref)
    if not a.mp3:
        ap.error("an mp3 is required (or use --preview FILE)")
    txt = generate(Options(mp3=a.mp3, out_dir=a.out, lyrics=a.lyrics, title=a.title,
                     artist=a.artist, language=a.language, model=a.model,
                     use_demucs=not a.no_demucs, golden=not a.no_golden,
                     octave_shift=a.octave, bpm=a.bpm,
                     fetch_lyrics=not a.no_fetch_lyrics,
                     include_extras=not a.no_extras,
                     use_synced=not a.no_synced, snap_key=not a.no_snap,
                     golden_fraction=a.golden_fraction, max_line_words=a.max_line_words,
                     keep_backing=a.keep_backing))
    if a.preview:
        show_preview(txt, a.ref)


if __name__ == "__main__":
    main()
