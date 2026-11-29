"""Wordless singing: "nah nah nah", "ooh", humming.

Online lyrics leave these out and Whisper rarely writes them down, so whole
sung passages (e.g. the "nah nah" section of Champagne Supernova) went
missing.  This finds stretches where the isolated vocal is clearly singing
but no word was placed, and fills them with one filler syllable per sung
note: the vocable Whisper heard there ("ooh", "la", "yeah"...) if any,
otherwise the chosen filler word (default "nah").  Needs the Demucs vocal-activity mask; without vocal
isolation the guitar would be "sung" too, so nothing is filled.
"""
import re

import numpy as np

from .core import HOP_S, Word


def _runs(mask):
    """[(start_index, end_index)] of True runs."""
    if not len(mask):
        return []
    d = np.diff(np.concatenate([[0], mask.astype(np.int8), [0]]))
    return list(zip(np.flatnonzero(d == 1), np.flatnonzero(d == -1)))


MAX_ABOVE_LEAD = 7.0      # semitones: wordless passages pitched higher than the
                          # lead's median by more than this are backing/guitar
                          # (63% of filler notes were deleted by hand, nearly all
                          # of them an octave above the lead; feedback report)


def find_wordless_singing(words, voiced, act, midi=None, min_len=2.0, pad=0.4,
                          bridge=0.5, max_above=MAX_ABOVE_LEAD):
    """Sung stretches with no words: [(start_s, end_s)].

    A stretch counts when, after joining voiced bits less than `bridge`
    seconds apart, it holds at least `min_len` seconds of active singing that
    is at least `pad` seconds away from every placed word, lies within the
    lyrics (not in an instrumental intro/outro after the last line), and (if
    `midi` is given) its pitch is within an octave of the range the words were
    sung in (backing "nah"s are often an octave off the lead; pYIN also slips
    octaves, so only pitches far outside that are taken as instruments), and
    its median pitch is at most `max_above` semitones above the words' median:
    hand edits deleted nearly every passage pitched well above the lead."""
    if act is None:
        return []
    n = min(len(act), len(voiced))
    covered = np.zeros(n, dtype=bool)
    for w in words:
        covered[max(0, int((w.start - pad) / HOP_S)):max(0, int((w.end + pad) / HOP_S) + 1)] = True
    sing = act[:n] & voiced[:n] & ~covered
    if words:                      # only between the first and last lyric
        first = min(w.start for w in words)
        last = max(w.end for w in words)
        sing[:max(0, int(first / HOP_S))] = False
        sing[int((last + 1.0) / HOP_S):] = False
    # sung pitch range of the real words (to reject leaking instruments)
    lo = hi = None
    if midi is not None:
        wp = midi[:n][covered & voiced[:n] & ~np.isnan(midi[:n])]
        if len(wp) > 50:
            lo, hi = np.percentile(wp, 5) - 12, np.percentile(wp, 95) + 12
            if max_above is not None:
                hi = min(hi, np.median(wp) + max_above)
    gap = int(bridge / HOP_S)
    merged = []
    for a, b in _runs(sing):
        if merged and a - merged[-1][1] <= gap and not covered[merged[-1][1]:a].any():
            merged[-1][1] = b
        else:
            merged.append([a, b])
    out = []
    for a, b in merged:
        if sing[a:b].sum() * HOP_S < min_len:
            continue
        if lo is not None:
            seg = midi[a:b][sing[a:b]]
            seg = seg[~np.isnan(seg)]
            if not len(seg) or not (lo <= np.median(seg) <= hi):
                continue
        out.append((a * HOP_S, b * HOP_S))
    return out


VOCABLES = {"oh", "ooh", "oo", "ah", "aah", "na", "nah", "la", "da", "doo", "do",
            "dum", "yeah", "hey", "whoa", "woah", "woo", "mm", "mmm", "hmm",
            "hm", "ha", "ay", "eh", "uh", "sha", "ba", "bop", "shoo"}


def _vocable(token):
    """'Ooooh,' -> 'ooh'; None if the token isn't a vocable."""
    t = re.sub(r"[^a-z]", "", token.lower())
    t = re.sub(r"(.)\1{2,}", r"\1\1", t)          # "ooooh" -> "ooh"
    return t if t in VOCABLES else None


def _most(counts):
    return max(counts, key=counts.get) if counts else None


def heard_vocable(region, asr, default="nah"):
    """The 'ooh'/'la'/'yeah' Whisper heard most in this stretch, else `default`."""
    s, e = region
    counts = {}
    for w in asr or []:
        t = _vocable(w.text)
        if t and w.end > s and w.start < e:
            counts[t] = counts.get(t, 0) + 1
    return _most(counts) or default


def lyric_vocables(text):
    """Vocables written in the lyrics, e.g. a "Na na na na" line or "(ooh)".
    -> (counts over the whole song, [(lrc_seconds, vocable)] for timed lines)."""
    from .lyrics import parse_lrc
    counts, timed = {}, []
    timed_lines = parse_lrc(text or "")
    lines = [(t, b) for t, b in timed_lines] or [(None, ln) for ln in (text or "").splitlines()]
    for t, body in lines:
        voc = [v for v in (_vocable(x) for x in re.findall(r"[A-Za-z']+", body)) if v]
        for v in voc:
            counts[v] = counts.get(v, 0) + 1
        if voc and t is not None:
            timed.append((t, max(set(voc), key=voc.count)))
    return counts, timed


def choose_vocable(region, asr, second=None, lyrics=None, default="nah", near=20.0):
    """Pick the syllable for one wordless stretch, most reliable first:
    1. what Whisper hears when it listens to just this stretch without the
       lyrics (`second`: words from that pass) - it isn't steered away from
       "na na na" by the lyric prompt there;
    2. a vocable the main Whisper pass heard inside the stretch;
    3. a vocable line in the timed lyrics near this point in the song;
    4. the vocable the lyrics use most (e.g. a "(Na na na)" line elsewhere);
    5. the vocable Whisper heard most anywhere in the song;
    6. `default`.
    Returns (vocable, where it came from)."""
    v = heard_vocable(region, second, None) if second else None
    if v:
        return v, "heard"
    v = heard_vocable(region, asr, None)
    if v:
        return v, "heard"
    counts, timed = lyrics or ({}, [])
    s, e = region
    close = [x for t, x in timed if s - near <= t <= e + near]
    if close:
        return max(set(close), key=close.count), "lyrics"
    if counts:
        return _most(counts), "lyrics"
    song = {}
    for w in asr or []:
        t = _vocable(w.text)
        if t:
            song[t] = song.get(t, 0) + 1
    if song:
        return _most(song), "song"
    return default, "default"


def _dips(db, a, b, min_depth=4.0, min_space=0.6, win=0.3):
    """Frames in [a, b) where the level dips by `min_depth` dB below the
    loudest point on both sides (within `win` s): a new "nah" being sung
    without a breath in between."""
    w, sp = int(win / HOP_S), int(min_space / HOP_S)
    sm = np.convolve(db, np.ones(5) / 5, "same")
    out = []
    for i in range(a + sp, b - sp):
        if sm[i] != sm[max(a, i - w):min(b, i + w)].min():
            continue
        left, right = sm[max(a, i - w):i].max(), sm[i + 1:min(b, i + w + 1)].max()
        if min(left, right) - sm[i] >= min_depth and (not out or i - out[-1] >= sp):
            out.append(i)
    return out


def filler_words(regions, voiced, act, text="nah", line_gap=0.8, min_note=0.2,
                 split_gap=0.15, texts=None, rms=None):
    """One filler word per sung note in each region; a new line after pauses
    longer than `line_gap`.  `texts` optionally gives each region its own word
    (see heard_vocable).  Words are marked extra (not from the lyrics)."""
    words, line = [], 1_000_000.0
    n = min(len(act), len(voiced))
    sing = act[:n] & voiced[:n]
    for ri, (s, e) in enumerate(regions):
        text_r = texts[ri] if texts else text
        a, b = int(s / HOP_S), min(int(e / HOP_S), n)
        # tiny unvoiced breaks (< split_gap) don't separate notes
        notes = []
        for r0, r1 in _runs(sing[a:b]):
            if notes and (r0 - notes[-1][1]) * HOP_S < split_gap:
                notes[-1][1] = r1
            else:
                notes.append([r0, r1])
        if rms is not None:            # split long notes at level dips
            db = 20 * np.log10(np.asarray(rms[:n], dtype=float) + 1e-8)
            split = []
            for r0, r1 in notes:
                cuts = _dips(db, a + r0, a + r1) if (r1 - r0) * HOP_S > 0.8 else []
                edges = [r0] + [c - a for c in cuts] + [r1]
                split += [[x, y] for x, y in zip(edges, edges[1:])]
            notes = split
        prev_end = None
        first = True
        for r0, r1 in notes:
            t0, t1 = (a + r0) * HOP_S, (a + r1) * HOP_S
            if t1 - t0 < min_note:
                continue
            if prev_end is not None and t0 - prev_end > line_gap:
                line += 1
                first = True
            words.append(Word(text_r.capitalize() if first else text_r.lower(), t0, t1,
                              line=line, prob=0.0, extra=True, fill=True))
            first, prev_end = False, t1
        line += 1
    return words


def fold_filler_pitches(notes, regions, above=6, below=12):
    """Filler notes keep the pitch pYIN measured, which is often an octave
    above the lead (hand edits moved kept "nah"s down by 12).  Fold notes inside
    `regions` by octaves into [lead median - below, lead median + above], the
    lead median taken from the other notes.  -> number of notes moved."""
    def inside(nt):
        mid = (nt.t0 + nt.t1) / 2
        return any(a <= mid <= b for a, b in regions)
    lead = [nt.pitch for nt in notes if nt.pitch is not None and not inside(nt)]
    if not lead or not regions:
        return 0
    med = float(np.median(lead))
    moved = 0
    for nt in notes:
        if nt.pitch is None or not inside(nt):
            continue
        k = 0
        while nt.pitch + k > med + above:
            k -= 12
        while nt.pitch + k < med - below:
            k += 12
        if k:
            nt.pitch += k
            if nt.pf is not None:
                nt.pf += k
            moved += 1
    return moved
