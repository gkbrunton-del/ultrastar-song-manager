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
  python ultrastar_maker.py song.mp3 [--lyrics lyrics.txt] [--no-demucs] ...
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
    out_dir: str = "songs"
    lyrics: str = ""
    title: str = ""
    artist: str = ""
    language: str = "en"
    model: str = "small"
    use_demucs: bool = True
    golden: bool = True
    octave_shift: int = 0
    bpm: float = 0.0           # 0 = auto
    fetch_lyrics: bool = True  # look up lyrics online if no lyrics file given
    include_extras: bool = True  # keep sung words missing from the lyrics (ad-libs)
    use_synced: bool = True      # use time-synced (LRC) lyrics when available
    snap_key: bool = True        # snap notes to the detected musical key
    copy_audio: bool = True      # copy the song into the output folder
    cache_dir: str = ""          # if set: reuse separated vocals + pitch from here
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


def parse_lyrics(text):
    lines = []
    for ln in text.splitlines():
        ln = ln.strip()
        if not ln or re.fullmatch(r"\[.*\]|\(.*\)", ln):
            continue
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


def lrc_to_lines(entries):
    """-> (lyric_lines, windows): token lists and the (start, end) seconds in
    which each line is sung according to the LRC clock."""
    lines, windows = [], []
    for i, (t, body) in enumerate(entries):
        if not body or re.fullmatch(r"\[.*\]|\(.*\)", body):
            continue
        end = next((entries[k][0] for k in range(i + 1, len(entries))
                    if entries[k][0] > t), t + 8.0)
        lines.append(body.split())
        windows.append((t, min(end, t + 20.0)))
    return lines, windows


def read_lyrics(path):
    """-> (lines, windows or None).  .lrc / timestamped files give windows."""
    with open(path, encoding="utf-8", errors="replace") as f:
        text = f.read()
    if len(_LRC_TS.findall(text)) >= 3:
        lines, windows = lrc_to_lines(parse_lrc(text))
        if len(lines) >= 3:
            return lines, windows
    return parse_lyrics(text), None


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
    sm = difflib.SequenceMatcher(None, a, b, autojunk=False)
    times, firm, hint, extras = [None] * n, [None] * n, [None] * n, []
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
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

    win = None
    if windows and len(windows) >= len(first_idx):
        win = list(windows)
        # 1. the LRC clock may be offset from this recording: measure it
        diffs = [firm[first_idx[li]][0] - win[li][0]
                 for li in first_idx if firm[first_idx[li]] is not None]
        off = 0.0
        if len(diffs) >= 3:
            off = float(np.median(diffs))
            win = [(s + off, e + off) for s, e in win]
        if log:
            log(f"  synced lyrics: {len(diffs)} lines matched Whisper, "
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
        wts = [max(2, len(toks[m][1])) for m in range(k, j)]
        for m, tm in zip(range(k, j), spread(wts, left, right, act)):
            times[m] = tm
        prev_end = times[j - 1][1]
        k = j
    words = [Word(t, s, e, line=li) for (li, t), (s, e) in zip(toks, times)]
    for before, w in extras:
        prev_line = toks[before - 1][0] if before > 0 else -1
        words.append(Word(w.text, w.start, w.end, line=prev_line + 0.5,
                          prob=w.prob, extra=True))
    words.sort(key=lambda w: w.start)
    return words


def assign_lines(words, pause=0.7, max_words=9):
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


def mark_golden(notes):
    by_line = {}
    for n in notes:
        by_line.setdefault(n.line, []).append(n)
    for ns in by_line.values():
        best = max(ns, key=lambda n: n.b1 - n.b0)
        if best.b1 - best.b0 >= 4:
            best.kind = "*"


def write_txt(path, opts, notes, bpm, gap_ms, mp3_name, meta):
    lines = [f"#TITLE:{opts.title}", f"#ARTIST:{opts.artist}"]
    lines.append(f"#LANGUAGE:{meta.get('language', 'English')}")
    if meta.get("genre"):
        lines.append(f"#GENRE:{meta['genre']}")
    if meta.get("year"):
        lines.append(f"#YEAR:{meta['year']}")
    lines += [f"#MP3:{mp3_name}", f"#BPM:{bpm:.2f}", f"#GAP:{gap_ms}"]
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
    tmp = tempfile.mkdtemp(prefix="usmaker_")
    try:
        tag = "demucs" if opts.use_demucs else "mix"
        vcache = os.path.join(opts.cache_dir, f"vocals_{tag}.npy") if opts.cache_dir else ""
        pcache = os.path.join(opts.cache_dir, f"pitch_{tag}.npz") if opts.cache_dir else ""
        if vcache and os.path.exists(vcache):
            vocals = np.load(vcache)
            log(f"Using cached vocals ({tag})")
        elif opts.use_demucs:
            vp = separate_vocals(opts.mp3, tmp, log)
            if vp:
                vocals, _ = librosa.load(vp, sr=SR, mono=True)
            elif vcache:
                vcache = ""               # don't cache the full mix as "demucs"
        if vcache and not os.path.exists(vcache):
            os.makedirs(opts.cache_dir, exist_ok=True)
            np.save(vcache, vocals.astype(np.float32))
        bpm = opts.bpm or estimate_bpm(mix, SR, log)
        if vcache and pcache and os.path.exists(pcache):
            z = np.load(pcache)
            times, midi, voiced = z["times"], z["midi"], z["voiced"]
            log("Using cached pitch track")
        else:
            times, midi, voiced = track_pitch(vocals, log)
            if vcache and pcache:
                np.savez(pcache, times=times, midi=midi, voiced=voiced)
        act = activity_mask(vocals, voiced, log)
        audio_end = len(vocals) / SR

        lyric_lines, windows = None, None
        fetched = None
        if opts.lyrics:
            lyric_lines, windows = read_lyrics(opts.lyrics)
        elif opts.fetch_lyrics:
            fetched = fetch_lyrics(opts.artist, opts.title, len(mix) / SR, log)
            if fetched and fetched.get("synced") and opts.use_synced:
                entries = parse_lrc(fetched["synced"])
                lines, wins = lrc_to_lines(entries)
                if len(lines) >= 3:
                    lyric_lines, windows = lines, wins
                    log(f"  using time-synced lyrics ({len(lines)} timed lines)")
            if lyric_lines is None and fetched and fetched.get("plain"):
                lyric_lines = parse_lyrics(fetched["plain"])
            if lyric_lines is None and fetched and fetched.get("synced"):
                lyric_lines, windows = lrc_to_lines(parse_lrc(fetched["synced"]))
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
        gap_s = notes[0].t0
        quantize(notes, gap_s, bpm)
        if opts.golden:
            mark_golden(notes)

        name = re.sub(r'[<>:"/\\|?*]', "_", f"{opts.artist} - {opts.title}")
        out = os.path.join(opts.out_dir, name)
        os.makedirs(out, exist_ok=True)
        if opts.copy_audio:
            shutil.copyfile(opts.mp3, os.path.join(out, name + ".mp3"))
        txt = os.path.join(out, name + ".txt")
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
    with open(path, encoding="utf-8", errors="replace") as f:
        for ln in f.read().splitlines():
            if ln.startswith("#"):
                k, _, v = ln[1:].partition(":")
                hdr[k.strip().upper()] = v.strip()
            elif len(ln) > 2 and ln[0] in ":*FRG" and ln[1] == " ":
                p = ln.split(" ", 4)
                if len(p) >= 4:
                    notes.append((p[0], int(p[1]), int(p[2]), int(p[3]),
                                  p[4] if len(p) > 4 else ""))
            elif ln.startswith("-") and len(ln.split()) >= 2:
                breaks.append(int(ln.split()[1]))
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
        self.play_btn = ttk.Button(bar, text="Play  (Space)", command=self.toggle)
        self.play_btn.pack(side="left")
        ttk.Button(bar, text="|<", width=3, command=lambda: self.seek(0)).pack(side="left", padx=2)
        ttk.Button(bar, text="Zoom -", width=7, command=lambda: self.zoom(0.7)).pack(side="left")
        ttk.Button(bar, text="Zoom +", width=7, command=lambda: self.zoom(1.4)).pack(side="left")
        self.show_text = tk.BooleanVar(value=True)
        ttk.Checkbutton(bar, text="Syllables", variable=self.show_text,
                        command=self.redraw).pack(side="left", padx=8)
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
                self.playing = False
                self.play_btn.config(text="Play  (Space)")
        return self.base

    def toggle(self):
        if not self.pg:
            self.info_lbl.config(text=self.audio_msg)
            return
        m = self.pg.mixer.music
        if not self.started:
            m.play(start=self.base)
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
            self.pg.mixer.music.play(start=t)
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
    root.geometry("720x560")
    q = queue.Queue()
    v = {k: tk.StringVar() for k in ("mp3", "lyrics", "title", "artist", "out")}
    v["out"].set(os.path.join(os.path.expanduser("~"), "UltraStar Songs"))
    lang = tk.StringVar(value="en")
    model = tk.StringVar(value="small")
    demucs = tk.BooleanVar(value=True)
    golden = tk.BooleanVar(value=True)
    fetchv = tk.BooleanVar(value=True)
    extrasv = tk.BooleanVar(value=True)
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
        p = filedialog.askopenfilename(filetypes=[("Text", "*.txt")])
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
    ttk.Checkbutton(root, text="Isolate vocals (Demucs, better but slow)", variable=demucs).grid(row=9, column=1, sticky="w")
    ttk.Checkbutton(root, text="Mark golden notes", variable=golden).grid(row=10, column=1, sticky="w")
    ttk.Checkbutton(root, text="Look up lyrics online if none supplied (LRCLIB)",
                    variable=fetchv).grid(row=10, column=2, sticky="w")
    ttk.Checkbutton(root, text="Keep ad-libs missing from lyrics (nah nah, ooh...)",
                    variable=extrasv).grid(row=9, column=2, sticky="w")
    logbox = scrolledtext.ScrolledText(root, height=15)
    logbox.grid(row=12, column=0, columnspan=3, sticky="nsew", padx=6, pady=6)
    root.grid_rowconfigure(12, weight=1)
    root.grid_columnconfigure(1, weight=1)

    def log(msg):
        q.put(str(msg))

    def work(o):
        try:
            generate(o, log)
        except Exception as e:
            import traceback
            log("ERROR: " + str(e))
            log(traceback.format_exc())
        q.put("__done__")

    def start():
        if not v["mp3"].get():
            return
        btn.config(state="disabled")
        o = Options(mp3=v["mp3"].get(), out_dir=v["out"].get(), lyrics=v["lyrics"].get(),
                    title=v["title"].get(), artist=v["artist"].get(), language=lang.get(),
                    model=model.get(), use_demucs=demucs.get(), golden=golden.get(),
                    octave_shift=octv.get(), bpm=float(bpmv.get() or 0),
                    fetch_lyrics=fetchv.get(), include_extras=extrasv.get())
        threading.Thread(target=work, args=(o,), daemon=True).start()

    btn = ttk.Button(root, text="Generate", command=start)
    btn.grid(row=11, column=1, pady=6)

    def poll():
        try:
            while True:
                m = q.get_nowait()
                if m == "__done__":
                    btn.config(state="normal")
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
    ap.add_argument("mp3")
    ap.add_argument("--lyrics", default="")
    ap.add_argument("--out", default="songs")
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
    ap.add_argument("--octave", type=int, default=0)
    ap.add_argument("--bpm", type=float, default=0.0, help="UltraStar BPM; one beat = 15/BPM seconds")
    a = ap.parse_args()
    generate(Options(mp3=a.mp3, out_dir=a.out, lyrics=a.lyrics, title=a.title,
                     artist=a.artist, language=a.language, model=a.model,
                     use_demucs=not a.no_demucs, golden=not a.no_golden,
                     octave_shift=a.octave, bpm=a.bpm,
                     fetch_lyrics=not a.no_fetch_lyrics,
                     include_extras=not a.no_extras))


if __name__ == "__main__":
    main()
