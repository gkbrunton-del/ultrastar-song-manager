"""Score a generated UltraStar chart against a curated one (used by
batch_evaluate.py).  Files are only ever opened for reading.

Metrics (seconds / semitones, so charts with different BPM and GAP compare fine):
  words_found      % of curated words that also appear in the generated chart
  start_within_03  % of matched words whose start is within 0.3 s
  coverage         % of curated sung time that the generated chart also sings
  precision        % of generated sung time where the curated chart sings
  pitch_exact / pitch_within1 / pitch_within2
                   % of overlapping time with the same pitch class, within 1 and
                   within 2 semitones (octave ignored, like the game)
  agreement        % of curated pitched time where the generated chart sings a
                   pitch within 1 semitone - the single headline number

Words are paired by a time-aware global alignment (`match_words`): equal words
in order, and among equally long pairings the one with the smallest time
differences.  difflib's greedy longest-block matching paired lines with the
wrong repeat of a chorus, which made good timing look tens of seconds off.

`compare.py` is the older, smaller report used by the accuracy tests.
"""
import re
import statistics as st

import numpy as np

FRAME = 0.01
TIME_PENALTY = 0.01     # per second of start difference, for one matched word ...
TIME_PENALTY_MAX = 0.9  # ... capped, so any match still beats no match


def read_text(path):
    raw = open(path, "rb").read()
    for enc in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            pass
    return raw.decode("utf-8", errors="replace")


def parse(path):
    """-> dict(header, notes=[dict(kind, start, end, pitch, text, line)], duet, relative)"""
    hdr, raw_notes, breaks, duet = {}, [], 0, False
    for ln in read_text(path).splitlines():
        ln = ln.rstrip("\r\n")
        if not ln:
            continue
        if ln.startswith("#"):
            k, _, v = ln[1:].partition(":")
            hdr[k.strip().upper()] = v.strip()
        elif ln[0] in ":*FRG" and len(ln) > 2 and ln[1] == " ":
            p = ln.split(" ", 4)
            try:
                raw_notes.append((p[0], int(p[1]), int(p[2]), int(p[3]),
                                  p[4] if len(p) > 4 else "", breaks))
            except (ValueError, IndexError):
                continue
        elif ln[0] == "-":
            breaks += 1
        elif ln[0] == "P" and ln[1:].strip()[:1].isdigit():
            duet = True
        elif ln[0] == "E":
            break
    if "DUETSINGERP1" in hdr or "P1" in hdr:
        duet = True
    from .fileio import lead_word_spaces           # trailing-space charts read the same
    raw_notes = [n[:4] + (t,) + n[5:] for n, t in
                 zip(raw_notes, lead_word_spaces([n[4] for n in raw_notes]))]
    bpm = float(hdr.get("BPM", "0").replace(",", ".") or 0)
    if bpm <= 0:
        raise ValueError(f"no #BPM in {path}")
    gap = float(hdr.get("GAP", "0").replace(",", ".") or 0) / 1000.0
    bl = 15.0 / bpm
    notes = [dict(kind=k, start=gap + b * bl, end=gap + (b + l) * bl, pitch=p, text=t, line=li)
             for k, b, l, p, t, li in raw_notes]
    return dict(header=hdr, notes=notes, duet=duet,
                relative=hdr.get("RELATIVE", "").lower() in ("yes", "true", "1"))


def is_continuation(text):
    return text.strip() in ("~", "-", "")


def words(notes):
    """Group syllables into words: a new word starts after a line break, after a
    syllable ending in a space, or at a syllable starting with a space."""
    out, prev = [], None
    for n in notes:
        t = n["text"]
        cont = is_continuation(t)
        new = prev is None or (not cont and (n["line"] != prev["line"] or t.startswith(" ")
                                             or prev["text"].endswith(" ")))
        if new:
            out.append(dict(txt="" if cont else t.strip(), start=n["start"], end=n["end"],
                            pitches=[n["pitch"]], line=n["line"]))
        else:
            out[-1]["end"] = n["end"]
            out[-1]["pitches"].append(n["pitch"])
            if not cont:
                out[-1]["txt"] += t.strip()
        prev = n
    return out


def lyric_lines(notes):
    """Curated chart -> list of sung lines (for using its lyrics as input)."""
    lines = {}
    for w in words(notes):
        if w["txt"]:
            lines.setdefault(w["line"], []).append(w["txt"].strip("-"))
    return [" ".join(v) for _, v in sorted(lines.items())]


def norm(w):
    return re.sub(r"[\W_]", "", w.lower())


def match_words(rw, gw):
    """Pair curated words rw with generated words gw (both in time order) ->
    [(r, g)].  Global alignment: each pair is the same word, pairs keep their
    order, as many pairs as possible, and of those the pairing with the
    smallest start differences (so a line pairs with the nearby repeat of a
    chorus, not one a minute away)."""
    R = [norm(w["txt"]) for w in rw]
    G = [norm(w["txt"]) for w in gw]
    gs = [w["start"] for w in gw]
    n, m = len(rw), len(gw)
    S = [[0.0] * (m + 1) for _ in range(n + 1)]

    def gain(i, j):
        return 1.0 - min(TIME_PENALTY_MAX, TIME_PENALTY * abs(gs[j] - rw[i]["start"]))

    for i in range(1, n + 1):
        row, up, ri = S[i], S[i - 1], R[i - 1]
        for j in range(1, m + 1):
            best = up[j] if up[j] > row[j - 1] else row[j - 1]
            if ri and ri == G[j - 1]:
                v = up[j - 1] + gain(i - 1, j - 1)
                if v > best:
                    best = v
            row[j] = best
    out, i, j = [], n, m
    while i and j:
        if R[i - 1] and R[i - 1] == G[j - 1] and \
                abs(S[i][j] - (S[i - 1][j - 1] + gain(i - 1, j - 1))) < 1e-9:
            out.append((rw[i - 1], gw[j - 1]))
            i, j = i - 1, j - 1
        elif S[i][j] == S[i - 1][j]:
            i -= 1
        else:
            j -= 1
    return out[::-1]


def _grid(notes, n):
    sung = np.zeros(n, bool)
    pitch = np.full(n, np.nan)
    for x in notes:
        i0 = max(int(round(x["start"] / FRAME)), 0)
        i1 = min(max(int(round(x["end"] / FRAME)), i0 + 1), n)
        sung[i0:i1] = True
        if x["kind"] in ":*":
            pitch[i0:i1] = x["pitch"]
    return sung, pitch


def pct(a, b):
    return round(100.0 * float(a) / float(b), 1) if b else None


def compare(ref, gen):
    """ref, gen: results of parse().  -> flat dict of metrics."""
    rn, gn = ref["notes"], gen["notes"]
    m = dict(ref_notes=len(rn), gen_notes=len(gn),
             ref_cont=sum(is_continuation(x["text"]) for x in rn),
             gen_cont=sum(is_continuation(x["text"]) for x in gn))
    if not rn or not gn:
        return m
    rw, gw = words(rn), words(gn)
    offs = [g["start"] - r["start"] for r, g in match_words(rw, gw)]
    a = sorted(abs(o) for o in offs)
    m.update(ref_words=len(rw), gen_words=len(gw), words_found=pct(len(offs), len(rw)))
    if offs:
        m.update(start_median_s=round(st.median(offs), 3),
                 start_abs_median_s=round(st.median(a), 3),
                 start_abs_p90_s=round(a[int(0.9 * (len(a) - 1))], 3),
                 start_within_015=pct(sum(x < 0.15 for x in a), len(a)),
                 start_within_03=pct(sum(x < 0.3 for x in a), len(a)),
                 start_within_1=pct(sum(x < 1.0 for x in a), len(a)))
    n = int(max(rn[-1]["end"], gn[-1]["end"]) / FRAME) + 2
    rs, rp = _grid(rn, n)
    gs, gp = _grid(gn, n)
    both = rs & gs
    m.update(coverage=pct(both.sum(), rs.sum()), precision=pct(both.sum(), gs.sum()))
    pitched = both & ~np.isnan(rp) & ~np.isnan(gp)
    if pitched.any():
        d = (gp[pitched] - rp[pitched] + 6) % 12 - 6        # octave-insensitive
        ad = np.abs(d)
        m.update(pitch_exact=pct((ad < 0.5).sum(), len(ad)),
                 pitch_within1=pct((ad < 1.5).sum(), len(ad)),
                 pitch_within2=pct((ad < 2.5).sum(), len(ad)),
                 pitch_offset_median=float(np.median(d)),
                 agreement=pct((ad < 1.5).sum(), (rs & ~np.isnan(rp)).sum()))
    m["first_note_offset_s"] = round(gn[0]["start"] - rn[0]["start"], 2)
    m["last_note_offset_s"] = round(gn[-1]["end"] - rn[-1]["end"], 2)
    return m


def worst_words(ref, gen, k=8):
    """-> [(curated start s, generated - curated s, word)], largest offsets first."""
    rows = [(r["start"], g["start"] - r["start"], r["txt"])
            for r, g in match_words(words(ref["notes"]), words(gen["notes"]))]
    return sorted(rows, key=lambda r: -abs(r[1]))[:k]
