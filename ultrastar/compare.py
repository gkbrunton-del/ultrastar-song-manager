#!/usr/bin/env python3
"""Compare a generated UltraStar .txt against a validated one.

    python compare_ultrastar.py "Good.txt" "Generated.txt"
    python -m ultrastar.compare "Good.txt" "Generated.txt"

Reports note counts, timing offset per word (seconds), pitch offset and accuracy.
UltraStar time rule used for both files:  seconds = GAP/1000 + beat * 15 / BPM
"""
import difflib
import re
import statistics as st
import sys


def parse(path):
    hdr, notes = {}, []
    new_line = False
    for ln in open(path, encoding="utf-8", errors="replace").read().splitlines():
        if ln.startswith("#"):
            k, _, v = ln[1:].partition(":")
            hdr[k.upper()] = v
        elif ln.startswith("-"):
            new_line = True
        elif ln[:1] in ":*FRG" and len(ln) > 2:
            p = ln.split(" ", 4)
            if len(p) >= 4:
                t = p[4] if len(p) > 4 else ""
                # the first word of a line has no leading space; without this
                # it was glued to the previous line's last word ("dayThat")
                if new_line and t and not t.startswith(" ") and t.strip() not in ("~", "-"):
                    t = " " + t
                new_line = False
                notes.append((p[0], int(p[1]), int(p[2]), int(p[3]), t))
    from .fileio import lead_word_spaces           # trailing-space charts read the same
    notes = [n[:4] + (t,) for n, t in zip(notes, lead_word_spaces([n[4] for n in notes]))]
    bpm = float(hdr["BPM"].replace(",", "."))
    gap = float(hdr.get("GAP", "0").replace(",", ".")) / 1000
    return notes, bpm, gap


def words(notes, bpm, gap):
    bl, out = 15.0 / bpm, []
    for kind, b, l, p, t in notes:
        s, e = gap + b * bl, gap + (b + l) * bl
        if t.strip() in ("~", "-") or (out and t and not t.startswith(" ")):
            if out:
                out[-1]["end"] = e
                out[-1]["p"].append(p)
                if t.strip() not in ("~", "-"):
                    out[-1]["txt"] += t
            continue
        out.append(dict(txt=t.strip(), start=s, end=e, p=[p]))
    return out


def norm(w):
    return re.sub(r"[^a-z0-9]", "", w.lower())


def metrics(good_path, gen_path):
    """Generated vs validated chart as numbers (used by main and the accuracy
    regression test).  Percentages are 0-100; None when no word matches.
      matched, good_words, gen_words, word_recall (% of good words matched),
      start_median (s, gen - good), within_015 / within_03 (% of matched words),
      pitch_offset (semitones, good - gen), pitch_exact / pitch_within1 (% after
      removing pitch_offset), rows [(good start, offset, pitch diff, text)]"""
    gn, gb, gg = parse(good_path)
    xn, xb, xg = parse(gen_path)
    gw, xw = words(gn, gb, gg), words(xn, xb, xg)
    sm = difflib.SequenceMatcher(None, [norm(w["txt"]) for w in gw],
                                 [norm(w["txt"]) for w in xw], autojunk=False)
    rows = []
    for i, j, n in sm.get_matching_blocks():
        for k in range(n):
            G, X = gw[i + k], xw[j + k]
            rows.append((G["start"], X["start"] - G["start"],
                         st.median(G["p"]) - st.median(X["p"]), G["txt"]))
    m = dict(matched=len(rows), good_words=len(gw), gen_words=len(xw), rows=rows,
             word_recall=100.0 * len(rows) / len(gw) if gw else 0.0,
             start_median=None, within_015=None, within_03=None,
             pitch_offset=None, pitch_exact=None, pitch_within1=None)
    if rows:
        d = [r[1] for r in rows]
        pd = [r[2] for r in rows]
        med = st.median(pd)
        m.update(start_median=st.median(d),
                 within_015=100.0 * sum(abs(x) < .15 for x in d) / len(d),
                 within_03=100.0 * sum(abs(x) < .3 for x in d) / len(d),
                 pitch_offset=med,
                 pitch_exact=100.0 * sum(abs(x - med) < .5 for x in pd) / len(pd),
                 pitch_within1=100.0 * sum(abs(x - med) <= 1.5 for x in pd) / len(pd))
    return m


def main(good_path, gen_path):
    gn, gb, gg = parse(good_path)
    xn, xb, xg = parse(gen_path)
    for name, n, b, g in (("good", gn, gb, gg), ("generated", xn, xb, xg)):
        tl = sum(1 for x in n if x[4].strip() in ("~", "-"))
        end = g + (n[-1][1] + n[-1][2]) * 15 / b
        print(f"{name:10s} BPM {b:g}  GAP {g:.2f}s  notes {len(n)}  continuation {tl}  "
              f"golden {sum(1 for x in n if x[0] == '*')}  ends {end:.1f}s  "
              f"median note {st.median(x[2] for x in n) * 15 / b * 1000:.0f} ms")
    m = metrics(good_path, gen_path)
    rows = m["rows"]
    if not rows:
        print("no matching words")
        return
    print(f"\nmatched words: {len(rows)} (good {m['good_words']}, generated {m['gen_words']})")
    print(f"start offset gen-good: median {m['start_median']:+.2f}s;  within 0.15s: "
          f"{int(m['within_015'])}%  within 0.3s: {int(m['within_03'])}%")
    print(f"pitch offset good-gen: median {m['pitch_offset']:+.1f} semitones;  exact after "
          f"removing it: {int(m['pitch_exact'])}%  within +-1: {int(m['pitch_within1'])}%")
    print("worst timing offsets:")
    for r in sorted(rows, key=lambda r: -abs(r[1]))[:8]:
        print(f"   {r[0]:7.1f}s  {r[1]:+7.2f}s  '{r[3]}'")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    main(sys.argv[1], sys.argv[2])
