"""Learning from edits saved in the Chart Editor.

Every save of a generated chart (and every regeneration of an edited one)
compares it with the copy the generator made (.autogen/, feedback.py) and
keeps what the person corrected, per song, in <library>/.cache/learned.json:

    shift_ms    the whole song moved (a GAP change), after which
    start_ms    how far each line's first note was moved (0 = left alone)
    end_ms      how far each line's last note's end was moved
    golden      golden share of sung beats: auto -> edited
    octave      the whole song moved by octaves (12 = up one)

The next generation then uses it (Options.learn_edits, on by default):

  * library-wide, once 3+ songs with 40+ line starts were checked by hand:
    line starts / line ends move by the trimmed mean of those corrections
    (most notes are left alone, so the mean is small), shrunk towards 0 for
    little evidence and capped at +-100 ms; the golden share scales by the
    median edited/auto ratio (kept within 4-15% of sung beats);
  * for the same song, regenerated: its own whole-song offset (30+ ms) and
    octave move are applied again, so a re-run doesn't undo them.

Only charts made by a generator that scores confidence (2026-11-29 on) are
learned from: older edits were already used to tune the generator by hand,
and learning them again would correct twice.  No Tk, no heavy imports."""
import datetime as _dt
import json
import os
import statistics as st

from .feedback import _read_json, match_notes, parse_chart, snapshot_paths

LEARN_FILE = "learned.json"
MIN_SONGS, MIN_NOTES = 3, 40
CAP_MS = 100.0
CLIP_MS = 1000.0          # bigger moves fix structure (wrong line), not timing
SHRINK = 100              # evidence needed for half the measured bias
SONG_SHIFT_MS = 30.0


def library_root(chart):
    """The library a chart belongs to: the folder that holds its song folder."""
    return os.path.dirname(os.path.dirname(os.path.abspath(chart)))


def learn_path(root):
    return os.path.join(root, ".cache", LEARN_FILE)


def load(root):
    data = _read_json(learn_path(root))
    return data if isinstance(data.get("songs"), dict) else {"version": 1, "songs": {}}


def _save(root, data):
    p = learn_path(root)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p + ".part", "w", encoding="utf-8") as f:
        json.dump(data, f, indent=1)
    os.replace(p + ".part", p)


def _golden_share(notes):
    sung = [n for n in notes if n["kind"] in ":*"]
    beats = sum(n["length"] for n in sung)
    return sum(n["length"] for n in sung if n["kind"] == "*") / beats if beats else 0.0


def lessons(auto_path, edit_path, applied=None):
    """What one hand edit teaches (see the module text), or None if the two
    charts don't share enough notes to compare.  applied: the adjustments the
    generator had already made to the auto chart (its snapshot's
    info.learned), added back so lessons stay relative to the raw generator
    and a correction isn't forgotten once it has been applied."""
    ap = applied or {}
    a, e = parse_chart(auto_path), parse_chart(edit_path)
    an, en = a["notes"], e["notes"]
    pairs, _ = match_notes(an, en)
    if len(pairs) < 10:
        return None
    starts = [(en[j]["t0"] - an[i]["t0"]) * 1000 for i, j in pairs]
    shift = st.median(starts)
    pitch = st.median([en[j]["pitch"] - an[i]["pitch"] for i, j in pairs])
    start_ms, end_ms, moved = [], [], 0
    for (i, j), ds in zip(pairs, starts):
        x, y = an[i], en[j]
        if x["first"]:
            r = ds - shift
            if abs(r) <= CLIP_MS:
                start_ms.append(round(r + ap.get("start_ms", 0)))
                moved += abs(r) >= 20
        if x["last"]:
            r = (y["t1"] - x["t1"]) * 1000 - shift
            if abs(r) <= CLIP_MS:
                end_ms.append(round(r + ap.get("end_ms", 0)))
                moved += abs(r) >= 20
    octave = int(round(pitch / 12)) * 12 if abs(pitch) >= 11 else 0
    scale = ap.get("golden_scale") or 1.0
    return dict(shift_ms=round(shift + ap.get("song_shift_ms", 0)),
                octave=octave + ap.get("octave", 0),
                start_ms=start_ms, end_ms=end_ms,
                golden=[round(_golden_share(an) / scale, 4), round(_golden_share(en), 4)],
                matched=len(pairs), moved=moved,
                updated=_dt.datetime.now().isoformat(timespec="seconds"))


def learnable(meta):
    """Was the snapshot made by a generator recent enough to learn from?"""
    return isinstance((meta or {}).get("info", {}).get("confidence"), dict)


def record(chart, log=lambda m: None, auto=None, meta=None):
    """Keep what the person changed in `chart` against its generated copy.
    -> one line saying what was learned, or "" (not generated here, too old,
    unchanged).  Never raises."""
    try:
        snap, meta_p = snapshot_paths(chart)
        auto = auto or snap
        meta = _read_json(meta_p) if meta is None else meta
        if not (os.path.isfile(chart) and os.path.isfile(auto) and learnable(meta)):
            return ""
        got = lessons(auto, chart, (meta.get("info") or {}).get("learned"))
        if got is None:
            return ""
        root = library_root(chart)
        data = load(root)
        data["songs"][os.path.basename(os.path.dirname(os.path.abspath(chart)))] = got
        _save(root, data)
        txt = (f"learned from your edits: {got['moved']} line start/end move(s)"
               + (f", whole song {got['shift_ms']:+d} ms" if abs(got["shift_ms"]) >= SONG_SHIFT_MS
                  else "")
               + (f", octave {got['octave']:+d}" if got["octave"] else ""))
        log("  " + txt)
        return txt
    except Exception as e:                       # never stop a save for this
        log(f"  (couldn't learn from the edits: {e})")
        return ""


def _trimmed_mean(xs, cut=0.1):
    xs = sorted(xs)
    k = int(len(xs) * cut)
    xs = xs[k:len(xs) - k] or xs
    return sum(xs) / len(xs)


def _bias(values, songs):
    if songs < MIN_SONGS or len(values) < MIN_NOTES:
        return 0.0
    b = _trimmed_mean(values) * len(values) / (len(values) + SHRINK)
    b = max(-CAP_MS, min(CAP_MS, b))
    return round(b) if abs(b) >= 5 else 0.0


def adjustments(root, song=None):
    """-> dict(start_ms, end_ms, golden_scale, song_shift_ms, octave, songs)
    for the next generation into `root` (song: its folder name)."""
    data = load(root)
    songs = data["songs"]
    others = {k: v for k, v in songs.items() if k != song}
    starts = [x for v in others.values() for x in v.get("start_ms", [])]
    ends = [x for v in others.values() for x in v.get("end_ms", [])]
    ratios = [v["golden"][1] / v["golden"][0] for v in others.values()
              if v.get("golden") and v["golden"][0] > 0.01]
    out = dict(start_ms=_bias(starts, len(others)), end_ms=_bias(ends, len(others)),
               golden_scale=round(st.median(ratios), 2)
               if len(ratios) >= MIN_SONGS else 1.0,
               song_shift_ms=0, octave=0, songs=len(others))
    own = songs.get(song) if song else None
    if own:
        if abs(own.get("shift_ms", 0)) >= SONG_SHIFT_MS:
            out["song_shift_ms"] = own["shift_ms"]
        out["octave"] = own.get("octave", 0)
    return out


def apply(notes, adj, golden_fraction, log=lambda m: None):
    """Move pipeline notes (seconds, before quantizing) as learned.
    -> the golden fraction to use."""
    from .chart import group_lines
    s, e = adj.get("start_ms", 0) / 1000, adj.get("end_ms", 0) / 1000
    shift, octave = adj.get("song_shift_ms", 0) / 1000, adj.get("octave", 0)
    said = []
    if s or e:
        lines = group_lines(notes)
        for li, ln in enumerate(lines):          # starts first, kept after the line before
            if s:
                lo = lines[li - 1][-1].t1 if li else 0.0
                ln[0].t0 = min(max(ln[0].t0 + s, lo), ln[0].t1 - 0.05)
        for li, ln in enumerate(lines):          # then ends, kept before the next line
            if e:
                last = ln[-1]
                hi = lines[li + 1][0].t0 if li + 1 < len(lines) else last.t1 + abs(e)
                last.t1 = max(min(last.t1 + e, hi), last.t0 + 0.05)
        said.append(f"line starts {adj['start_ms']:+.0f} ms, line ends {adj['end_ms']:+.0f} ms "
                    f"(from edits of {adj['songs']} songs)")
    if shift:
        for n in notes:
            n.t0, n.t1 = max(0.0, n.t0 + shift), max(0.05, n.t1 + shift)
        said.append(f"whole song {adj['song_shift_ms']:+d} ms (your earlier edit)")
    if octave:
        for n in notes:
            if n.pitch is not None:
                n.pitch += octave
        said.append(f"octave {octave:+d} (your earlier edit)")
    gf = golden_fraction
    scale = adj.get("golden_scale", 1.0)
    if scale != 1.0:
        gf = min(0.15, max(0.04, golden_fraction * scale))
        said.append(f"golden notes {gf:.0%} of sung beats (edits x{scale:.2f})")
    if said:
        log("Learned from edits: " + "; ".join(said))
    return gf
