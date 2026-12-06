"""Words -> syllables -> pitched notes; quantizing to UltraStar beats."""
import re

import numpy as np

from .align import fix_overlaps
from .core import BEAT_NUM, HOP_S, PITCH_BASE, Note
from .pitch import fold_octaves, seg_pitch, split_pitch_segments


_pyphen_cache = {}
_DIGRAPHS = {"ch", "sh", "th", "ph", "wh", "ck", "gh", "qu"}


def split_vowel_groups(word):
    """English fallback for words pyphen leaves whole ("lasagna", "very",
    "city", "body"): one syllable per vowel group (y after a consonant is a
    vowel; a final silent "e"/"es"/"ed" and "-gue"/"-que" are not, but
    consonant + "le" is: "a-ble"; "'s", "'ll"... stay on the last syllable).
    A single consonant between groups starts the next syllable, a cluster is
    split after its first letter (digraphs kept whole): la-sag-na, ve-ry.
    One vowel group -> the word unchanged."""
    m = re.match(r"^(.*?)(['’](?:s|ll|d|re|ve|m|t))?$", word, re.I)
    stem, suffix = m.group(1), m.group(2) or ""
    low = stem.lower()
    n = len(low)

    def vowel(i):
        c = low[i]
        if c in "aeiou":
            return True
        return c == "y" and i > 0 and low[i - 1].isalpha() and low[i - 1] not in "aeiouy"

    isv = [vowel(i) for i in range(n)]
    groups, i = [], 0
    while i < n:
        if isv[i]:
            j = i
            while j < n and isv[j]:
                j += 1
            groups.append([i, j])
            i = j
        else:
            i += 1
    if len(groups) >= 2:
        s, e = groups[-1]
        tail = low[s:]
        if (tail in ("e", "es", "ed") and s >= 2 and not isv[s - 1]
                and not (tail == "e" and low[s - 1] == "l" and not isv[s - 2])):
            groups.pop()                  # silent e: "lasagne" -> la-sagne
        elif tail in ("ue", "ues") and low[s - 1] in "gq":
            groups.pop()                  # "tongue", "unique"
    if len(groups) < 2:
        return [word]
    cuts = []
    for (_, e1), (s2, _) in zip(groups, groups[1:]):
        cl = low[e1:s2]
        if s2 == n - 1 and low[s2] == "e" and cl.endswith("l") and len(cl) >= 2:
            cuts.append(s2 - 2)           # consonant + "le": a-ble
        elif len(cl) <= 1 or cl in _DIGRAPHS:
            cuts.append(e1)
        elif cl[:2] in _DIGRAPHS:
            cuts.append(e1 + 2)
        else:
            cuts.append(e1 + 1)
    bounds = [0] + cuts + [n]
    parts = [stem[a:b] for a, b in zip(bounds, bounds[1:]) if a < b]
    parts[-1] += suffix
    return parts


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
    if len(parts) == 1 and core and lang == "en":
        parts = split_vowel_groups(core)
    parts[0] = pre + parts[0]
    parts[-1] = parts[-1] + post
    return parts


def trim_to_voiced(w, times, voiced):
    i0, i1 = np.searchsorted(times, w.start), np.searchsorted(times, w.end)
    idx = np.where(voiced[i0:i1])[0]
    if len(idx) >= 3:
        ns, ne = times[i0 + idx[0]], times[i0 + idx[-1]] + HOP_S
        if ne - ns >= 0.08:
            w.start, w.end = ns, ne


def refine_line_onsets(words, times, midi, voiced, min_gap=0.08, min_jump=1.5,
                       min_run=0.08, max_shift=2.0, rms=None):
    """Move the first word of each line to where it is really sung.

    Whisper often starts a line's first word right where the previous word
    ended, so it swallows the end of the previous held note (and its reverb)
    and comes in 0.4-1.2 s early.  The real onset is the first place, inside
    the word, where the pitch leaves the held note (by `min_jump` semitones
    for `min_run` s) - or, if the pitch doesn't change, the end of the last
    breath (an unvoiced gap of `min_gap` s) before that, looking at most
    `max_shift` s into the word (2.0: replaying the hand-edited charts, 1.5 s
    missed held notes that ran on longer; 2-4 s scored the same).  Returns how
    many words moved."""
    moved = 0
    words = sorted(words, key=lambda w: w.start)
    for p, w in zip(words, words[1:]):
        if w.line == p.line:
            continue
        if w.start - p.end > 0.25:
            _extend_hold(p, w, times, midi, voiced, min_gap, rms)
        if w.start - p.end > 1.5:      # too far for the held note to leak into w
            continue
        lo = int(np.searchsorted(times, p.start))
        hi = int(np.searchsorted(times, p.end))
        tail = [midi[i] for i in range(lo, min(hi, len(times))) if voiced[i]
                and not np.isnan(midi[i])][-int(0.3 / HOP_S):]   # last 0.3 s sung
        i0 = int(np.searchsorted(times, w.start))
        i1 = int(np.searchsorted(times, min(w.end - 0.1, w.start + max_shift)))
        if i1 - i0 < 3:
            continue
        p0 = float(np.median(tail)) if len(tail) >= 3 else None
        need = max(1, int(round(min_run / HOP_S)))
        t_jump, run = None, 0
        for i in range(i0, min(i1, len(times))):
            far = (voiced[i] and p0 is not None and not np.isnan(midi[i])
                   and abs(midi[i] - p0) >= min_jump)
            run = run + 1 if far else 0
            if run >= need:
                t_jump = i - need + 1
                break
        end = t_jump if t_jump is not None else min(i1, len(times))
        # last breath before the new pitch (or anywhere in the window)
        onset, gap = None, 0
        for i in range(i0, end):
            if not voiced[i]:
                gap += 1
            else:
                if gap * HOP_S >= min_gap:
                    onset = i
                gap = 0
        if onset is None:
            onset = t_jump
        if onset is None or onset <= i0 + 1:
            continue
        w.start = float(times[onset])
        moved += 1
    return moved


def move_unheard_line_starts(words, times, voiced, min_rest=0.25, min_room=0.08,
                             max_move=4.0):
    """A line's first word that Whisper didn't hear (`Word.guessed`) was
    placed by align_lyrics from letter counts or a misheard Whisper stretch,
    often straight after the previous line, inside its held last note
    (Valerie: "busy? 'Cause" and "water. And", each 3 s early; the Chart
    Editor edit moved them after the rest).  When the singer rests (unvoiced
    for `min_rest` s) between it and the next word of its line, it is sung
    after that rest: it starts at the last such rest's end, at most
    `max_move` s later (without that cap a White Wedding word went 68 s).
    Returns how many words moved."""
    words = sorted(words, key=lambda w: w.start)
    need = max(1, int(round(min_rest / HOP_S)))
    moved = 0
    for i, w in enumerate(words):
        if not w.guessed or w.extra or (i and words[i - 1].line == w.line):
            continue
        nxt = next((x for x in words[i + 1:] if x.line == w.line), None)
        if nxt is None:
            continue
        a = int(np.searchsorted(times, w.start))
        b = min(int(np.searchsorted(times, nxt.start)), len(times))
        run, onset = 0, None
        for k in range(a, b):
            if voiced[k]:
                if run >= need:
                    onset = k
                run = 0
            else:
                run += 1
        if (onset is None or nxt.start - times[onset] < min_room
                or times[onset] - w.start > max_move):
            continue
        dur = w.end - w.start
        w.start = float(times[onset])
        w.end = min(nxt.start, w.start + max(dur, 0.1))
        moved += 1
    return moved


def _extend_hold(p, w, times, midi, voiced, min_gap, rms=None, max_hold=1.5,
                 max_step=2.5, drop_db=12.0):
    """A line's last word whose sung note carries on past Whisper's word end
    (a held "slide-e-e"): extend it until the singer breathes.  Stops at a
    breath, at a pitch jump (another voice coming in), or - with `rms` - where
    the level falls `drop_db` below the word's own level (just reverb left)."""
    i = int(np.searchsorted(times, p.end))
    stop = int(np.searchsorted(times, min(w.start - 0.05, p.end + max_hold)))
    floor = None
    if rms is not None:
        a, b = int(np.searchsorted(times, p.start)), min(i, len(rms))
        if b > a:
            floor = float(np.median(rms[a:b])) * 10 ** (-drop_db / 20)
    prev = next((midi[k] for k in range(i - 1, max(i - 20, -1), -1)
                 if voiced[k] and not np.isnan(midi[k])), None)
    gap, last = 0, None
    for k in range(i, min(stop, len(times))):
        if voiced[k] and not np.isnan(midi[k]):
            if prev is not None and abs(midi[k] - prev) > max_step:
                break
            if floor is not None and k < len(rms) and rms[k] < floor:
                break
            gap, last, prev = 0, k, midi[k]
        else:
            gap += 1
            if gap * HOP_S >= min_gap:
                break
    if last is not None and times[last] + HOP_S - p.end >= 0.1:
        p.end = float(times[last] + HOP_S)


# Hand-made charts follow the melody inside a held syllable ("so-o-ong") and
# start a note at its consonant.  These settings matched the 60 charts of the
# batch evaluation best (agreement 67.9 -> 74.9 together with shape_timing).
# `tail`: a last pitch step of at most this many seconds that already has the
# next syllable's pitch (same word) goes to that syllable (hand_over_tails);
# None = off.
MELISMA = dict(min_s=0.25, frames=10, tol=1.5, min_run=8, tail=0.25)
MELISMA_OLD = dict(min_s=0.9, frames=24, tol=1.8, min_run=12, tail=None)


def build_notes(words, times, midi, voiced, lang, octave_shift, melisma=None,
                rms=None):
    """`melisma`: when a syllable is split into pitch steps (MELISMA keys;
    None = MELISMA): at least `min_s` long with more than `frames` voiced
    frames, split into runs of `min_run` frames within `tol` semitones; a
    short last step at the next syllable's pitch is handed to it (`tail`)."""
    mel = {**MELISMA, **(melisma or {})}
    notes = []
    words = sorted(words, key=lambda w: w.start)
    first_in_line = {}
    for w in words:
        first_in_line.setdefault(w.line, w)
    for w in words:
        trim_to_voiced(w, times, voiced)
    move_unheard_line_starts(words, times, voiced)
    refine_line_onsets(words, times, midi, voiced, rms=rms)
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
            if t1 - t0 >= mel["min_s"] and len(frames) > mel["frames"]:
                segs = split_pitch_segments(frames, tol=mel["tol"],
                                            min_run=mel["min_run"])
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
                notes.append(Note(t0, t1, None, lead + syl, w.line,
                                  adlib=w.extra and not w.fill))
                continue
            bounds = [t0]
            for a, b in zip(segs, segs[1:]):
                bounds.append((a[-1][0] + b[0][0]) / 2)
            bounds.append(t1)
            for k, seg in enumerate(segs):
                pf = seg_pitch(seg) - PITCH_BASE + 12 * octave_shift
                notes.append(Note(bounds[k], bounds[k + 1], int(round(pf)),
                                  (lead + syl) if k == 0 else "~", w.line, pf=pf,
                                  adlib=w.extra and not w.fill))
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
    if mel.get("tail"):
        hand_over_tails(notes, mel["tail"])
    return notes


def hand_over_tails(notes, max_tail=0.25, max_gap=0.12):
    """A syllable's last pitch step, at most `max_tail` s long, that is already
    at the next syllable's pitch, inside one word ("bro" 2, "~" 5, "ken" 5):
    that syllable starts a moment early (the boundary comes from the letter
    count), so it gets the time instead of a blip of a "~" note.  Across
    words it is left alone: handing those over too took out 4% of all notes
    and matched the "~" notes removed in Chart Editor edits (Valerie), but
    put word starts earlier than hand charts have them (within 0.15 s: -3 to
    -6 points on Oasis).  Returns how many notes were folded in."""
    k, i = 0, len(notes) - 2
    while i >= 1:
        b, c = notes[i], notes[i + 1]
        if (b.text == "~" and c.text != "~" and not c.text.startswith(" ")
                and b.line == c.line
                and b.t1 - b.t0 <= max_tail and c.t0 - b.t1 <= max_gap
                and b.pitch == c.pitch):
            c.t0 = b.t0
            del notes[i]
            k += 1
        i -= 1
    return k


def remeasure_pitch(notes, times, midi, voiced, pre=0.0, min_frames=3):
    """Pitch each note from the frames it finally covers, after its timing
    was shaped: the median of its voiced frames (onset and offset glides
    included, as hand charts hear them), in the octave the note already has.
    The window starts `pre` s before the note."""
    for n in notes:
        a = int(np.searchsorted(times, n.t0 - pre))
        b = int(np.searchsorted(times, n.t1))
        fr = midi[a:b][voiced[a:b]]
        fr = fr[~np.isnan(fr)]
        if len(fr) < min_frames:
            continue
        pc = float(np.median(fr)) - PITCH_BASE
        k = round((n.pitch - pc) / 12)
        n.pf = pc + 12 * k
        n.pitch = int(round(n.pf))


def shape_timing(notes, hold=0.0, lead=0.08, tail=0.1, line_gap=0.15, min_len=0.02,
                 pitch=None, pitch_lead=0.05):
    """Timing the way hand charts do it, on notes in seconds with final lines:
    hold each line's last note `hold` s longer (0 = off), stopping `line_gap`
    s before the next line.  It was 0.3 s, tuned on agreement, which never
    counts a note that runs past the hand chart's; line-final notes then ended
    a median 0.25 s after the hand charts' (40-48% more than 0.3 s late, 2%
    early; Easy Lover's 0.9 s vs 0.4 s).  Without it, 43 curated charts:
    precision 55.8 -> 58.0, line ends > 0.6 s late 20% -> 9%, agreement
    -0.4 (2026-12-06, Gordon's choice).  With `pitch` = (times, midi, voiced), re-measure each note's
    pitch on its new span (starting `pitch_lead` s early); start every note
    `lead` s earlier (at the consonant, which the pitch tracker doesn't see),
    trimming the note before it to make room; then let every note ring up to
    `tail` s into the gap after it.  On 100 hand-made charts the pitch, lead
    and tail steps added 1.9 agreement points to hold + 0.05 s lead."""
    for i, n in enumerate(notes):
        nxt = notes[i + 1] if i + 1 < len(notes) else None
        if hold and (nxt is None or nxt.line != n.line):
            lim = n.t1 + hold if nxt is None else min(n.t1 + hold, nxt.t0 - line_gap)
            n.t1 = max(n.t1, lim)
    if pitch is not None:
        remeasure_pitch(notes, *pitch, pre=pitch_lead)
    if lead:
        for i, n in enumerate(notes):
            n.t0 = max(0.0, n.t0 - lead)
            if i and notes[i - 1].t1 > n.t0:
                prev = notes[i - 1]
                prev.t1 = max(prev.t0 + min_len, n.t0)
    if tail:
        for i, n in enumerate(notes):
            nxt = notes[i + 1] if i + 1 < len(notes) else None
            if nxt is None:
                lim = n.t1 + tail
            elif nxt.line == n.line:
                lim = min(n.t1 + tail, nxt.t0)
            else:
                lim = min(n.t1 + tail, nxt.t0 - line_gap)
            n.t1 = max(n.t1, lim)


def merge_held_steps(notes, tol=2.0, min_step=0.15, max_gap=0.05):
    """Fewer pitch steps (Gordon's choice, 2026-12-02): join a "~" step onto
    the note before it when, after key snapping and re-measuring
    (shape_timing), it is no more than `tol` semitones from it (a wobble,
    not a new note), or when it is shorter than `min_step` s (a blip).  The
    joined note keeps the pitch of the longer part.  Within a line, touching
    notes only.  Curated charts split more finely: with 2 / 0.15 s pitch
    agreement on 43 of them went 74.7 -> 71.7 (notes per hand-chart note
    1.13 -> 0.97); 0 / 0 keeps every step.
    Returns how many were joined."""
    k, i = 0, 1
    while i < len(notes):
        a, b = notes[i - 1], notes[i]
        if (b.text == "~" and a.line == b.line and b.t0 - a.t1 <= max_gap
                and a.adlib == b.adlib
                and (abs(b.pitch - a.pitch) <= tol or b.t1 - b.t0 < min_step)):
            if b.t1 - b.t0 > a.t1 - a.t0:
                a.pitch, a.pf = b.pitch, b.pf
            a.t1 = b.t1
            del notes[i]
            k += 1
            i = max(1, i - 1)          # the joined note may now join the one before
            continue
        i += 1
    return k


def quantize(notes, gap_s, bpm, min_len=2):
    bl = BEAT_NUM / bpm
    prev_end = 0
    for n in notes:
        b0 = max(int(round((n.t0 - gap_s) / bl)), prev_end)
        b1 = max(int(round((n.t1 - gap_s) / bl)), b0 + min_len)
        n.b0, n.b1 = b0, b1
        prev_end = b1
