"""Aligning lyric words to Whisper words and to the singing (timing)."""
import re

import numpy as np

from .audio import active_frac
from .core import HOP_S, Word


def norm(tok):
    return re.sub(r"[^\w']", "", tok.lower())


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


COMMON = set("""a an the and or but so for of to in on at by with from up as it its
i i'm im i'll ill i've ive i'd id me my mine you you're youre you'll youll your yours
we we'll well we're were our us he she his her they them their is are was be been
this that what no not oh yeah all do don't dont just now can will""".split())


def weak_anchors(toks, firm, src, asr):
    """Anchors to doubt when they disagree with the synced lyrics: words
    spliced in from a second listen (prob 0, `splice_heard`), and common
    short words ("I'll", "you", "all", "my") matched on their own - no
    neighbouring lyric word matched the neighbouring Whisper word.  Whisper
    often hears a different line with the same little words in it
    (Digsy's Dinner: "I'll pick you up" pinned to a later "I'll pass you").
    -> set of token indices."""
    weak = set()
    n = len(toks)
    for k in range(n):
        if firm[k] is None:
            continue
        if asr[src[k]].prob <= 0.0:
            weak.add(k)
            continue
        if norm(toks[k][1]) not in COMMON:
            continue
        li = toks[k][0]
        backed = any(0 <= m < n and toks[m][0] == li and firm[m] is not None
                     and src[m] == src[k] + (m - k) for m in (k - 1, k + 1))
        if not backed:
            weak.add(k)
    return weak


def doubt_line_starts(toks, firm, src, asr, win, act=None, start_tol=1.5,
                      end_tol=0.5):
    """With synced windows (already clock-offset): drop doubtful anchors
    (`weak_anchors`) that disagree with their line's window, and pin a line
    whose start lost its anchors to the window start.

    - a doubtful anchor ending more than `end_tol` s after its window would
      squeeze the next line (Digsy's "will all go green": "all" was the sung
      "For" of the next line);
    - from the start of a line, doubtful anchors are dropped while they
      disagree with the window start: the first word more than `start_tol` s
      from it, a later word earlier than that or later than the words before
      it could take (`_span`) plus `start_tol`;
    - a line that so lost its first word's anchor gets that word pinned at
      the window start, or the first singing (`act`) within 1 s after it
      (after the previous anchor, before the next one in the line).
    Modifies `firm` in place.  -> (anchors dropped, set of pinned tokens,
    set of lines that lost anchors)."""
    weak = weak_anchors(toks, firm, src, asr)
    lines = {}
    for k, (li, _) in enumerate(toks):
        lines.setdefault(li, []).append(k)
    dropped, pinned, touched = 0, set(), set()
    for li in sorted(lines):
        ks = lines[li]
        ws, we = win[li]
        for k in ks:
            if k in weak and firm[k] is not None and firm[k][1] > we + end_tol:
                firm[k] = None
                dropped += 1
                touched.add(li)
        lost = False
        for k in ks:
            if firm[k] is None:
                continue
            d = firm[k][0] - ws
            far = (abs(d) > start_tol if k == ks[0] else
                   d < -start_tol or d > _span(k - ks[0]) + start_tol)
            if k in weak and far:
                firm[k] = None
                dropped += 1
                lost = True
                touched.add(li)
                continue
            break
        first = ks[0]
        if not lost or firm[first] is not None:
            continue
        prev = max((firm[m][1] for m in range(first) if firm[m] is not None), default=0.0)
        nxt = min((firm[m][0] for m in ks if firm[m] is not None), default=we)
        t0 = max(ws, prev + 0.02)
        if act is not None:
            i0, step = int(t0 / HOP_S), int(1.0 / HOP_S)
            on = np.flatnonzero(act[i0:i0 + step])
            if len(on):
                t0 = (i0 + on[0]) * HOP_S
        # up to 1 s long, so notes.refine_line_onsets can still find the
        # breath before the sung onset inside it; the rest of the line needs
        # 0.15 s a word before the next anchor
        room = nxt - t0 - 0.15 * (len([m for m in ks if firm[m] is None]) - 1)
        if room >= 0.3:
            firm[first] = (t0, t0 + min(1.0, room))
            pinned.add(first)
    return dropped, pinned, touched


# Under this much singing time per word, a run of unheard repeated lines isn't
# sung there at all.  Measured: World in Motion's extra chorus had 0.0 s; sung
# lines Whisper missed in fast songs had 0.1-0.2 s (Savage Garden's verses 0.21,
# 0.25 here cost them 8 agreement points), so only "no room at all" counts.
SQUEEZE_S = 0.05


def unsung_repeats(lyric_lines, toks, firm, audio_end, act=None):
    """Lyric lines to leave out: repeats of a line that was sung elsewhere
    (Whisper heard it), sitting in a run of lines with no word heard, where
    the singing between the sung words around the run (vocal activity `act`)
    gives under SQUEEZE_S a word.  Lyrics of a longer edit (a chorus sung twice on the album, once
    here) used to be squeezed into that gap: World in Motion's second chorus,
    four lines in 6 s, pushing the lines after it out of place.
    -> set of line indices."""
    n = len(toks)
    heard = {toks[k][0] for k in range(n) if firm[k] is not None}
    key = [" ".join(norm(t) for t in ln) for ln in lyric_lines]
    sung = {key[li] for li in heard}
    first = {}
    for k, (li, _) in enumerate(toks):
        first.setdefault(li, k)
    lines = [li for li in range(len(lyric_lines)) if li in first]
    out, i = set(), 0
    while i < len(lines):
        if lines[i] in heard:
            i += 1
            continue
        j = i
        while j < len(lines) and lines[j] not in heard:
            j += 1
        k0 = first[lines[i]]
        k1 = first[lines[j]] if j < len(lines) else n
        before = [firm[m][1] for m in range(k0) if firm[m] is not None]
        after = [firm[m][0] for m in range(k1, n) if firm[m] is not None]
        lo, hi = (max(before) if before else 0.0), (min(after) if after else audio_end)
        room = hi - lo
        if act is not None and room > 0:
            room *= active_frac(act, lo, hi)     # only time with singing in it counts
        if room < SQUEEZE_S * (k1 - k0):
            out |= {li for li in lines[i:j] if key[li] and key[li] in sung}
        i = j
    return out


def _span(count):
    """Generous time `count` unanchored words need (seconds)."""
    return 0.6 * count + 0.4


def align_lyrics(lyric_lines, asr, act, audio_end, include_extras=True,
                 windows=None, log=None, stats=None, _skip=True):
    """Give every lyric word a time.  Words Whisper heard are anchors; the rest
    are spread over the *singing* between anchors.  With `windows` (from
    time-synced lyrics) every line is also confined to its own time window.
    `stats` (a dict) gets "outside": anchors dropped for falling outside their
    line's window, "anchored"/"words": lyric words pinned to a Whisper word /
    all lyric words, and with windows "first_matched"/"timed_lines", and
    "skipped_lines": repeated lines left out as not sung here (unsung_repeats)."""
    toks = [(li, t) for li, ln in enumerate(lyric_lines) for t in ln]
    n = len(toks)
    first_idx = {}
    for idx, (li, _) in enumerate(toks):
        first_idx.setdefault(li, idx)
    a = [norm(t) or f"\0a{i}" for i, (_, t) in enumerate(toks)]
    b = [norm(w.text) or f"\0b{i}" for i, w in enumerate(asr)]
    times, firm, hint, extras = [None] * n, [None] * n, [None] * n, []
    src = [None] * n                      # Whisper word index of each anchor
    for tag, i1, i2, j1, j2 in align_tokens(a, b):
        if tag == "equal":
            for k in range(i2 - i1):
                s, e = asr[j1 + k].start, asr[j1 + k].end
                if active_frac(act, s, e) >= 0.25:
                    times[i1 + k] = firm[i1 + k] = (s, e)
                    src[i1 + k] = j1 + k
        elif tag == "replace":
            s, e = asr[j1].start, asr[j2 - 1].end
            if (i2 - i1) <= 2 * (j2 - j1) + 1 and active_frac(act, s, e) >= 0.25:
                for k in range(i1, i2):
                    hint[k] = (s, e)
        elif tag == "insert" and include_extras:
            for j in range(j1, j2):
                w = asr[j]
                if (w.prob >= 0.4 and re.search(r"\w", w.text)   # not ".." / "-"
                        and active_frac(act, w.start, w.end) >= 0.5):
                    extras.append((i1, w))

    iso = drop_isolated_anchors(toks, firm)
    for k in range(n):
        if firm[k] is None:
            times[k] = None
    if log and iso:
        log(f"  {iso} Whisper anchors ignored (far from the rest of their line)")

    win, pinned = None, set()
    if windows and len(windows) >= len(first_idx):
        win = list(windows)
        # 1. the LRC clock may be offset from this recording: measure it
        off, nfirst = estimate_lrc_offset(toks, firm, win)
        win = [(s + off, e + off) for s, e in win]
        if stats is not None:
            stats["first_matched"], stats["timed_lines"] = nfirst, len(first_idx)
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
        if stats is not None:
            stats["outside"] = dropped
        # 3. little words / second-listen words placing a line far from its
        # synced start: trust the window instead
        doubted, pinned, touched = doubt_line_starts(toks, firm, src, asr, win, act)
        for k in range(n):
            times[k] = firm[k]
            if toks[k][0] in touched:
                hint[k] = None     # from the same mismatched stretch
        if log and (doubted or pinned):
            log(f"  {doubted} doubtful Whisper anchors ignored (far from the synced line "
                f"start), {len(pinned)} line start(s) set from the synced lyrics")

    drop = unsung_repeats(lyric_lines, toks, firm, audio_end, act) if _skip else set()
    if drop:
        if log:
            log(f"  {len(drop)} repeated lyric line(s) left out: not sung here (no room "
                "between the sung lines around them; lyrics of a longer edit?)")
        keep = [li for li in range(len(lyric_lines)) if li not in drop]
        words = align_lyrics([lyric_lines[li] for li in keep], asr, act, audio_end,
                             include_extras, [windows[li] for li in keep]
                             if windows and len(windows) == len(lyric_lines) else windows,
                             log, stats, _skip=False)
        if stats is not None:
            stats["skipped_lines"] = len(drop)
        return words
    if stats is not None:
        stats["anchored"] = sum(f is not None for f in firm) - len(pinned)
        stats["words"] = n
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
            l2, r2 = max(left, ws - 0.3), min(right, we + 0.3)
            if r2 > l2 + 0.05 * (j - k):       # only if the window fits between
                left, right = l2, r2             # the neighbouring anchors
        right_w = right
        if h:
            l2, r2 = max(left, h[0]), min(right, h[1])
            if r2 > l2 + 0.05 * (j - k):
                left, right = l2, r2
        if right <= left + 0.05 * (j - k):
            # no room: squeeze in right after the previous word (never jump
            # back before it, which scrambled word order inside a line)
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
        # a synced last line with nothing heard after it may fill its own
        # window (a long held last line: Letter From America's "Lochaber no
        # more" was squeezed into 3 s of its 11)
        fill_to = None
        if (win is not None and (j == n or toks[j][0] != li)
                and not any(firm[m] is not None for m in range(j, n))):
            fill_to = min(right_w, win[li][1])
        parts = []
        lo, hi = left, right
        if head > k:
            e = min(right, left + _span(head - k))
            if fill_to is not None and tail == j:
                e = max(e, fill_to)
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
                if fill_to is not None:
                    hi = max(hi, fill_to)
            parts.append((head, tail, lo, hi))
        for a, b, l2, r2 in parts:
            wts = [max(2, len(toks[m][1])) for m in range(a, b)]
            for m, tm in zip(range(a, b), spread(wts, l2, r2, act)):
                times[m] = tm
        prev_end = max(times[m][1] for m in range(k, j))
        k = j
    for m in range(1, n):          # lyric order is sacred: no word starts before
        ps, pe = times[m - 1]       # the one before it
        s0, e0 = times[m]
        if s0 < ps + 0.02:
            s0 = max(pe, ps + 0.02)
            times[m] = (s0, max(e0, s0 + 0.08))
    words = [Word(t, s, e, line=li, guessed=f is None)
             for (li, t), (s, e), f in zip(toks, times, firm)]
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


def drop_collapsed(asr, max_dur=0.05, min_run=3):
    """Whisper sometimes writes a run of words with no length, all at one
    instant: on a repeated line it copies the lyric prompt instead of
    listening (Sunshine on Leith: "my heart was broken" written four times
    where it is sung twice).  Such runs are not anchors for anything: drop
    runs of `min_run` or more words shorter than `max_dur` s.
    -> (kept words, number dropped)."""
    out, run, dropped = [], [], 0
    for w in list(asr) + [None]:
        if w is not None and w.end - w.start < max_dur:
            run.append(w)
            continue
        if len(run) >= min_run:
            dropped += len(run)
        else:
            out.extend(run)
        run = []
        if w is not None:
            out.append(w)
    return out, dropped


def find_asr_holes(asr, act, audio_end, min_gap=3.0, min_act=0.5):
    """Stretches of singing Whisper wrote nothing for: gaps of `min_gap` s or
    more between its words (or before the first / after the last) in which
    the isolated vocal is active at least `min_act` of the time.  Whisper
    skips repeated lines and sometimes a whole 30 s window; the lyric
    words of such a stretch were then only guessed (spread evenly), which
    is the mid-song drift that comes right again later.  -> [(start, end)]."""
    if not asr:
        return []
    edges = [(0.0, asr[0].start)] + [(a.end, b.start) for a, b in zip(asr, asr[1:])]
    edges.append((asr[-1].end, audio_end))
    return [(s, e) for s, e in edges
            if e - s >= min_gap and active_frac(act, s, e) >= min_act]


def splice_heard(asr, holes, heard, slack=0.1, min_prob=0.3):
    """Add the words a second listen `heard` inside the `holes` to `asr`
    (sorted by time), only those Whisper is fairly sure of (`min_prob`: on
    a long wordless "babe-e-e" it guesses unsure words, which pulled a lyric
    line half a minute out of place).  They come with prob 0: they help place
    lyric words, but are never kept as ad-libs on their own (a second listen
    to a short clip invents more).  -> (words, number added)."""
    from dataclasses import replace
    add = [replace(w, prob=0.0, seg_end=False) for w in heard
           if w.prob >= min_prob
           and any(s - slack <= (w.start + w.end) / 2 <= e + slack for s, e in holes)]
    return sorted(list(asr) + add, key=lambda w: w.start), len(add)
