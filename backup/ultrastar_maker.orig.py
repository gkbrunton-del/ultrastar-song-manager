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


def read_lyrics(path):
    with open(path, encoding="utf-8", errors="replace") as f:
        return parse_lyrics(f.read())


def fetch_lyrics(artist, title, duration, log):
    """Look up plain lyrics on LRCLIB (https://lrclib.net), a free open API."""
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
        hit = None
        try:
            hit = get(base + "get?" + urllib.parse.urlencode({
                "artist_name": artist, "track_name": title,
                "duration": int(round(duration))}))
        except urllib.error.HTTPError:
            pass
        if not hit or not hit.get("plainLyrics"):
            res = get(base + "search?" + urllib.parse.urlencode(
                {"track_name": title, "artist_name": artist}))
            res = [r for r in res if r.get("plainLyrics")]
            hit = min(res, key=lambda r: abs((r.get("duration") or 0) - duration)) if res else None
        if not hit:
            log("  No lyrics found online.")
            return None
        log(f"  Found: {hit.get('artistName')} - {hit.get('trackName')}")
        return hit["plainLyrics"]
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


def align_lyrics(lyric_lines, asr, act, audio_end, include_extras=True):
    """Give every lyric word a time.  Words Whisper heard are anchors; the rest
    are spread over the *singing* between anchors.  Words Whisper placed in
    silence (hallucinations in intros) are discarded as anchors."""
    toks = [(li, t) for li, ln in enumerate(lyric_lines) for t in ln]
    n = len(toks)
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
    prev_end, k = 0.0, 0
    while k < n:
        if times[k] is not None:
            prev_end = times[k][1]
            k += 1
            continue
        h, j = hint[k], k
        while j < n and times[j] is None and hint[j] == h:
            j += 1
        nxt = next((firm[m][0] for m in range(j, n) if firm[m] is not None), audio_end)
        left, right = prev_end, nxt
        if h:
            left, right = max(left, h[0]), min(right, h[1])
            if right <= left + 0.05 * (j - k):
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
                p = int(round(seg_pitch(seg))) - PITCH_BASE + 12 * octave_shift
                notes.append(Note(bounds[k], bounds[k + 1], p,
                                  (lead + syl) if k == 0 else "~", w.line))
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
        if opts.use_demucs:
            vp = separate_vocals(opts.mp3, tmp, log)
            if vp:
                vocals, _ = librosa.load(vp, sr=SR, mono=True)
        bpm = opts.bpm or estimate_bpm(mix, SR, log)
        times, midi, voiced = track_pitch(vocals, log)
        act = activity_mask(vocals, voiced, log)
        audio_end = len(vocals) / SR

        lyric_lines = read_lyrics(opts.lyrics) if opts.lyrics else None
        fetched_text = None
        if not lyric_lines and opts.fetch_lyrics:
            fetched_text = fetch_lyrics(opts.artist, opts.title, len(mix) / SR, log)
            lyric_lines = parse_lyrics(fetched_text) if fetched_text else None
        prompt = " ".join(" ".join(l) for l in lyric_lines)[:400] if lyric_lines else None
        asr = transcribe(vocals, opts, log, prompt)
        if not asr:
            raise RuntimeError("No speech/singing detected by Whisper.")
        if lyric_lines:
            log("Aligning supplied lyrics to transcription...")
            words = align_lyrics(lyric_lines, asr, act, audio_end, opts.include_extras)
            log(f"  {sum(1 for w in words if w.extra)} extra sung words kept (not in lyrics)")
        else:
            words = [w for w in asr if active_frac(act, w.start, w.end) >= 0.25]
            log(f"  dropped {len(asr) - len(words)} words heard where nobody is singing")
            assign_lines(words)
        notes = build_notes(words, times, midi, voiced,
                            opts.language, opts.octave_shift)
        gap_s = notes[0].t0
        quantize(notes, gap_s, bpm)
        if opts.golden:
            mark_golden(notes)

        name = re.sub(r'[<>:"/\\|?*]', "_", f"{opts.artist} - {opts.title}")
        out = os.path.join(opts.out_dir, name)
        os.makedirs(out, exist_ok=True)
        shutil.copyfile(opts.mp3, os.path.join(out, name + ".mp3"))
        txt = os.path.join(out, name + ".txt")
        if fetched_text:
            with open(os.path.join(out, "fetched_lyrics.txt"), "w", encoding="utf-8") as f:
                f.write(fetched_text)
        write_txt(txt, opts, notes, bpm, int(round(gap_s * 1000)), name + ".mp3", meta)
        log(f"Done: {len(notes)} notes -> {txt}")
        return txt
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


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
