"""UltraStar .txt charts: line tidying, golden notes, writing and reading."""
import os
import re

import numpy as np

from .core import BEAT_NUM
from .fileio import decode_chart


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


def mark_freestyle(notes):
    """Only the official lyrics are scored: every ad-lib (a word Whisper heard
    that the lyrics don't have: "Ah yeah, this is Black Clef", "One time", a
    lone "yeah" inside a lyric line) becomes a freestyle note (F), shown and
    sung along but not scored, as people mark them by hand (Killing Me
    Softly, Go West).  Filler for wordless singing ("nah nah") is not an
    ad-lib.  -> number of ad-lib words marked."""
    k = 0
    for ln in group_lines(notes):
        ad = [n for n in ln if n.adlib]
        for n in ad:
            n.kind = "F"
        if ad:
            k += sum(1 for n in ad if n.text.startswith(" ") or n is ln[0]
                     or not ln[ln.index(n) - 1].adlib)
    return k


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


def find_chorus(lines, beat_s, min_s=8.0, max_s=60.0, max_lines=10):
    """The chorus: the block of consecutive lyric lines that comes back most
    often (and longest).  lines: [(text, start_beat, end_beat)] in order.
    -> (first line, line count, times it is sung) of its first occurrence,
    or None when no block of 2+ lines repeats."""
    texts = [re.sub(r"[^a-z0-9 ]", "", (t or "").lower()).split() for t, _, _ in lines]
    texts = [" ".join(t) for t in texts]
    n = len(lines)
    best = None
    for i in range(n):
        for k in range(2, max_lines + 1):
            if i + k > n:
                break
            block = texts[i:i + k]
            if not all(block):
                break
            dur = (lines[i + k - 1][2] - lines[i][1]) * beat_s
            if dur > max_s:
                break
            if dur < min_s:
                continue
            seen, j = 1, i + k
            while j + k <= n:
                if texts[j:j + k] == block:
                    seen += 1
                    j += k
                else:
                    j += 1
            if seen < 2:
                continue
            sc = (seen * min(dur, 20.0), seen, k, -i)
            if best is None or sc > best[0]:
                best = (sc, i, k, seen)
    return None if best is None else best[1:]


def preview_medley(lines, bpm, gap_ms):
    """#PREVIEWSTART (seconds) and #MEDLEYSTARTBEAT/#MEDLEYENDBEAT for a chart:
    the first chorus (find_chorus), else a preview from the first line a
    quarter into the song and no medley.  lines: [(text, start_beat, end_beat)].
    -> dict of header tags (values as text), {} for an empty chart."""
    if not lines:
        return {}
    beat_s = BEAT_NUM / bpm
    tags = {}
    ch = find_chorus(lines, beat_s)
    if ch:
        i, k, _seen = ch
        b0, b1 = lines[i][1], lines[i + k - 1][2]
        tags["MEDLEYSTARTBEAT"], tags["MEDLEYENDBEAT"] = str(b0), str(b1)
    else:
        end = lines[-1][2]
        b0 = next((b for _, b, _ in lines if b >= end / 4), lines[0][1])
    start = max(0.0, gap_ms / 1000.0 + b0 * beat_s - 0.5)    # a moment's lead-in
    tags["PREVIEWSTART"] = f"{start:.3f}"
    return tags


def note_lines(notes):
    """Pipeline notes (beats set) -> [(text, start_beat, end_beat)] per line."""
    return [("".join(n.text for n in ln if n.text.strip() not in ("~", "-")),
             ln[0].b0, ln[-1].b1) for ln in group_lines(notes)]


def assign_singers(notes, min_gap=5.0, min_share=0.2, min_split=0.6):
    """Duets: give each lyric line to singer 1 or 2 by its voice.  The lines'
    median pitches are split in two (the cut that explains most of their
    spread, Otsu); it only counts as two voices when the groups sit at least
    `min_gap` semitones apart, the smaller holds `min_share` of the lines and
    the cut explains `min_split` of the spread (a solo singer's low verse and
    high chorus overlap too much).  Singer 1 sings the first line.
    -> (lines of singer 1, lines of singer 2), or None (left solo)."""
    lines = group_lines(notes)
    meds = []
    for ln in lines:
        ps = sorted(n.pitch for n in ln if n.kind in ":*" and n.pitch is not None)
        meds.append(ps[len(ps) // 2] if ps else None)
    vals = sorted(m for m in meds if m is not None)
    if len(vals) < 6:
        return None
    mean = sum(vals) / len(vals)
    total = sum((v - mean) ** 2 for v in vals)
    if total <= 0:
        return None
    best = None
    for k in range(1, len(vals)):
        lo, hi = vals[:k], vals[k:]
        m1, m2 = sum(lo) / len(lo), sum(hi) / len(hi)
        between = len(lo) * (m1 - mean) ** 2 + len(hi) * (m2 - mean) ** 2
        if best is None or between > best[0]:
            best = (between, k, m1, m2)
    between, k, m1, m2 = best
    share = min(k, len(vals) - k) / len(vals)
    if m2 - m1 < min_gap or share < min_share or between / total < min_split:
        return None
    cut = (vals[k - 1] + vals[k]) / 2
    side = [None if m is None else (2 if m > cut else 1) for m in meds]
    # a line without pitches goes with the line before it
    for i, s in enumerate(side):
        if s is None:
            side[i] = side[i - 1] if i and side[i - 1] else next(
                (x for x in side[i:] if x), 1)
    if side[0] == 2:                       # singer 1 = whoever starts
        side = [3 - s for s in side]
    for ln, s in zip(lines, side):
        for n in ln:
            n.singer = s
    return side.count(1), side.count(2)


HEADER_ORDER = ("TITLE", "ARTIST", "LANGUAGE", "EDITION", "GENRE", "YEAR", "CREATOR",
                "MP3", "COVER", "BACKGROUND", "VIDEO", "VIDEOGAP", "START", "END",
                "PREVIEWSTART", "MEDLEYSTARTBEAT", "MEDLEYENDBEAT", "P1", "P2", "BPM", "GAP")


def write_txt(path, opts, notes, bpm, gap_ms, mp3_name, meta):
    hdr = {"TITLE": opts.title, "ARTIST": opts.artist,
           "LANGUAGE": meta.get("language", "English"),
           "GENRE": meta.get("genre"), "YEAR": meta.get("year"),
           "MP3": mp3_name, "BPM": f"{bpm:.2f}", "GAP": str(gap_ms)}
    for k, v in (meta.get("tags") or {}).items():   # carried-over / detected tags
        if v and not hdr.get(k.upper()):
            hdr[k.upper()] = v
    duet = any(getattr(n, "singer", 0) for n in notes)
    if duet:                                  # a duet has no medley in UltraStar
        hdr.pop("MEDLEYSTARTBEAT", None)
        hdr.pop("MEDLEYENDBEAT", None)
        hdr.setdefault("P1", meta.get("p1") or "Singer 1")
        hdr.setdefault("P2", meta.get("p2") or "Singer 2")
    else:
        hdr.pop("P1", None)
        hdr.pop("P2", None)
    lines = [f"#{k}:{hdr[k]}" for k in HEADER_ORDER if hdr.get(k)]
    for s in ((1, 2) if duet else (0,)):
        mine = [n for n in notes if getattr(n, "singer", 0) == s]
        if duet:
            lines.append(f"P{s}")
        for i, n in enumerate(mine):
            if i and n.line != mine[i - 1].line:
                prev = mine[i - 1]
                lines.append(f"- {(prev.b1 + n.b0) // 2}")
            lines.append(f"{n.kind} {n.b0} {n.b1 - n.b0} {n.pitch} {n.text}")
    lines.append("E")
    from .fileio import write_text           # in one step: never a cut-off chart
    write_text(path, "\n".join(lines) + "\n")


def read_header(path):
    """#TAG:value pairs of an UltraStar chart, or None if it isn't one."""
    hdr = {}
    try:
        with open(path, "rb") as f:
            raw = f.read(64 * 1024)
    except OSError:
        return None
    text = decode_chart(raw)[0]
    for ln in text.splitlines():
        if ln.startswith("#"):
            k, _, v = ln[1:].partition(":")
            hdr[k.strip().upper()] = v.strip()
        elif ln.strip():
            break
    return hdr if "BPM" in hdr and "TITLE" in hdr else None


def load_ultrastar(path):
    """Read an UltraStar .txt -> dict(notes, lines, mp3, title, end).
    Duets (P1/P2 sections): every note has "singer" 1 or 2, each singer's
    lines are cut separately and all lines come back in time order."""
    hdr, notes, breaks = {}, [], []
    singer = 0
    with open(path, "rb") as f:
        raw = f.read()
    text = decode_chart(raw)[0]          # older charts are often Windows-1252
    for ln in text.splitlines():
        if ln.startswith("#"):
            k, _, v = ln[1:].partition(":")
            hdr[k.strip().upper()] = v.strip()
        elif len(ln) > 2 and ln[0] in ":*FRG" and ln[1] == " ":
            p = ln.split(" ", 4)
            if len(p) >= 4:
                try:
                    notes.append((p[0], int(p[1]), int(p[2]), int(p[3]),
                                  p[4] if len(p) > 4 else "", singer))
                except ValueError:
                    pass
        elif ln.startswith("-") and len(ln.split()) >= 2:
            try:
                breaks.append((int(ln.split()[1]), singer))
            except ValueError:
                pass
        elif ln.strip() in ("P1", "P2", "P3"):
            singer = int(ln.strip()[1])
        elif ln.strip() == "E":
            break
    if not hdr.get("BPM"):
        raise ValueError(f"{os.path.basename(path)} has no #BPM line - not an UltraStar chart?")
    bpm = float(hdr["BPM"].replace(",", "."))
    gap = float(hdr.get("GAP", "0").replace(",", ".")) / 1000.0
    bl = BEAT_NUM / bpm
    from .fileio import lead_word_spaces           # "would", "~ ", "like" -> " like"
    for s in {n[5] for n in notes}:
        idx = [i for i, n in enumerate(notes) if n[5] == s]
        for i, t in zip(idx, lead_word_spaces([notes[i][4] for i in idx])):
            notes[i] = notes[i][:4] + (t, s)
    out = [dict(kind=k, start=gap + b * bl, end=gap + (b + l) * bl, pitch=p, text=t,
                singer=s) for k, b, l, p, t, s in notes]
    lines = []
    for s in sorted({n["singer"] for n in out}):
        cuts_s = [gap + b * bl for b, bs in breaks if bs == s]
        cur, ci = [], 0
        for n in out:
            if n["singer"] != s:
                continue
            while ci < len(cuts_s) and n["start"] >= cuts_s[ci] and cur:
                lines.append(cur)
                cur, ci = [], ci + 1
            cur.append(n)
        if cur:
            lines.append(cur)
    lines.sort(key=lambda l: l[0]["start"])
    out.sort(key=lambda n: n["start"])
    cuts = sorted(gap + b * bl for b, _ in breaks)
    line_info = [(l[0]["start"], l[-1]["end"],
                  "".join(n["text"] for n in l if n["text"].strip() != "~").strip())
                 for l in lines]
    mp3 = hdr.get("MP3") or hdr.get("AUDIO") or ""
    if mp3:
        mp3 = os.path.join(os.path.dirname(os.path.abspath(path)), mp3)
    return dict(notes=out, lines=line_info, cuts=cuts, mp3=mp3,
                end=max((n["end"] for n in out), default=0.0))
