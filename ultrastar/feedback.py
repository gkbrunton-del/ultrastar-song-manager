"""Learning from manual edits: what people fix in the generated charts.

1. Every generation keeps a copy of the chart exactly as the generator wrote
   it, plus the settings it used, in the song folder:

       <song>/.autogen/<Artist - Title>.txt.autogen     the auto chart
       <song>/.autogen/<Artist - Title>.autogen.json    settings, time, sha256

   (".txt.autogen", not ".txt": UltraStar scans song folders recursively and
   would list a second .txt as a duplicate song.)  If the chart on disk was
   edited since the last snapshot and is about to be regenerated, the old
   pair is archived in <song>/.autogen/history/<time>/ first, so no edit is lost.

2. scan_library() finds every chart whose content differs from its snapshot
   (= edited by hand), diffs it note by note against the auto version and
   aggregates the differences over the whole library:
   timing shifts (line starts/ends separately), length changes, pitch
   changes (octave errors separately), added/deleted notes, split/merge,
   golden/freestyle changes, line-break moves, GAP/BPM/header changes.
   Hand-made reference charts ("<song> Good.txt", "<song>.txt.orig") are compared too, against
   the latest auto chart, and reported separately.

3. write_report() writes feedback/latest.json (everything, machine readable)
   and feedback/latest.md (most common error patterns, worst examples with
   timestamps), plus dated copies in feedback/reports/.

    python ultrastar_song_manager.py --feedback [LIBRARY]
    python -m ultrastar.feedback [LIBRARY]

No Tk, no heavy imports."""
import dataclasses
import datetime as _dt
import hashlib
import json
import os
import re
import shutil
import statistics as st
import sys

from .core import BEAT_NUM, ROOT

SNAP_DIR = ".autogen"
SNAP_EXT = ".txt.autogen"
META_EXT = ".autogen.json"
FEEDBACK_DIR = os.path.join(ROOT, "feedback")
REPORT_VERSION = 1
KEEP_REPORTS = 30
WORST_N = 12
REF_SUFFIXES = (" good.txt", ".txt.orig", ".orig.txt")   # hand-made reference charts


# =============================================================== snapshots ===
def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 16), b""):
            h.update(block)
    return h.hexdigest()


def snapshot_paths(chart):
    """-> (auto chart copy, metadata json) for a chart path."""
    folder = os.path.dirname(os.path.abspath(chart))
    stem = os.path.splitext(os.path.basename(chart))[0]
    d = os.path.join(folder, SNAP_DIR)
    return os.path.join(d, stem + SNAP_EXT), os.path.join(d, stem + META_EXT)


def _read_json(path):
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _stamp(now=None):
    return (now or _dt.datetime.now()).strftime("%Y%m%d-%H%M%S")


def archive_if_edited(chart, log=print):
    """Call before the generator overwrites `chart`: if it was edited by hand
    since its snapshot, keep the (auto, edited) pair in .autogen/history/.
    -> the archive folder, or None."""
    snap, meta_p = snapshot_paths(chart)
    if not (os.path.isfile(chart) and os.path.isfile(snap)):
        return None
    meta = _read_json(meta_p)
    if sha256(chart) == (meta.get("sha256") or sha256(snap)):
        return None
    dst = os.path.join(os.path.dirname(snap), "history", _stamp())
    n = 1
    while os.path.exists(dst):
        n += 1
        dst = os.path.join(os.path.dirname(snap), "history", f"{_stamp()}-{n}")
    os.makedirs(dst)
    shutil.copyfile(snap, os.path.join(dst, "auto" + SNAP_EXT))
    shutil.copyfile(chart, os.path.join(dst, "edited.txt.edited"))
    meta["archived"] = _dt.datetime.now().isoformat(timespec="seconds")
    meta["chart"] = os.path.basename(chart)
    with open(os.path.join(dst, "meta.json"), "w", encoding="utf-8") as f:
        json.dump(meta, f, indent=1)
    log(f"  kept your manual edits of the previous chart for the accuracy report "
        f"({os.path.relpath(dst, os.path.dirname(os.path.abspath(chart)))})")
    return dst


def _jsonable(v):
    if isinstance(v, (str, int, float, bool)) or v is None:
        return v
    if isinstance(v, dict):
        return {str(k): _jsonable(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_jsonable(x) for x in v]
    return str(v)


def save_snapshot(chart, opts=None, info=None, log=print):
    """Call right after the generator wrote `chart`: copy it to .autogen/ with
    a JSON of the settings, time and hash.  -> the snapshot path."""
    snap, meta_p = snapshot_paths(chart)
    os.makedirs(os.path.dirname(snap), exist_ok=True)
    shutil.copyfile(chart, snap)
    settings = {}
    if opts is not None:
        try:
            settings = dataclasses.asdict(opts)
        except TypeError:
            settings = dict(vars(opts))
    meta = {"chart": os.path.basename(chart),
            "created": _dt.datetime.now().isoformat(timespec="seconds"),
            "sha256": sha256(chart),
            "settings": _jsonable(settings),
            "info": _jsonable(info or {})}
    with open(meta_p + ".part", "w", encoding="utf-8") as f:
        json.dump(meta, f, indent=1)
    os.replace(meta_p + ".part", meta_p)
    return snap


# ================================================================= parsing ===
def _decode(raw):
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return raw.decode("cp1252", errors="replace")


def _num(s, default=0.0):
    try:
        return float(str(s).strip().replace(",", "."))
    except ValueError:
        return default


def parse_chart(path):
    """-> dict(header, bpm, gap_ms, notes).  Each note: kind, beat, length,
    pitch, text, t0, t1 (seconds), line (index), first, last (in its line)."""
    with open(path, "rb") as f:
        text = _decode(f.read())
    header, notes = {}, []
    line, offset = 0, 0
    relative = False
    for ln in text.splitlines():
        if ln.startswith("#"):
            k, _, v = ln[1:].partition(":")
            header[k.strip().upper()] = v.strip()
            relative = header.get("RELATIVE", "").lower() in ("yes", "true", "1")
        elif len(ln) > 2 and ln[0] in ":*FRG" and ln[1] == " ":
            p = ln.split(" ", 4)
            try:
                b, l, pi = int(p[1]), int(p[2]), int(p[3])
            except (ValueError, IndexError):
                continue
            notes.append(dict(kind=p[0], beat=b + offset, length=l, pitch=pi,
                              text=p[4] if len(p) > 4 else "", line=line))
        elif ln.startswith("-"):
            parts = ln[1:].split()
            if notes and notes[-1]["line"] == line:
                line += 1
            if relative and parts:
                offset += int(_num(parts[-1]))
        elif ln.strip() == "E":
            break
    from .fileio import lead_word_spaces           # trailing-space charts read the same
    for n, t in zip(notes, lead_word_spaces([n["text"] for n in notes])):
        n["text"] = t
    bpm = _num(header.get("BPM", "0"))
    if bpm <= 0:
        raise ValueError(f"{os.path.basename(path)} has no #BPM - not an UltraStar chart?")
    gap_ms = _num(header.get("GAP", "0"))
    bl = BEAT_NUM / bpm
    for i, n in enumerate(notes):
        n["t0"] = gap_ms / 1000 + n["beat"] * bl
        n["t1"] = gap_ms / 1000 + (n["beat"] + n["length"]) * bl
        n["first"] = i == 0 or notes[i - 1]["line"] != n["line"]
        n["last"] = i == len(notes) - 1 or notes[i + 1]["line"] != n["line"]
    return dict(header=header, bpm=bpm, gap_ms=gap_ms, notes=notes, beat_s=bl)


# ================================================================== diffing ===
def norm(t):
    t = t.strip()
    if t in ("~", "-", ""):
        return "~"
    return re.sub(r"[^\w']", "", t.lower().lstrip("~")) or "~"


def _joined(ns):
    return "".join(norm(n["text"]) for n in ns if norm(n["text"]) != "~")


def _overlap(a, b):
    return min(a["t1"], b["t1"]) - max(a["t0"], b["t0"])


def _pos(n):
    if n["first"] and n["last"]:
        return "single"
    return "start" if n["first"] else "end" if n["last"] else "mid"


def ts(sec):
    """Seconds -> 'm:ss.ss' (the time to look at in the editor/player)."""
    sec = max(0.0, sec)
    return f"{int(sec // 60)}:{sec % 60:05.2f}"


def _brief(n):
    return {"t": round(n["t0"], 3), "at": ts(n["t0"]), "text": n["text"],
            "kind": n["kind"], "beat": n["beat"], "len": n["length"], "pitch": n["pitch"],
            "dur_ms": round((n["t1"] - n["t0"]) * 1000)}


MATCH_WINDOW_S = 6.0      # same syllable further apart than this (after the
                          # song-wide offset) is not the same note
GAP_COST = 0.6
NEAR_S = 0.1             # a "~" this close to a note continues it


def _global_shift(auto, edit, reach=30.0, bin_s=0.1):
    """Song-wide offset (s) edit - auto, e.g. from a GAP change: the shift
    that lines up the most same-text notes (ties: the smallest shift)."""
    import bisect
    et = [n["t0"] for n in edit]
    E = [norm(n["text"]) for n in edit]
    votes = {}
    for a in auto:
        ta, na = a["t0"], norm(a["text"])
        for j in range(bisect.bisect_left(et, ta - reach), bisect.bisect_right(et, ta + reach)):
            if E[j] == na:
                b = round((et[j] - ta) / bin_s)
                votes[b] = votes.get(b, 0) + 1
    if not votes:
        return 0.0
    best = max(votes, key=lambda b: (votes[b] + votes.get(b - 1, 0) * 0.5
                                     + votes.get(b + 1, 0) * 0.5, -abs(b)))
    return best * bin_s


def _align(auto, edit, shift):
    """Needleman-Wunsch over notes: same text close in time scores high,
    different text only pairs when the notes overlap.  Unlike difflib this
    can't pair a chorus with a different repeat of it.
    -> [(i or None, j or None)] in order."""
    A, E = [norm(n["text"]) for n in auto], [norm(n["text"]) for n in edit]
    na, ne = len(auto), len(edit)
    et0 = [n["t0"] - shift for n in edit]
    et1 = [n["t1"] - shift for n in edit]
    NEG = -1e9
    score = [[0.0] * (ne + 1) for _ in range(na + 1)]
    move = [[0] * (ne + 1) for _ in range(na + 1)]     # 0 diag, 1 up (del), 2 left (ins)
    for j in range(1, ne + 1):
        score[0][j], move[0][j] = -GAP_COST * j, 2
    import bisect
    for i in range(1, na + 1):
        a = auto[i - 1]
        row, prev, mv = score[i], score[i - 1], move[i]
        row[0], mv[0] = -GAP_COST * i, 1
        lo = bisect.bisect_left(et0, a["t0"] - MATCH_WINDOW_S)
        hi = bisect.bisect_right(et0, a["t0"] + MATCH_WINDOW_S)
        ai, at0, at1 = A[i - 1], a["t0"], a["t1"]
        for j in range(1, ne + 1):
            best, m = prev[j] - GAP_COST, 1
            left = row[j - 1] - GAP_COST
            if left > best:
                best, m = left, 2
            if lo < j <= hi:
                jj = j - 1
                if E[jj] == ai:
                    s = 2.0 - min(1.8, abs(et0[jj] - at0) / 2.0)
                elif min(at1, et1[jj]) - max(at0, et0[jj]) > 0:
                    s = 0.1
                else:
                    s = NEG
                if prev[j - 1] + s > best:
                    best, m = prev[j - 1] + s, 0
            row[j], mv[j] = best, m
    path, i, j = [], na, ne
    while i or j:
        m = move[i][j]
        if m == 0:
            path.append((i - 1, j - 1))
            i, j = i - 1, j - 1
        elif m == 1:
            path.append((i - 1, None))
            i -= 1
        else:
            path.append((None, j - 1))
            j -= 1
    return path[::-1]


def match_notes(auto, edit):
    """Align two note lists.  -> (pairs [(i, j)], events) where events are
    split/merge/added/deleted dicts (indices into auto/edit)."""
    A, E = [norm(n["text"]) for n in auto], [norm(n["text"]) for n in edit]
    path = _align(auto, edit, _global_shift(auto, edit))
    pairs, events = [], []
    # chunks between anchors (same-text pairs) are classified like difflib opcodes
    chunks, cur = [], []
    for i, j in path:
        if i is not None and j is not None and A[i] == E[j]:
            if cur:
                chunks.append(cur)
                cur = []
            pairs.append((i, j))
        else:
            cur.append((i, j))
    if cur:
        chunks.append(cur)
    for ch in chunks:
        ai = [i for i, _ in ch if i is not None]
        ej = [j for _, j in ch if j is not None]
        i1, i2 = (ai[0], ai[-1] + 1) if ai else (None, None)
        j1, j2 = (ej[0], ej[-1] + 1) if ej else (None, None)
        a_ns = [auto[i] for i in ai]
        e_ns = [edit[j] for j in ej]
        if not ai:          # only inserted notes
            before = [i for i, j in pairs if j < j1]
            prev = auto[before[-1]] if before else None
            if all(E[j] == "~" for j in ej) and prev and any(_overlap(prev, n) >= -NEAR_S for n in e_ns):
                events.append(dict(type="split", auto=[before[-1]], edit=ej,
                                   note="continuation (~) added"))
            else:
                events += [dict(type="added", auto=[], edit=[j]) for j in ej]
            continue
        if not ej:          # only deleted notes
            before = [j for i, j in pairs if i < i1]
            prev = edit[before[-1]] if before else None
            if all(A[i] == "~" for i in ai) and prev and any(_overlap(prev, n) >= -NEAR_S for n in a_ns):
                events.append(dict(type="merge", auto=ai, edit=[before[-1]],
                                   note="continuation (~) removed"))
            else:
                events += [dict(type="deleted", auto=[i], edit=[]) for i in ai]
            continue
        if _joined(a_ns) and _joined(a_ns) == _joined(e_ns) and len(ai) != len(ej):
            events.append(dict(type="split" if len(ai) < len(ej) else "merge",
                               auto=ai, edit=ej))
            continue
        # text corrected / different notes: keep the aligner's pairs
        for i, j in ch:
            if i is not None and j is not None:
                pairs.append((i, j))
            elif i is not None:
                events.append(dict(type="deleted", auto=[i], edit=[]))
            else:
                events.append(dict(type="added", auto=[], edit=[j]))
    pairs.sort()
    return pairs, events


def diff_charts(auto_path, edit_path):
    """Note-by-note differences between an auto chart and its edited version."""
    a, e = parse_chart(auto_path), parse_chart(edit_path)
    an, en = a["notes"], e["notes"]
    pairs, events = match_notes(an, en)
    tol = max(0.5 * e["beat_s"], 0.02)           # under half a beat = not moved
    out = dict(auto_notes=len(an), edit_notes=len(en), matched=len(pairs),
               header={}, timing=[], pitch=[], kinds=[], text=[], structure=[],
               lines={}, unchanged=0)
    for k in sorted(set(a["header"]) | set(e["header"])):
        va, ve = a["header"].get(k, ""), e["header"].get(k, "")
        if va != ve:
            out["header"][k] = [va, ve]
    out["gap_delta_ms"] = round(e["gap_ms"] - a["gap_ms"], 1)
    out["bpm_ratio"] = round(e["bpm"] / a["bpm"], 4)

    starts = [(en[j]["t0"] - an[i]["t0"]) * 1000 for i, j in pairs]
    glob = st.median(starts) if starts else 0.0
    out["global_shift_ms"] = round(glob, 1)
    pitch_d = [en[j]["pitch"] - an[i]["pitch"] for i, j in pairs]
    out["global_pitch"] = st.median(pitch_d) if pitch_d else 0
    for (i, j), ds in zip(pairs, starts):
        x, y = an[i], en[j]
        de = (y["t1"] - x["t1"]) * 1000
        changed = False
        if abs(ds) > tol * 1000 or abs(de) > tol * 1000:
            changed = True
            out["timing"].append(dict(pos=_pos(x), start_ms=round(ds), end_ms=round(de),
                                      len_ms=round(de - ds), resid_ms=round(ds - glob),
                                      auto=_brief(x), edit=_brief(y)))
        dp = y["pitch"] - x["pitch"]
        if dp:
            changed = True
            octave = dp % 12 == 0
            out["pitch"].append(dict(delta=dp, octave=octave, pos=_pos(x),
                                     auto=_brief(x), edit=_brief(y)))
        if x["kind"] != y["kind"]:
            changed = True
            out["kinds"].append(dict(change=f"{x['kind']}->{y['kind']}",
                                     auto=_brief(x), edit=_brief(y)))
        if norm(x["text"]) != norm(y["text"]):
            changed = True
            out["text"].append(dict(auto=_brief(x), edit=_brief(y)))
        out["unchanged"] += not changed
    for ev in events:
        ev = dict(ev)
        ev["auto"] = [_brief(an[i]) for i in ev["auto"]]
        ev["edit"] = [_brief(en[j]) for j in ev["edit"]]
        at = (ev["auto"] or ev["edit"])[0]
        ev["at"], ev["t"] = at["at"], at["t"]
        out["structure"].append(ev)
    out["lines"] = _line_changes(an, en, pairs)
    out["edited"] = bool(out["timing"] or out["pitch"] or out["kinds"] or out["text"]
                         or out["structure"] or out["lines"]["moved"]
                         or out["lines"]["removed"] or out["lines"]["added"]
                         or "GAP" in out["header"] or "BPM" in out["header"])
    return out


def _line_changes(an, en, pairs):
    """Line breaks: auto line starts that the edit dropped/moved, edit line
    starts the generator didn't have.  Moves are within 3 notes."""
    removed = [i for i, j in pairs if an[i]["first"] and not en[j]["first"] and i > 0]
    added = [i for i, j in pairs if en[j]["first"] and not an[i]["first"]]
    moved, used = [], set()
    for r in removed:
        near = [x for x in added if x not in used and abs(x - r) <= 3]
        if near:
            x = min(near, key=lambda x: abs(x - r))
            used.add(x)
            moved.append(dict(by_notes=x - r, at=ts(an[r]["t0"]), t=round(an[r]["t0"], 3),
                              auto_line_starts=an[r]["text"], edit_line_starts=an[x]["text"]))
    moved_from = {m["t"] for m in moved}
    rem = [dict(at=ts(an[i]["t0"]), t=round(an[i]["t0"], 3), text=an[i]["text"])
           for i in removed if round(an[i]["t0"], 3) not in moved_from]
    add = [dict(at=ts(an[i]["t0"]), t=round(an[i]["t0"], 3), text=an[i]["text"])
           for i in added if i not in used]

    def words_per_line(ns):
        per = {}
        for n in ns:
            if norm(n["text"]) != "~" and (n["text"].startswith(" ") or n["first"]):
                per[n["line"]] = per.get(n["line"], 0) + 1
        return round(st.mean(per.values()), 2) if per else 0
    return dict(auto_lines=len({n["line"] for n in an}), edit_lines=len({n["line"] for n in en}),
                auto_words_per_line=words_per_line(an), edit_words_per_line=words_per_line(en),
                moved=moved, removed=rem, added=add)


# ============================================================ library scan ===
def _find_reference(folder):
    for fn in sorted(os.listdir(folder)):
        if any(fn.lower().endswith(s) for s in REF_SUFFIXES):
            return os.path.join(folder, fn)
    return ""


def pairs_in_song(folder, references=True):
    """-> [dict(source, auto, edit, meta)] comparisons for one song folder."""
    from .library import read_song
    out = []
    snapd = os.path.join(folder, SNAP_DIR)
    metas = []
    if os.path.isdir(snapd):
        for fn in sorted(os.listdir(snapd)):
            if fn.endswith(META_EXT):
                stem = fn[:-len(META_EXT)]
                snap = os.path.join(snapd, stem + SNAP_EXT)
                if os.path.isfile(snap):
                    metas.append((snap, _read_json(os.path.join(snapd, fn))))
        hist = os.path.join(snapd, "history")
        if os.path.isdir(hist):
            for d in sorted(os.listdir(hist)):
                p = os.path.join(hist, d)
                auto, edit = os.path.join(p, "auto" + SNAP_EXT), os.path.join(p, "edited.txt.edited")
                if os.path.isfile(auto) and os.path.isfile(edit):
                    out.append(dict(source="history", auto=auto, edit=edit,
                                    meta=_read_json(os.path.join(p, "meta.json"))))
    latest_auto, latest_meta = "", {}
    for snap, meta in metas:
        chart = os.path.join(folder, meta.get("chart", ""))
        if not meta.get("chart") or not os.path.isfile(chart):
            chart = read_song(folder).chart       # renamed since: use the folder's chart
        if not latest_auto or meta.get("created", "") > latest_meta.get("created", ""):
            latest_auto, latest_meta = snap, meta
        if chart and os.path.isfile(chart) and sha256(chart) != meta.get("sha256"):
            out.append(dict(source="edited", auto=snap, edit=chart, meta=meta))
    if references:
        ref = _find_reference(folder)
        if ref:
            auto, meta = latest_auto, latest_meta
            if not auto:                              # no snapshot yet: the main chart
                auto = read_song(folder).chart
                meta = {"note": "no snapshot: compared with the folder's chart, "
                                "generator version unknown"}
            if auto and os.path.normcase(auto) != os.path.normcase(ref):
                out.append(dict(source="reference", auto=auto, edit=ref, meta=meta))
    return out


def scan_library(root, references=True, log=lambda m: None, folders=None):
    """Diff every edited chart (and reference chart) in the library, or only
    in the given song folders."""
    from .library import song_folders
    songs, errors, checked = [], [], 0
    for folder in (song_folders(root) if folders is None else folders):
        checked += 1
        try:
            todo = pairs_in_song(folder, references)
        except OSError as err:
            errors.append(dict(song=os.path.basename(folder), error=str(err)))
            continue
        for p in todo:
            try:
                d = diff_charts(p["auto"], p["edit"])
            except (OSError, ValueError) as err:
                errors.append(dict(song=os.path.basename(folder), error=str(err)))
                continue
            d.update(song=os.path.basename(folder), source=p["source"],
                     auto_file=os.path.relpath(p["auto"], root),
                     edit_file=os.path.relpath(p["edit"], root),
                     generated=p["meta"].get("created", ""),
                     settings=p["meta"].get("settings", {}),
                     note=p["meta"].get("note", ""))
            songs.append(d)
            log(f"{d['song']} ({p['source']}): {d['matched']} matched notes")
    return dict(songs=songs, errors=errors, folders=checked)


# =============================================================== aggregate ===
def _stats(xs):
    xs = [float(x) for x in xs]
    if not xs:
        return dict(n=0)
    ab = sorted(abs(x) for x in xs)
    return dict(n=len(xs), median=round(st.median(xs), 1), mean=round(st.mean(xs), 1),
                median_abs=round(st.median(ab), 1), p90_abs=round(ab[int(0.9 * (len(ab) - 1))], 1),
                later=sum(x > 0 for x in xs), earlier=sum(x < 0 for x in xs))


def aggregate(songs):
    """Library-wide numbers for one group of comparisons."""
    matched = sum(s["matched"] for s in songs)
    timing = [t for s in songs for t in s["timing"]]
    pitch = [p for s in songs for p in s["pitch"]]
    by_pos = {}
    for t in timing:
        by_pos.setdefault(t["pos"], []).append(t)
    struct = {}
    for s in songs:
        for ev in s["structure"]:
            struct[ev["type"]] = struct.get(ev["type"], 0) + 1
    kinds = {}
    for s in songs:
        for k in s["kinds"]:
            kinds[k["change"]] = kinds.get(k["change"], 0) + 1
    pitch_hist = {}
    for p in pitch:
        pitch_hist[p["delta"]] = pitch_hist.get(p["delta"], 0) + 1
    lines = dict(moved=sum(len(s["lines"]["moved"]) for s in songs),
                 removed=sum(len(s["lines"]["removed"]) for s in songs),
                 added=sum(len(s["lines"]["added"]) for s in songs),
                 auto_lines=sum(s["lines"]["auto_lines"] for s in songs),
                 edit_lines=sum(s["lines"]["edit_lines"] for s in songs))
    return dict(
        songs=len(songs), auto_notes=sum(s["auto_notes"] for s in songs),
        edit_notes=sum(s["edit_notes"] for s in songs), matched=matched,
        unchanged=sum(s["unchanged"] for s in songs),
        gap_changed=sum("GAP" in s["header"] for s in songs),
        bpm_changed=sum("BPM" in s["header"] for s in songs),
        gap_delta_ms=_stats([s["gap_delta_ms"] for s in songs if "GAP" in s["header"]]),
        global_shift_ms=_stats([s["global_shift_ms"] for s in songs]),
        timing=dict(moved=len(timing),
                    start_ms=_stats([t["start_ms"] for t in timing]),
                    end_ms=_stats([t["end_ms"] for t in timing]),
                    len_ms=_stats([t["len_ms"] for t in timing]),
                    resid_start_ms=_stats([t["resid_ms"] for t in timing]),
                    by_position={k: dict(n=len(v), start_ms=_stats([t["start_ms"] for t in v]),
                                         end_ms=_stats([t["end_ms"] for t in v]))
                                 for k, v in sorted(by_pos.items())}),
        pitch=dict(changed=len(pitch), octave=sum(p["octave"] for p in pitch),
                   delta=_stats([p["delta"] for p in pitch]),
                   histogram={str(k): v for k, v in sorted(pitch_hist.items())}),
        kinds=kinds, structure=struct, lines=lines,
        text_changed=sum(len(s["text"]) for s in songs))


def _pct(a, b):
    return f"{100 * a / b:.0f}%" if b else "-"


def patterns(agg):
    """The most common error patterns, biggest first, as (count, sentence)."""
    m = agg["matched"] or 1
    out = []
    t = agg["timing"]
    for pos, label in (("start", "line-start notes"), ("end", "line-end notes"),
                       ("mid", "mid-line notes"), ("single", "one-note lines")):
        g = t["by_position"].get(pos)
        if not g:
            continue
        s, e = g["start_ms"], g["end_ms"]
        bias = "later" if s["median"] > 0 else "earlier"
        out.append((g["n"], f"Timing of {label}: {g['n']} moved; start median {s['median']:+.0f} ms "
                            f"(edits put them {bias}: {s['later']} later / {s['earlier']} earlier, "
                            f"p90 |shift| {s['p90_abs']:.0f} ms), end median {e['median']:+.0f} ms"))
    if t["len_ms"].get("n"):
        L = t["len_ms"]
        out.append((L["later"] + L["earlier"],
                    f"Note lengths: {L['later']} made longer, {L['earlier']} shorter "
                    f"(median change {L['median']:+.0f} ms)"))
    p = agg["pitch"]
    if p["changed"]:
        out.append((p["octave"], f"Octave errors: {p['octave']} notes moved by whole octaves "
                                 f"({_pct(p['octave'], m)} of matched notes)"))
        other = p["changed"] - p["octave"]
        top = sorted(((v, k) for k, v in p["histogram"].items() if int(k) % 12), reverse=True)[:4]
        out.append((other, f"Pitch changes (not octaves): {other} notes "
                           f"({_pct(other, m)}); most common deltas: " +
                           ", ".join(f"{int(k):+d} st x{v}" for v, k in top)))
    for k, v in sorted(agg["kinds"].items(), key=lambda kv: -kv[1]):
        names = {":": "normal", "*": "golden", "F": "freestyle", "R": "rap", "G": "golden rap"}
        a, _, b = k.partition("->")
        out.append((v, f"Note type {names.get(a, a)} -> {names.get(b, b)}: {v} notes"))
    s = agg["structure"]
    for k, label in (("added", "notes added (generator missed them)"),
                     ("deleted", "notes deleted (generator invented them)"),
                     ("split", "notes split"), ("merge", "notes merged")):
        if s.get(k):
            out.append((s[k], f"{label[0].upper() + label[1:]}: {s[k]}"))
    L = agg["lines"]
    if L["moved"] or L["removed"] or L["added"]:
        out.append((L["moved"] + L["removed"] + L["added"],
                    f"Line breaks: {L['moved']} moved, {L['removed']} removed, {L['added']} added "
                    f"({L['auto_lines']} auto lines -> {L['edit_lines']} edited)"))
    if agg["text_changed"]:
        out.append((agg["text_changed"], f"Lyric text corrected on {agg['text_changed']} notes"))
    if agg["gap_changed"] or agg["bpm_changed"]:
        g = agg["gap_delta_ms"]
        out.append((agg["gap_changed"] + agg["bpm_changed"],
                    f"Header: GAP changed in {agg['gap_changed']} songs"
                    + (f" (median {g['median']:+.0f} ms)" if g.get("n") else "")
                    + f", BPM changed in {agg['bpm_changed']}"))
    return [(n, txt) for n, txt in sorted(out, key=lambda x: -x[0]) if n]


def worst(songs, n=WORST_N):
    """Biggest individual fixes, for looking at in the editor."""
    rows = []
    for s in songs:
        for t in s["timing"]:
            mag = max(abs(t["start_ms"]), abs(t["end_ms"]))
            rows.append(("timing", mag, s["song"], t["auto"]["at"],
                         f"'{t['auto']['text'].strip()}' ({t['pos']}) start {t['start_ms']:+d} ms, "
                         f"end {t['end_ms']:+d} ms"))
        for p in s["pitch"]:
            rows.append(("pitch", abs(p["delta"]) * 40, s["song"], p["auto"]["at"],
                         f"'{p['auto']['text'].strip()}' pitch {p['auto']['pitch']} -> "
                         f"{p['edit']['pitch']} ({p['delta']:+d} st"
                         + (", octave)" if p["octave"] else ")")))
        for ev in s["structure"]:
            txt = " ".join(x["text"].strip() for x in (ev["auto"] or ev["edit"]))
            rows.append(("structure", 300, s["song"], ev["at"],
                         f"{ev['type']}: '{txt}'" + (f" ({ev['note']})" if ev.get("note") else "")))
    rows.sort(key=lambda r: -r[1])
    by_kind = {}
    for r in rows:
        if len(by_kind.setdefault(r[0], [])) < n:
            by_kind[r[0]].append(dict(song=r[2], at=r[3], what=r[4]))
    return by_kind


# ================================================================== report ===
def build_report(root, references=True, log=lambda m: None, folders=None):
    scan = scan_library(root, references, log, folders)
    groups = {"edited": [s for s in scan["songs"] if s["source"] in ("edited", "history")
                         and s["edited"]],
              "reference": [s for s in scan["songs"] if s["source"] == "reference"]}
    meta_only = [s["song"] for s in scan["songs"]
                 if s["source"] in ("edited", "history") and not s["edited"]]
    rep = dict(report_version=REPORT_VERSION,
               created=_dt.datetime.now().isoformat(timespec="seconds"),
               library=os.path.abspath(root), folders=scan["folders"],
               header_only_edits=meta_only, errors=scan["errors"], groups={})
    for name, songs in groups.items():
        agg = aggregate(songs)
        rep["groups"][name] = dict(summary=agg, patterns=[t for _, t in patterns(agg)],
                                   worst=worst(songs), songs=songs)
    return rep


def to_markdown(rep):
    out = [f"# Generation accuracy report ({rep['created']})", "",
           f"Library: `{rep['library']}`, {rep['folders']} song folders.",
           "Edited = charts changed by hand after generation (snapshot vs now). "
           "Reference = hand-made `* Good.txt` / `*.txt.orig` charts vs the latest auto chart. "
           "Shifts are edited minus auto: positive = the person moved it later/higher.", ""]
    titles = {"edited": "Manual edits", "reference": "Reference charts"}
    for name, g in rep["groups"].items():
        s = g["summary"]
        out += [f"## {titles[name]}: {s['songs']} song(s)", ""]
        if not s["songs"]:
            out += ["Nothing to compare yet." + (
                " Generate songs, fix them in the UltraStar File Editor, then run this again."
                if name == "edited" else ""), ""]
            continue
        out += [f"- Notes: {s['auto_notes']} auto, {s['edit_notes']} after editing, "
                f"{s['matched']} matched, {_pct(s['unchanged'], s['matched'])} of matched "
                f"left untouched",
                f"- Whole-song offset (median start shift per song): "
                f"median {s['global_shift_ms'].get('median', 0):+.0f} ms", "",
                "### Most common error patterns", ""]
        out += [f"{i}. {t}" for i, t in enumerate(g["patterns"][:12], 1)] or ["(none)"]
        out += ["", "### Worst examples", ""]
        for kind, rows in g["worst"].items():
            out.append(f"**{kind}**")
            out += [f"- {r['song']} @ {r['at']}: {r['what']}" for r in rows[:8]]
            out.append("")
        out += ["### Per song", "", "| Song | Source | Notes auto/edit | Untouched | Timing | "
                "Pitch (oct) | Added/Del | Split/Merge | Lines moved | GAP Δ ms |",
                "|---|---|---|---|---|---|---|---|---|---|"]
        for x in g["songs"]:
            ty = {}
            for ev in x["structure"]:
                ty[ev["type"]] = ty.get(ev["type"], 0) + 1
            out.append(f"| {x['song']} | {x['source']} | {x['auto_notes']}/{x['edit_notes']} | "
                       f"{_pct(x['unchanged'], x['matched'])} | {len(x['timing'])} | "
                       f"{len(x['pitch'])} ({sum(p['octave'] for p in x['pitch'])}) | "
                       f"{ty.get('added', 0)}/{ty.get('deleted', 0)} | "
                       f"{ty.get('split', 0)}/{ty.get('merge', 0)} | "
                       f"{len(x['lines']['moved'])} | {x['gap_delta_ms']:+.0f} |")
        out.append("")
    if rep["header_only_edits"]:
        out += [f"Header-only changes (no note edits, ignored): "
                f"{', '.join(rep['header_only_edits'])}", ""]
    if rep["errors"]:
        out += ["Errors:", *[f"- {e['song']}: {e['error']}" for e in rep["errors"]], ""]
    out += ["Full details (every changed note with auto/edited values and times): "
            "`latest.json` in this folder."]
    return "\n".join(out) + "\n"


def write_report(root, out_dir=None, references=True, log=lambda m: None, folders=None):
    """Scan, then write latest.json / latest.md (+ dated copies).
    -> (markdown path, report dict)."""
    out_dir = out_dir or FEEDBACK_DIR
    rep = build_report(root, references, log, folders)
    md = to_markdown(rep)
    hist = os.path.join(out_dir, "reports")
    os.makedirs(hist, exist_ok=True)
    stamp = _stamp()
    for base in (os.path.join(out_dir, "latest"), os.path.join(hist, stamp)):
        with open(base + ".json", "w", encoding="utf-8") as f:
            json.dump(rep, f, indent=1, ensure_ascii=False)
        with open(base + ".md", "w", encoding="utf-8") as f:
            f.write(md)
    old = sorted(f for f in os.listdir(hist) if f.endswith(".json"))
    for f in old[:-KEEP_REPORTS]:
        for ext in (".json", ".md"):
            try:
                os.remove(os.path.join(hist, f[:-5] + ext))
            except OSError:
                pass
    return os.path.join(out_dir, "latest.md"), rep


def one_line(rep):
    e, r = rep["groups"]["edited"]["summary"], rep["groups"]["reference"]["summary"]
    return (f"{e['songs']} edited chart(s), {r['songs']} reference chart(s) compared "
            f"of {rep['folders']} songs")


def default_library():
    from . import settings
    from .core import DEFAULT_OUT
    return settings.get("library") or DEFAULT_OUT


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(description="Report what was fixed by hand in generated charts")
    ap.add_argument("library", nargs="?", default=None)
    ap.add_argument("--out", default=FEEDBACK_DIR, help=f"report folder (default {FEEDBACK_DIR})")
    ap.add_argument("--no-reference", action="store_true",
                    help="skip the validated '* Good.txt' charts")
    a = ap.parse_args(argv)
    root = a.library or default_library()
    md, rep = write_report(root, a.out, not a.no_reference, log=print)
    print(f"{one_line(rep)}\nReport: {md}")
    return md


if __name__ == "__main__":
    main(sys.argv[1:])
