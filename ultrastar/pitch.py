"""Pitch tracking (pYIN), pitch segmentation, octave folding, key detection and snapping."""
import numpy as np

from .core import HOP, HOP_S, SR


def _pyin(seg):
    import librosa

    from .fastviterbi import install
    install()                # same path as librosa's decoder, ~10x quicker
    f0, voiced, _ = librosa.pyin(
        seg, fmin=librosa.note_to_hz("C2"), fmax=librosa.note_to_hz("C6"),
        sr=SR, frame_length=2048, hop_length=HOP)
    return f0, voiced


def _spans(y, n, ctx, max_len, min_gap):
    """Frame spans [a, b) worth tracking: skips stretches where the (vocal)
    track is silent, and cuts long spans so they can run in parallel."""
    from .audio import frame_rms
    db = 20 * np.log10(frame_rms(y)[:n] + 1e-8)
    loud = db > np.percentile(db, 95) - 50
    loud = np.convolve(loud.astype(float), np.ones(2 * ctx + 1), "same") > 0
    d = np.diff(np.concatenate([[0], loud.astype(np.int8), [0]]))
    spans = []
    for a, b in zip(np.flatnonzero(d == 1), np.flatnonzero(d == -1)):
        if spans and a - spans[-1][1] < min_gap:
            spans[-1][1] = b
        else:
            spans.append([a, b])
    out = []
    for a, b in spans:
        k = max(1, int(np.ceil((b - a) / max_len)))
        edges = np.linspace(a, b, k + 1).astype(int)
        out += list(zip(edges[:-1], edges[1:]))
    return out


def _parallel(fn, jobs, workers, log):
    if workers > 1 and len(jobs) > 1:
        try:
            import multiprocessing as mp
            from concurrent.futures import ProcessPoolExecutor
            with ProcessPoolExecutor(workers, mp_context=mp.get_context("spawn")) as ex:
                return list(ex.map(fn, jobs))
        except Exception as e:           # e.g. inside a daemon process
            log(f"  (parallel pitch tracking unavailable: {e}; using one core)")
    return [fn(j) for j in jobs]


def track_pitch(y, log, workers=None, ctx_s=0.5, chunk_s=30.0):
    """pYIN pitch track, one value per HOP.  Silent stretches are skipped and
    the rest is cut into ~30 s pieces tracked on several CPU cores at once
    (each with 0.5 s of context either side, so the result matches tracking
    the whole song in one go)."""
    import os
    log("Tracking pitch (pYIN)...")
    n = 1 + len(y) // HOP
    ctx = int(ctx_s / HOP_S)
    spans = _spans(y, n, ctx, int(chunk_s / HOP_S), 2 * ctx)
    jobs = []
    for a, b in spans:
        s0 = max(0, a - ctx)
        jobs.append(y[s0 * HOP:min(len(y), (b + ctx) * HOP)])
    if workers is None:
        workers = max(1, min(3, (os.cpu_count() or 2) - 1))   # same result; more
        # workers hardly help since the quick decoder (fastviterbi) and cost memory
    res = _parallel(_pyin, jobs, workers, log)
    f0 = np.full(n, np.nan)
    voiced = np.zeros(n, bool)
    for (a, b), (sf, sv) in zip(spans, res):
        off = a - max(0, a - ctx)
        k = min(b - a, len(sf) - off)
        f0[a:a + k], voiced[a:a + k] = sf[off:off + k], sv[off:off + k]
    log(f"  tracked {sum(b - a for a, b in spans) / n * 100:.0f}% of the song "
        f"(rest silent) in {len(spans)} pieces on {min(workers, len(spans))} cores")
    midi = np.full_like(f0, np.nan)
    ok = ~np.isnan(f0)
    midi[ok] = 12 * np.log2(f0[ok] / 440.0) + 69
    times = np.arange(n) * HOP_S
    voiced = voiced & ok
    # correct a recording that is tuned sharp/flat (e.g. old tape-speed masters)
    idx = np.where(voiced)[0]
    if len(idx) > 300:
        frac = midi[idx] - np.round(midi[idx])
        off = float(np.angle(np.mean(np.exp(2j * np.pi * frac))) / (2 * np.pi))
        midi = midi - off
        log(f"  tuning offset {off * 100:+.0f} cents (corrected)")
    return times, midi, voiced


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
