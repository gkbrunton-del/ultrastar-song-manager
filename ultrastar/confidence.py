"""How far to trust a generated chart, before anyone sings it.

score() turns what the generator measured along the way into a 0-100
confidence: roughly the agreement with a hand-made chart to expect (score.py's
"agreement").  The weights come from a least-squares fit on the 100-song batch
evaluation of 2026-11-29 (C:\\dev\\ultrastar_eval_100, default settings):
leave-one-out it ranks songs with Spearman 0.42 against their real agreement,
and the quarter it scores lowest averaged 68 agreement against 78 for the rest.

    voiced   share of the chart's note time where pYIN heard a pitch    +60 x
    keyfit   share of the singing that sits in the detected key         +38 x
    lines    share of synced lyric lines whose start Whisper matched    +5 x
    outside  Whisper words outside their synced line (other edit?)      -14 x
    filler   share of notes added for wordless singing                  -3 x

Things the evaluation couldn't measure (every song there had Demucs and
lyrics) are plain penalties: no vocal isolation -20, no lyrics found -8, and
lyric words Whisper didn't hear (under half of them pinned to a heard word)
up to -15.  The reasons say what pulled a song down, worst first.

No heavy imports."""

HIGH, LOW = 80, 65          # >= HIGH: likely fine; < LOW: check it in the editor


def voiced_fraction(notes, times, voiced):
    """Share of the notes' time (Note.t0..t1, seconds) with a voiced pitch frame."""
    import numpy as np
    times, voiced = np.asarray(times), np.asarray(voiced, dtype=bool)
    tot = got = 0
    for n in notes:
        if getattr(n, "kind", ":") == "F":
            continue
        i0, i1 = np.searchsorted(times, [n.t0, n.t1])
        tot += i1 - i0
        got += int(voiced[i0:i1].sum())
    return got / tot if tot else 0.0


def level(score):
    if score is None:
        return ""
    return "high" if score >= HIGH else "medium" if score >= LOW else "low"


def score(voiced, keyfit, lines=None, outside=0.0, filler=0.0, isolated=True,
          lyrics=True, heard=None):
    """-> dict(score=int 0-100, level, reasons=[str], features={...}).
    voiced, keyfit, lines, outside, filler, heard are fractions 0-1; lines None
    when the lyrics weren't time-synced, heard None without lyrics."""
    ln = 0.8 if lines is None else min(max(lines, 0.0), 1.0)
    s = -9.2 + 60.0 * voiced + 38.2 * keyfit + 5.1 * ln - 13.6 * outside - 3.2 * filler
    reasons = []                         # (points lost, text)
    if voiced < 0.84:
        reasons.append(((0.87 - voiced) * 60, f"pitch heard on only {voiced:.0%} of the notes"))
    if keyfit < 0.78:
        reasons.append(((0.84 - keyfit) * 38, f"only {keyfit:.0%} of the singing fits one key"))
    if lines is not None and lines < 0.5:
        reasons.append(((0.7 - lines) * 5 + 1, f"Whisper matched only {lines:.0%} of the "
                                               "synced line starts"))
    if outside > 0.1:
        reasons.append((outside * 13.6 + 1, f"{outside:.0%} of the heard words fall outside "
                                            "their synced line (lyrics of another edit?)"))
    if filler > 0.1:
        reasons.append((filler * 3.2 + 1, f"{filler:.0%} of the notes fill wordless singing"))
    if not isolated:
        s -= 20
        reasons.append((20, "no vocal isolation (Demucs): instruments may be charted"))
    if not lyrics:
        s -= 8
        reasons.append((8, "no lyrics found: the words are only what Whisper heard"))
    elif heard is not None and heard < 0.5:
        lost = min(15.0, (0.5 - heard) * 30)
        s -= lost
        reasons.append((lost, f"Whisper heard only {heard:.0%} of the lyric words"))
    s = int(round(min(max(s, 0.0), 100.0)))
    return dict(score=s, level=level(s),
                reasons=[t for _, t in sorted(reasons, key=lambda r: -r[0])],
                features=dict(voiced=round(voiced, 3), keyfit=round(keyfit, 3),
                              lines=None if lines is None else round(lines, 3),
                              outside=round(outside, 3), filler=round(filler, 3),
                              isolated=isolated, lyrics=lyrics,
                              heard=None if heard is None else round(heard, 3)))


def describe(c):
    """'74 (medium): pitch heard on only 70% of the notes; ...'"""
    if not c:
        return ""
    txt = f"{c['score']} ({c['level']})"
    return txt + (": " + "; ".join(c["reasons"]) if c.get("reasons") else "")


def from_snapshot(meta):
    """The confidence dict stored in a song's .autogen.json, or None."""
    c = (meta or {}).get("info", {}).get("confidence")
    return c if isinstance(c, dict) and isinstance(c.get("score"), int) else None
