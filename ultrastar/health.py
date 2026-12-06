"""Library health check: problems in song folders that UltraStar would trip
over (or that make a song sing badly), each with a severity and, where it is
safe, a fix.

    problems = check_song(entry)            # [Problem]
    report = check_library(entries)         # {folder: [Problem]} (+ duplicates)
    fix(problem)                            # -> text of what was done

Severities: "error" (the song won't load or play right), "warning" (it plays
but something is off), "info" (worth knowing, e.g. no preview start).
A file that is mostly blank on disk (zero bytes where the data should be,
what an interrupted copy or a failing drive leaves) is an error that names
the file (Problem.damaged: "mp3", "video" or "cover"), found by reading a
few blocks of it (looks_blank).
Fixable: missing #PREVIEWSTART/#MEDLEY tags (the first chorus), a chart that
isn't UTF-8 (rewritten as UTF-8 with #ENCODING dropped), notes out of order.
Every fix backs the chart up first (backups.py).  No Tk."""
import os
import re
from dataclasses import dataclass

SEVERITY_ORDER = {"error": 0, "warning": 1, "info": 2}
LOW_CONFIDENCE = 65


@dataclass
class Problem:
    folder: str
    severity: str
    text: str
    fix: str = ""          # "", "preview", "utf8", "sort"
    chart: str = ""
    damaged: str = ""      # "mp3" / "video" / "cover": that file is blank on disk

    @property
    def name(self):
        return os.path.basename(self.folder)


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


def _chart_problems(e, add):
    try:
        with open(e.chart, "rb") as f:
            raw = f.read()
    except OSError as err:
        add("error", f"can't read the UltraStar file: {err}")
        return
    text, utf8 = _decode(raw)
    hdr, notes, has_end, bad_lines = {}, [], False, 0
    sections = [[]]               # a duet's P1 and P2 each start again at beat 0
    for ln in text.splitlines():
        s = ln.rstrip("\r")
        if s.startswith("#"):
            k, _, v = s[1:].partition(":")
            hdr.setdefault(k.strip().upper(), v.strip())
        elif len(s) > 2 and s[0] in ":*FRG" and s[1] == " ":
            p = s.split(" ", 4)
            try:
                notes.append((int(p[1]), int(p[2]), int(p[3])))
                sections[-1].append(notes[-1])
            except (ValueError, IndexError):
                bad_lines += 1
        elif s.strip() in ("P1", "P2", "P3"):
            sections.append([])
        elif s.strip() == "E":
            has_end = True
            break
    if not utf8:
        add("warning", "the UltraStar file isn't UTF-8 (accents may show wrong)", "utf8")
    try:
        bpm = float(hdr.get("BPM", "").replace(",", "."))
        if bpm <= 0:
            raise ValueError
    except ValueError:
        add("error", f"#BPM is missing or not a number ({hdr.get('BPM', '')!r})")
        bpm = None
    try:
        gap = float((hdr.get("GAP") or "0").replace(",", "."))
    except ValueError:
        add("error", f"#GAP is not a number ({hdr.get('GAP')!r})")
        gap = 0.0
    if not notes:
        add("error", "the UltraStar file has no notes")
        return
    if bad_lines:
        add("warning", f"{bad_lines} note line(s) can't be read")
    if not has_end:
        add("warning", "no 'E' line at the end of the notes")
    pairs = [(x, y) for sec in sections for x, y in zip(sec, sec[1:])]
    if any(b < a for (a, _, _), (b, _, _) in pairs):
        # the sort fix saves through ChartDoc, which would drop the unreadable
        # lines: offered only when every note line can be read
        add("warning", "notes are out of order" + (
            " (fix the unreadable note lines first)" if bad_lines else ""),
            "" if bad_lines else "sort")
    else:
        overlaps = sum(1 for (a, la, _), (b, _, _) in pairs if b < a + la)
        if overlaps:
            add("warning", f"{overlaps} note(s) overlap the next one")
    if any(l <= 0 for _, l, _ in notes):
        add("warning", "notes with no length")
    duet = re.search(r"(?m)^P[12]\s*$", text)
    if "RELATIVE" not in hdr and not duet and not (
            hdr.get("PREVIEWSTART") or hdr.get("MEDLEYSTARTBEAT")):
        add("info", "no #PREVIEWSTART / medley (song menu preview starts at the beginning)",
            "preview")
    from .library import FILE_TAGS          # every tag that names a file (incl. #AUDIO...)
    for k in FILE_TAGS:
        v = hdr.get(k)
        if v and not os.path.isfile(os.path.join(e.folder, v)):
            add("error" if k in ("MP3", "AUDIO") else "warning",
                f"#{k} names {v}, which isn't there")
    if bpm and e.mp3 and hdr.get("RELATIVE", "").lower() not in ("yes", "true", "1"):
        length = audio_length(e.mp3)
        end = gap / 1000 + max(a + l for a, l, _ in notes) * 15 / bpm
        if length and end > length + 1:
            add("error", f"notes run to {end:.0f} s but the music is only {length:.0f} s long")


def check_song(e):
    """Problems of one library.SongEntry."""
    out = []

    def add(sev, text, fix=""):
        out.append(Problem(e.folder, sev, text, fix, e.chart))
    from .library import DISK_DAMAGE
    damaged = damaged_files(e)
    for k in damaged:
        out.append(Problem(e.folder, "error", f"the {DAMAGE_WHAT[k]} file is damaged: most "
                           "of it is blank on disk" + (" (Repair downloads it again)"
                                                       if k != "cover" else
                                                       " (Find Cover gets a new one)"),
                           "", e.chart, k))
    if e.issue and not (damaged and e.issue.startswith(("damaged mp3", DISK_DAMAGE))):
        add("error", f"known issue: {e.issue}")
    if not e.mp3:
        add("error", "no music file")
    if not e.chart:
        add("error" if e.mp3 else "warning", "no UltraStar file")
    else:
        _chart_problems(e, add)
        if e.confidence is not None and e.confidence < LOW_CONFIDENCE \
                and "edited since" not in e.confidence_note:
            add("info", f"low confidence ({e.confidence}) and never edited: worth a look in "
                        "the UltraStar File Editor")
    try:
        left = [f for f in os.listdir(e.folder) if f.endswith((".tmp", ".restore", ".part"))]
    except OSError:
        left = []
    if left:
        add("info", f"leftover file(s) from an interrupted save: {', '.join(left[:3])}")
    return out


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
                out.append(Problem(x.folder, "info", f"maybe in the library twice: {names}",
                                   "", x.chart))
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


def summary(report):
    """'12 songs with problems: 3 errors, 9 warnings, 20 notes'."""
    ps = [p for v in report.values() for p in v]
    if not ps:
        return "No problems found"
    n = {s: sum(p.severity == s for p in ps) for s in SEVERITY_ORDER}
    return (f"{len(report)} song(s) with problems: {n['error']} error(s), "
            f"{n['warning']} warning(s), {n['info']} note(s)")


def fix(p):
    """Apply a problem's fix.  -> what was done (text); raises on failure."""
    from . import library
    from .backups import make_backup
    if p.fix == "preview":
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
        doc.save()
        return "notes put in order"
    raise ValueError("no automatic fix for this")
