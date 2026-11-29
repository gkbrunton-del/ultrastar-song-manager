#!/usr/bin/env python3
"""Compare a generated UltraStar .txt against a curated (validated) one.

    python compare_ultrastar.py "Curated.txt" "Generated.txt"

Files are only ever opened for reading.

Metrics (all in seconds / semitones, so different BPM and GAP values compare fine):
  words found      % of curated words that also appear in the generated chart
  start <0.3s      % of matched words whose start is within 0.3 s
  coverage         % of curated sung time that the generated chart also sings
  precision        % of generated sung time where the curated chart sings
  pitch 0/1/2      % of overlapping time with the same pitch class, within 1 and
                   within 2 semitones (octave ignored, like the game; roughly the
                   Hard / Medium / Easy tolerances)
  agreement        % of curated pitched time where the generated chart sings a
                   pitch within 1 semitone - the single headline number
"""
import difflib
import re
import statistics as st
import sys

import numpy as np

FRAME = 0.01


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


def _match(rw, gw):
    sm = difflib.SequenceMatcher(None, [norm(w["txt"]) or "\0" for w in rw],
                                 [norm(w["txt"]) or "\1" for w in gw], autojunk=False)
    for i, j, k in sm.get_matching_blocks():
        for q in range(k):
            yield rw[i + q], gw[j + q]


def compare(ref, gen):
    """ref, gen: results of parse().  -> flat dict of metrics."""
    rn, gn = ref["notes"], gen["notes"]
    m = dict(ref_notes=len(rn), gen_notes=len(gn),
             ref_cont=sum(is_continuation(x["text"]) for x in rn),
             gen_cont=sum(is_continuation(x["text"]) for x in gn))
    if not rn or not gn:
        return m
    rw, gw = words(rn), words(gn)
    offs = [g["start"] - r["start"] for r, g in _match(rw, gw)]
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
    rows = [(r["start"], g["start"] - r["start"], r["txt"])
            for r, g in _match(words(ref["notes"]), words(gen["notes"]))]
    return sorted(rows, key=lambda r: -abs(r[1]))[:k]


LABELS = [("words_found", "words found %"), ("start_within_03", "start <0.3s %"),
          ("start_abs_median_s", "median |start| s"), ("coverage", "coverage %"),
          ("precision", "precision %"), ("pitch_exact", "pitch exact %"),
          ("pitch_within1", "pitch +-1 %"), ("pitch_within2", "pitch +-2 %"),
          ("agreement", "AGREEMENT %")]


def main(ref_path, gen_path):
    ref, gen = parse(ref_path), parse(gen_path)
    m = compare(ref, gen)
    print(f"notes: curated {m['ref_notes']} ({m['ref_cont']} '~'), "
          f"generated {m['gen_notes']} ({m['gen_cont']} '~')")
    for key, label in LABELS:
        if key in m:
            print(f"  {label:18s} {m[key]}")
    print("worst timing offsets (curated time, generated - curated, word):")
    for t, d, w in worst_words(ref, gen):
        print(f"   {t:7.1f}s  {d:+7.2f}s  {w}")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    main(sys.argv[1], sys.argv[2])
