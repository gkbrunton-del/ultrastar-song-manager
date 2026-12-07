"""Library health check: problems in song folders that UltraStar would trip
over (or that make a song sing badly), each with a severity and, where it is
safe, a fix.

    problems = check_song(entry)            # [Problem]
    report = check_library(entries)         # {folder: [Problem]} (+ duplicates)
    fix(problem, reason)                    # -> text of what was done
    undo_run(reason, folders)               # put back every chart a run changed

Severities: "error" (the song won't load or play right), "warning" (it plays
but something is off), "info" (worth knowing, e.g. no preview start).
A file that is mostly blank on disk (zero bytes where the data should be,
what an interrupted copy or a failing drive leaves) is an error that names
the file (Problem.damaged: "mp3", "video" or "cover"), found by reading a
few blocks of it (looks_blank).

Every Problem has a stable `key` (KEYS; the Inventory's health= filter finds
one kind by it) and a fix kind (Problem.kind):
  "auto"      fixed in place by fix(): preview/medley tags, UTF-8, note order,
              overlapping or zero-length notes, a missing E line, a #GAP with
              text in it, a file tag naming a missing file that another file in
              the folder can stand in for, old leftover temp files (Recycle Bin)
  "restore"   fix() puts back a backup (a #BPM that doesn't parse, a chart that
              can't be read)
  "repair" / "cover" / "generate"
              done by the app's queues (Song Downloads repair of Problem.need,
              Find Covers, the Generator), not here
  ""          only marked: needs a person
Chart fixes change only the lines they fix (the rest stays byte for byte),
never move a note's start, pitch or lyric, and leave charts with unreadable
note lines, #RELATIVE or P3 alone.  Each one backs the chart up first, with
the run's reason (run_reason), so undo_run can put a whole run back;
no backup, no change.  No Tk."""
import datetime as _dt
import os
import re
import time
from collections import Counter
from dataclasses import dataclass

SEVERITY_ORDER = {"error": 0, "warning": 1, "info": 2}
LOW_CONFIDENCE = 65
LEFTOVER_EXT = (".tmp", ".restore", ".part")
LEFTOVER_AGE_S = 3600          # younger leftovers may belong to a save in progress
SHORT_MP3_S = 5                # mp3 this much shorter than the video: a cut-off download

# fix() names that change a song in place (the Fix button); "restore" puts a backup back
AUTO_FIXES = ("preview", "utf8", "sort", "overlap", "zerolen", "noend", "gap", "tag",
              "leftover")
FIX_LABELS = {"auto": "Auto", "repair": "Repair", "cover": "Find Cover",
              "generate": "Generate", "restore": "Restore", "": ""}
KEYS = ("overlap", "zerolen", "noend", "gap", "bpm", "tag_mp3", "tag_cover", "tag_video",
        "tag_background", "tag_audio", "leftover", "damaged_mp3", "damaged_video",
        "damaged_cover", "issue", "nomusic", "nochart", "nonotes", "pastend", "unreadable",
        "badlines", "lowconf", "duplicate", "utf8", "sort", "preview")


@dataclass
class Problem:
    folder: str
    severity: str
    text: str
    fix: str = ""          # in-place fix for fix(): AUTO_FIXES or "restore"
    chart: str = ""
    damaged: str = ""      # "mp3" / "video" / "cover": that file is blank on disk
    key: str = ""          # what kind of problem (KEYS)
    queue: str = ""        # "repair" / "cover" / "generate": an app queue does it
    need: tuple = ()       # repair: what to download again, ("mp3",) / ("video",)
    arg: str = ""          # the "tag" fix: which header tag

    @property
    def name(self):
        return os.path.basename(self.folder)

    @property
    def kind(self):
        """"auto", "restore", "repair", "cover", "generate" or "" (mark only)."""
        if self.fix == "restore":
            return "restore"
        if self.fix:
            return "auto"
        return self.queue

    @property
    def label(self):
        return FIX_LABELS[self.kind]


def run_reason(now=None):
    """The backup reason every fix of one run shares (undo_run finds them by it)."""
    return "Health fix " + (now or _dt.datetime.now()).strftime("%Y-%m-%d %H:%M")


def _decode(raw):
    """-> (text, is UTF-8) (fileio.decode_chart)."""
    from .fileio import decode_chart
    text, enc = decode_chart(raw)
    return text, enc == "utf-8"


BLOCK = 4096
SAMPLES = 12


def looks_blank(path, samples=SAMPLES):
    """True when a file is mostly blank: whole 4 KB blocks of zero bytes where
    its data should be (an interrupted copy, a failing drive or memory card).
    Every decoder gives up on such a file after its first seconds; no
    software can get the music back.  Reads `samples` blocks spread over the
    file (a small file whole), so a whole library is checked quickly.  A
    third of them blank is damage: a healthy mp3, video or picture has
    hardly any (a tag's padding at the start, at most)."""
    try:
        size = os.path.getsize(path)
        with open(path, "rb") as f:
            if size <= BLOCK * samples:
                data = f.read()
                blocks = [data[i:i + BLOCK] for i in range(0, len(data), BLOCK)]
                blocks = [b for b in blocks if len(b) == BLOCK]
            else:
                blocks = []
                for i in range(samples):
                    f.seek(int(size * (i + 0.5) / samples) // BLOCK * BLOCK)
                    blocks.append(f.read(BLOCK))
    except OSError:
        return False
    if not blocks:
        return False
    blank = sum(1 for b in blocks if not b.strip(b"\0"))
    return blank * 3 >= len(blocks)


def damaged_files(e):
    """[kind] of a SongEntry's files that are blank on disk."""
    return [k for k in ("mp3", "video", "cover") if getattr(e, k) and looks_blank(getattr(e, k))]


DAMAGE_WHAT = {"mp3": "music (mp3)", "video": "video", "cover": "cover picture"}


def audio_length(path):
    try:
        import mutagen
        f = mutagen.File(path)
        return float(f.info.length) if f is not None and f.info else None
    except Exception:
        return None


def video_length(path):
    """Seconds of a video (its sound's length when mutagen can read it, else
    OpenCV's frame count), None when unknown."""
    got = audio_length(path)
    if got:
        return got
    try:
        import cv2
        cap = cv2.VideoCapture(path)
        try:
            fps, frames = cap.get(cv2.CAP_PROP_FPS), cap.get(cv2.CAP_PROP_FRAME_COUNT)
        finally:
            cap.release()
        return frames / fps if fps and frames else None
    except Exception:
        return None


# ------------------------------------------------------------ chart text ---
def overlap_pairs(part):
    """part: one singer's notes in order, each (start beat, length, ...).
    -> [(note, next note)] where the next starts before the note ends: the
    overlap rule the Health Check reports and fixes and the Chart Editor
    outlines (note_flags)."""
    return [(x, y) for x, y in zip(part, part[1:]) if y[0] < x[0] + x[1]]


def note_flags(notes):
    """notes: dicts with "beat", "length", "id" and "singer" (ChartDoc.notes).
    -> {id: "overlap" | "zerolen"} for the notes the Health Check would
    report: both notes of an overlapping pair, notes with no length."""
    out = {}
    parts = {}
    for n in notes:
        parts.setdefault(n.get("singer", 0), []).append((n["beat"], n["length"], n["id"]))
    for part in parts.values():
        for x, y in overlap_pairs(part):
            out[x[2]] = out[y[2]] = "overlap"
        for b, l, nid in part:
            if l <= 0:
                out[nid] = "zerolen"
    return out


class _Chart:
    """A chart's lines (ends kept, so "".join(lines) is the text again) and
    what the check needs from them; note = (start, length, pitch, line index)."""

    def __init__(self, text):
        self.lines = text.splitlines(keepends=True)
        self.hdr, self.hdr_at = {}, {}
        self.notes, self.sections = [], [[]]   # a duet's P1 and P2 each start again at 0
        self.end_at = self.last_note = None
        self.bad, self.p3 = 0, False
        for i, ln in enumerate(self.lines):
            s = ln.rstrip("\r\n")
            if s.startswith("#"):
                k, _, v = s[1:].partition(":")
                k = k.strip().upper()
                if k not in self.hdr:
                    self.hdr[k], self.hdr_at[k] = v.strip(), i
            elif len(s) > 2 and s[0] in ":*FRG" and s[1] == " ":
                p = s.split(" ", 4)
                try:
                    n = (int(p[1]), int(p[2]), int(p[3]), i)
                except (ValueError, IndexError):
                    self.bad += 1
                    continue
                self.notes.append(n)
                self.sections[-1].append(n)
                self.last_note = i
            elif s.strip() in ("P1", "P2", "P3"):
                self.sections.append([])
                self.p3 = self.p3 or s.strip() == "P3"
            elif s.strip() == "E":
                self.end_at = i
                break
        self.relative = self.hdr.get("RELATIVE", "").lower() in ("yes", "true", "1")

    def pairs(self):
        return [(x, y) for sec in self.sections for x, y in zip(sec, sec[1:])]

    def in_order(self):
        return not any(b[0] < a[0] for a, b in self.pairs())

    def why_not_editable(self):
        """Why the notes mustn't be changed here ("" = they may)."""
        if self.bad:
            return f"{self.bad} note line(s) can't be read: fix them first"
        if self.relative:
            return "#RELATIVE charts are left alone"
        if self.p3:
            return "charts with P3 (both singers) are left alone"
        return ""

    def overlaps(self):
        """-> (pairs that can be fixed by shortening, pairs starting on the same beat)."""
        over = [p for sec in self.sections for p in overlap_pairs(sec)]
        return [(x, y) for x, y in over if y[0] > x[0]], [(x, y) for x, y in over
                                                          if y[0] == x[0]]

    def zero_fixable(self):
        """Notes with no length whose beat no other note of their part shares."""
        out = []
        for sec in self.sections:
            starts = Counter(n[0] for n in sec)
            out += [n for n in sec if n[1] <= 0 and starts[n[0]] == 1]
        return out

    def set_len(self, i, length):
        """Change only the length field of note line i."""
        ln = self.lines[i]
        body = ln.rstrip("\r\n")
        p = body.split(" ", 4)
        p[2] = str(length)
        self.lines[i] = " ".join(p) + ln[len(body):]

    def set_tag(self, key, value):
        """Change a header tag's value (its own spelling kept); None removes it."""
        i = self.hdr_at[key]
        if value is None:
            del self.lines[i]
            return
        ln = self.lines[i]
        body = ln.rstrip("\r\n")
        self.lines[i] = body[:body.index(":") + 1] + value + ln[len(body):]

    def eol(self):
        for ln in self.lines:
            if ln.endswith("\r\n"):
                return "\r\n"
            if ln.endswith("\n"):
                return "\n"
        return "\n"


def _parse_bpm(v):
    try:
        bpm = float((v or "").replace(",", "."))
    except ValueError:
        return None
    return bpm if bpm > 0 else None


def _gap_number(v):
    """The number in a #GAP like "1200 ms" or "1200,5" ("1200.5"), or None."""
    m = re.search(r"-?\d+(?:[.,]\d+)?", v or "")
    return m.group().replace(",", ".") if m else None


def _folder_files(folder):
    try:
        return sorted(f for f in os.listdir(folder) if os.path.isfile(os.path.join(folder, f)))
    except OSError:
        return []


def repoint(folder, tag):
    """For a file tag whose file is missing: -> ("set", file name) when a file
    in the folder can stand in, ("remove", None) for a #BACKGROUND with none,
    (None, None) when nothing can be done here."""
    from .library import AUDIO_EXT
    from .metadata import IMAGE_EXT, VIDEO_EXT
    files = _folder_files(folder)
    stem = os.path.basename(os.path.normpath(folder)).lower()

    def best(found):
        for f in found:
            if os.path.splitext(f)[0].lower() in (stem, stem + " [co]"):
                return f
        return found[0] if found else None
    images = [f for f in files if f.lower().endswith(IMAGE_EXT)]
    if tag == "BACKGROUND":
        bg = [f for f in images if "[bg]" in f.lower()]
        return ("set", bg[0]) if bg else ("remove", None)
    if tag == "COVER":
        got = best([f for f in images if "[bg]" not in f.lower()])
    elif tag == "VIDEO":
        got = best([f for f in files if f.lower().endswith(VIDEO_EXT)])
    else:                              # MP3, AUDIO, VOCALS, INSTRUMENTAL: no guessing
        audio = [f for f in files if f.lower().endswith(AUDIO_EXT)]
        got = audio[0] if len(audio) == 1 else None
    return ("set", got) if got else (None, None)


def _bpm_backup(chart):
    """Newest backup of a chart whose #BPM is a number, or None."""
    from .backups import list_backups
    from .chart import read_header
    for b in list_backups(chart):
        try:
            if _parse_bpm(read_header(b["file"]).get("BPM")):
                return b["file"]
        except Exception:
            continue
    return None


def _newest_backup(chart):
    from .backups import list_backups
    got = list_backups(chart)
    return got[0]["file"] if got else None


# ------------------------------------------------------------- the check ---
def _chart_problems(e, add, mp3_ok):
    try:
        with open(e.chart, "rb") as f:
            raw = f.read()
    except OSError as err:
        add("error", f"can't read the UltraStar file: {err}", "unreadable",
            fix="restore" if _newest_backup(e.chart) else "")
        return
    text, utf8 = _decode(raw)
    c = _Chart(text)
    hdr, notes = c.hdr, c.notes
    if not utf8:
        add("warning", "the UltraStar file isn't UTF-8 (accents may show wrong)", "utf8",
            fix="utf8")
    bpm = _parse_bpm(hdr.get("BPM"))
    if bpm is None:
        add("error", f"#BPM is missing or not a number ({hdr.get('BPM', '')!r})", "bpm",
            fix="restore" if _bpm_backup(e.chart) else "",
            queue="" if _bpm_backup(e.chart) or not mp3_ok else "generate")
    try:
        gap = float((hdr.get("GAP") or "0").replace(",", "."))
    except ValueError:
        add("error", f"#GAP is not a number ({hdr.get('GAP')!r})", "gap",
            fix="gap" if _gap_number(hdr.get("GAP")) else "")
        gap = 0.0
    if not notes:
        add("error", "the UltraStar file has no notes", "nonotes",
            queue="generate" if mp3_ok else "")
        return
    locked = c.why_not_editable()
    if c.bad:
        add("warning", f"{c.bad} note line(s) can't be read", "badlines")
    if c.end_at is None:
        add("warning", "no 'E' line at the end of the notes", "noend", fix="noend")
    if not c.in_order():
        # the sort fix saves through ChartDoc, which would drop the unreadable
        # lines: offered only when every note line can be read
        add("warning", "notes are out of order" + (
            " (fix the unreadable note lines first)" if c.bad else ""), "sort",
            fix="" if c.bad else "sort")
    else:
        can, same = c.overlaps()
        if can or same:
            add("warning", f"{len(can) + len(same)} note(s) overlap the next one" + (
                f" ({len(same)} start on the same beat as the next: fix those by hand)"
                if same else ""), "overlap", fix="overlap" if can and not locked else "")
    if any(n[1] <= 0 for n in notes):
        add("warning", "notes with no length", "zerolen",
            fix="zerolen" if c.zero_fixable() and not locked else "")
    duet = re.search(r"(?m)^P[12]\s*$", text)
    if "RELATIVE" not in hdr and not duet and not (
            hdr.get("PREVIEWSTART") or hdr.get("MEDLEYSTARTBEAT")):
        add("info", "no #PREVIEWSTART / medley (song menu preview starts at the beginning)",
            "preview", fix="preview")
    from .library import FILE_TAGS          # every tag that names a file (incl. #AUDIO...)
    for k in FILE_TAGS:
        v = hdr.get(k)
        if v and not os.path.isfile(os.path.join(e.folder, v)):
            key = "tag_" + (k.lower() if k in ("MP3", "COVER", "VIDEO", "BACKGROUND")
                            else "audio")
            how, _ = repoint(e.folder, k)
            queue, need = "", ()
            if not how and k == "COVER":
                queue = "cover"
            elif not how and k in ("VIDEO", "MP3"):
                queue, need = "repair", (k.lower(),)
            add("error" if k in ("MP3", "AUDIO") else "warning",
                f"#{k} names {v}, which isn't there", key,
                fix="tag" if how else "", queue=queue, need=need, arg=k)
    if bpm and e.mp3 and not c.relative:
        length = audio_length(e.mp3)
        end = gap / 1000 + max(a + l for a, l, _, _ in notes) * 15 / bpm
        if length and end > length + 1:
            vlen = video_length(e.video) if e.video else None
            cut = bool(vlen and length + SHORT_MP3_S < vlen)
            add("error", f"notes run to {end:.0f} s but the music is only {length:.0f} s long"
                + (f" (the video runs {vlen:.0f} s: the music download was cut off)"
                   if cut else ""), "pastend",
                queue="repair" if cut else "", need=("mp3",) if cut else ())


def _old_leftovers(folder, files, now=None):
    now = now or time.time()
    out = []
    for f in files:
        try:
            if now - os.path.getmtime(os.path.join(folder, f)) > LEFTOVER_AGE_S:
                out.append(f)
        except OSError:
            pass
    return out


def check_song(e):
    """Problems of one library.SongEntry."""
    from .library import DISK_DAMAGE, issue_kinds
    out = []

    def add(sev, text, key, fix="", queue="", need=(), arg=""):
        out.append(Problem(e.folder, sev, text, fix, e.chart, key=key, queue=queue,
                           need=tuple(need), arg=arg))
    damaged = damaged_files(e)
    for k in damaged:
        out.append(Problem(e.folder, "error", f"the {DAMAGE_WHAT[k]} file is damaged: most "
                           "of it is blank on disk" + (" (Repair downloads it again)"
                                                       if k != "cover" else
                                                       " (Find Cover gets a new one)"),
                           "", e.chart, k, key="damaged_" + k,
                           queue="cover" if k == "cover" else "repair",
                           need=() if k == "cover" else (k,)))
    kinds = issue_kinds(e.issue)
    if e.issue and not (damaged and e.issue.startswith(("damaged mp3", DISK_DAMAGE))):
        need = [k for k in ("mp3", "video") if k in kinds]
        add("error", f"known issue: {e.issue}", "issue",
            queue="repair" if need else ("cover" if "cover" in kinds else ""), need=need)
    mp3_ok = bool(e.mp3) and "mp3" not in damaged and "mp3" not in kinds
    if not e.mp3:
        add("error", "no music file", "nomusic", queue="repair", need=("mp3",))
    if not e.chart:
        add("error" if e.mp3 else "warning", "no UltraStar file", "nochart",
            queue="generate" if mp3_ok else "")
    else:
        _chart_problems(e, add, mp3_ok)
        if e.confidence is not None and e.confidence < LOW_CONFIDENCE \
                and "edited since" not in e.confidence_note:
            add("info", f"low confidence ({e.confidence}) and never edited: worth a look in "
                        "the UltraStar File Editor", "lowconf")
    try:
        left = sorted(f for f in os.listdir(e.folder) if f.endswith(LEFTOVER_EXT))
    except OSError:
        left = []
    if left:
        old = len(_old_leftovers(e.folder, left)) == len(left)
        add("info", f"leftover file(s) from an interrupted save: {', '.join(left[:3])}"
            + ("" if old else " (less than an hour old: maybe still in use)"), "leftover",
            fix="leftover" if old else "")
    return out


def _dup_detail(group):
    """Which copy has what: '(video: A; cover: A, B; highest confidence: B 80)'."""
    parts = []
    for what in ("video", "cover"):
        have = [x.name for x in group if getattr(x, what)]
        if 0 < len(have) < len(group):
            parts.append(f"{what}: {', '.join(have)}")
    scored = [(x.confidence, x.name) for x in group if x.confidence is not None]
    if scored:
        conf, name = max(scored)
        parts.append(f"highest confidence: {name} {conf}")
    return f" ({'; '.join(parts)})" if parts else ""


def duplicates(entries):
    """Songs that are in the library twice (tidied names, songmatch)."""
    from .songmatch import norm_artist, norm_title
    seen = {}
    for e in entries:
        key = (norm_artist(e.artist), norm_title(e.title))
        if all(key):
            seen.setdefault(key, []).append(e)
    out = []
    for group in seen.values():
        if len(group) > 1:
            names = ", ".join(x.name for x in group)
            for x in group:
                out.append(Problem(x.folder, "info", f"maybe in the library twice: {names}"
                                   + _dup_detail(group), "", x.chart, key="duplicate"))
    return out


def check_library(entries, progress=None):
    """{folder: [Problem]} for songs with problems, worst first in each."""
    from concurrent.futures import ThreadPoolExecutor
    report = {}
    # mostly waiting on the disk (chart text, mp3 headers): a few threads at once
    with ThreadPoolExecutor(max_workers=8) as pool:
        for i, (e, ps) in enumerate(zip(entries, pool.map(check_song, entries))):
            if progress and i % 25 == 0:
                progress(i, len(entries))
            if ps:
                report[e.folder] = ps
    for p in duplicates(entries):
        report.setdefault(p.folder, []).append(p)
    for ps in report.values():
        ps.sort(key=lambda p: SEVERITY_ORDER[p.severity])
    return report


def recheck(report, folders):
    """Check these song folders again (after fixes) and put the result in
    report; the library-wide "in the library twice" notes are kept."""
    from . import library
    for folder in folders:
        dups = [p for p in report.get(folder, []) if p.key == "duplicate"]
        ps = check_song(library.read_song(folder)) if os.path.isdir(folder) else []
        ps = sorted(ps + dups, key=lambda p: SEVERITY_ORDER[p.severity])
        if ps:
            report[folder] = ps
        else:
            report.pop(folder, None)
    return report


def summary(report):
    """'12 songs with problems: 3 errors, 9 warnings, 20 notes'."""
    ps = [p for v in report.values() for p in v]
    if not ps:
        return "No problems found"
    n = {s: sum(p.severity == s for p in ps) for s in SEVERITY_ORDER}
    return (f"{len(report)} song(s) with problems: {n['error']} error(s), "
            f"{n['warning']} warning(s), {n['info']} note(s)")


# --------------------------------------------------------------- fixing ---
def _backup(chart, reason):
    """Back the chart up once per run (the run's first backup is what
    undo_run puts back).  Raises backups.BackupFailed: then don't write."""
    from .backups import list_backups, make_backup
    if any(b.get("reason") == reason for b in list_backups(chart)):
        return None
    return make_backup(chart, reason, force=True)


def _edit_chart(chart, change, reason):
    """Read the chart, let change(_Chart) edit its lines (-> text of what was
    done), back up and write it in one step.  Encoding, BOM, line ends and
    every line change() didn't touch stay exactly as they were."""
    from .fileio import atomic_write, decode_chart, encode_chart
    with open(chart, "rb") as f:
        raw = f.read()
    text, enc = decode_chart(raw)
    c = _Chart(text)
    did = change(c)
    new = "".join(c.lines)
    if new == text:
        return did or "nothing to change"
    bom = b"\xef\xbb\xbf" if raw.startswith(b"\xef\xbb\xbf") else b""
    _backup(chart, reason)
    atomic_write(chart, bom + encode_chart(new, enc))
    return did


def _fix_overlap(c):
    if c.why_not_editable():
        raise ValueError(c.why_not_editable())
    if not c.in_order():
        raise ValueError("notes are out of order: put them in order first")
    can, same = c.overlaps()
    if not can:
        raise ValueError("no overlap that shortening can fix (notes on the same beat "
                         "are left for you)")
    for x, y in can:
        c.set_len(x[3], y[0] - x[0])
    return f"shortened {len(can)} note(s) to end where the next starts" + (
        f"; {len(same)} on the same beat left for you" if same else "")


def _fix_zerolen(c):
    if c.why_not_editable():
        raise ValueError(c.why_not_editable())
    todo = c.zero_fixable()
    if not todo:
        raise ValueError("every note with no length shares its beat with another note")
    for n in todo:
        c.set_len(n[3], 1)
    return f"gave {len(todo)} note(s) a length of 1 beat"


def _fix_noend(c):
    if c.end_at is not None:
        return "already has an E line"
    if c.last_note is None:
        raise ValueError("the chart has no notes")
    i = c.last_note
    eol = c.eol()
    if not c.lines[i].endswith(("\n", "\r")):
        c.lines[i] += eol
    c.lines.insert(i + 1, "E" + eol)
    return "added the E line after the last note"


def _fix_gap(c):
    v = c.hdr.get("GAP")
    try:
        float((v or "0").replace(",", "."))
        return "#GAP is already a number"
    except ValueError:
        pass
    num = _gap_number(v)
    if num is None:
        raise ValueError(f"no number in #GAP ({v!r})")
    c.set_tag("GAP", num)
    return f"#GAP set to {num}"


def _fix_tag(c, folder, tag):
    v = c.hdr.get(tag)
    if not v or os.path.isfile(os.path.join(folder, v)):
        return f"#{tag} is fine now"
    how, name = repoint(folder, tag)
    if how is None:
        raise ValueError(f"no file in the folder can stand in for #{tag}")
    c.set_tag(tag, name)
    return f"#{tag} now names {name}" if name else f"removed #{tag} (no such file)"


def _fix_leftovers(folder):
    from . import library
    left = [f for f in _folder_files(folder) if f.endswith(LEFTOVER_EXT)]
    old = _old_leftovers(folder, left)
    if not old:
        raise ValueError("the leftover files are less than an hour old (maybe in use)")
    for f in old:
        library.send_to_trash(os.path.join(folder, f))
    return f"sent {len(old)} leftover file(s) to the Recycle Bin"


def _fix_restore(p, reason):
    from . import backups
    src = _bpm_backup(p.chart) if p.key == "bpm" else _newest_backup(p.chart)
    if not src:
        raise ValueError("no backup to restore")
    _backup(p.chart, reason)
    backups.restore(src, p.chart)
    return "restored the backup " + os.path.basename(src)


def fix(p, reason=None):
    """Apply a problem's in-place fix (p.fix).  Every chart change backs the
    chart up first with `reason` (default: this minute's run_reason).
    -> what was done (text); raises on failure (the chart is then unchanged)."""
    from . import library
    from .backups import make_backup
    reason = reason or run_reason()
    if p.fix in ("overlap", "zerolen", "noend", "gap", "tag"):
        change = {"overlap": _fix_overlap, "zerolen": _fix_zerolen, "noend": _fix_noend,
                  "gap": _fix_gap,
                  "tag": lambda c: _fix_tag(c, p.folder, p.arg)}[p.fix]
        return _edit_chart(p.chart, change, reason)
    if p.fix == "leftover":
        return _fix_leftovers(p.folder)
    if p.fix == "restore":
        return _fix_restore(p, reason)
    if p.fix == "preview":
        _backup(p.chart, reason)
        got = library.add_preview_medley(p.chart)
        if not got:
            return "nothing to add"
        return "added " + ", ".join(f"#{k}" for k in got)
    if p.fix == "utf8":
        with open(p.chart, "rb") as f:
            text, utf8 = _decode(f.read())
        if utf8:
            return "already UTF-8"
        lines = [ln for ln in text.splitlines() if not ln.upper().startswith("#ENCODING:")]
        _backup(p.chart, reason)
        make_backup(p.chart, "before converting to UTF-8")    # raises: no change
        from .fileio import c1_count, write_text
        text = "\n".join(lines) + "\n"
        write_text(p.chart, text)
        odd = c1_count(text)
        # CP1252's undefined bytes have no letter to become: kept as the
        # control characters Windows reads them as, and said so
        return "rewritten as UTF-8" + (
            f" ({odd} byte(s) with no CP1252 meaning kept as control characters; "
            "the copy in Backups... has the original)" if odd else "")
    if p.fix == "sort":
        from .chartdoc import ChartDoc
        doc = ChartDoc(p.chart)                  # sorts the notes on load
        if doc.read_only:
            raise ValueError(doc.read_only)
        _backup(p.chart, reason)
        doc.save()
        return "notes put in order"
    raise ValueError("no automatic fix for this")


def undo_run(reason, folders):
    """Put back every chart in these song folders that a fix run backed up
    with `reason` (its first copy of that run: the chart as it was before).
    The chart as it is now is backed up first (backups.restore).
    -> (charts restored, ["name: error"]).  Leftover files sent to the
    Recycle Bin are not brought back here."""
    from . import backups
    done, failed = [], []
    for folder in folders:
        for fn in _folder_files(folder):
            if not fn.lower().endswith(".txt"):
                continue
            chart = os.path.join(folder, fn)
            mine = [b for b in backups.list_backups(chart) if b.get("reason") == reason]
            if not mine:
                continue
            first = min(mine, key=lambda b: b["time"])
            try:
                backups.restore(first["file"], chart)
                done.append(chart)
            except Exception as err:          # noqa: BLE001 - listed for the user
                failed.append(f"{fn}: {err}")
    return done, failed
