"""The song library: a folder of "Artist - Title" song folders.

Scans it into rows for the Inventory tab (what each folder has: chart, mp3,
video, cover), and does the folder-level edits: rename a song (folder, files
and chart header), set a header tag, and send a folder to the Recycle Bin.
No Tk here, so it is easy to test."""
import os
import re
import shutil
from dataclasses import dataclass

from .chart import read_header
from .fileio import atomic_write, decode_chart, encode_chart
from .metadata import IMAGE_EXT, VIDEO_EXT, read_tags

AUDIO_EXT = (".mp3", ".ogg", ".m4a", ".wav", ".flac", ".opus")


def song_name(artist, title):
    """Folder and file stem for a song: 'Artist - Title' without characters
    Windows doesn't allow (same rule as pipeline.generate)."""
    return re.sub(r'[<>:"/\\|?*]', "_", f"{artist.strip()} - {title.strip()}")


@dataclass
class SongEntry:
    folder: str
    artist: str = ""
    title: str = ""
    year: str = ""
    genre: str = ""
    chart: str = ""        # paths ("" = missing)
    mp3: str = ""
    video: str = ""
    cover: str = ""
    issue: str = ""        # a known problem (damaged mp3...), see set_issue
    confidence: object = None   # 0-100 from the last generation (confidence.py), or None
    confidence_note: str = ""   # why, for the tooltip
    duet: bool = False          # the chart has two singers (#P1/#P2)
    tags_pending: bool = False  # year/genre may still come from the mp3's tags
                                # (scan(tags=False); fill_tags reads them)
    added: float = 0.0          # when the song came into the library (date_added),
                                # seconds since 1970; 0 = unknown
    res: int = 0                # the video's picture height (pixels), 0 = none / unknown
    res_pending: bool = False   # res not measured yet (fill_res does it; reading a
                                # song never starts ffprobe)

    @property
    def name(self):
        return os.path.basename(self.folder)

    @property
    def missing(self):
        return [k for k in ("cover", "video", "mp3", "chart") if not getattr(self, k)]


def date_added(folder):
    """When a song folder came into the library: the folder's creation time
    (Windows; st_birthtime where the system keeps one), else its modified
    time.  Its files' own times don't tell: yt-dlp dates a download by the
    video's upload day.  0.0 if the folder can't be read."""
    try:
        st = os.stat(folder)
    except OSError:
        return 0.0
    born = getattr(st, "st_birthtime", None)
    if born:
        return float(born)
    return float(st.st_ctime if os.name == "nt" else st.st_mtime)


_decode = decode_chart          # (text, "utf-8" / "cp1252"), lossless (fileio)


def _is_chart_name(fn):
    low = fn.lower()
    return (low.endswith(".txt") and not low.startswith("fetched_lyrics")
            and not low.endswith(".orig.txt"))


def _pick(folder, files, tag_value, exts, stem, skip=()):
    """The file a header tag names, else <stem><ext>, else the first file
    with a matching extension (ignoring names containing any of `skip`)."""
    if tag_value and os.path.isfile(os.path.join(folder, tag_value)):
        return os.path.join(folder, tag_value)
    found = [f for f in files if f.lower().endswith(exts)
             and not any(s in f.lower() for s in skip)]
    for f in found:
        if os.path.splitext(f)[0].lower() == stem.lower():
            return os.path.join(folder, f)
    return os.path.join(folder, found[0]) if found else ""


def _listing(folder):
    """-> (sorted file names, signature of the folder's contents).  One
    directory read: on Windows os.scandir gives each file's size and time
    without a stat call per file."""
    files, sig = [], []
    try:
        with os.scandir(folder) as it:
            for d in it:
                try:
                    if d.is_file():
                        st = d.stat()
                        files.append(d.name)
                        sig.append((d.name, st.st_size, st.st_mtime_ns))
                    elif d.name == ".autogen":       # confidence snapshots
                        sig.append((d.name, -1, d.stat().st_mtime_ns))
                except OSError:
                    pass
    except OSError:
        return [], None
    files.sort()
    sig.sort()
    return files, tuple(sig)


# folder -> (signature, SongEntry without its issue): scan() reads a song folder
# again only when a file in it changed, so a rescan of a big library is quick
_cache = {}


def read_song(folder, issues=None, cached=False, tags=True):
    """-> SongEntry for one song folder (issues: known_issues(), read once by scan).
    cached=True (scan) reuses the last read while the folder's files (names,
    sizes, times) and its confidence snapshot are unchanged."""
    import dataclasses
    files, sig = _listing(folder)
    key = os.path.normcase(os.path.abspath(folder))
    if sig is not None:
        sig = (folder, sig)
    hit = _cache.get(key) if cached and sig is not None else None
    if hit is not None and hit[0] == sig and hit[2] == _meta_time(hit[1].chart):
        if tags and hit[1].tags_pending:
            _add_tags(hit[1])
        if not hit[1].added:                 # cached before dates were kept
            hit[1].added = date_added(folder)
        return dataclasses.replace(hit[1], issue=issue_of(folder, issues))
    e = _read_song(folder, files, issues, tags)
    if sig is not None:
        _cache[key] = (sig, dataclasses.replace(e), _meta_time(e.chart))
    return e


def _meta_time(chart):
    """Time of the chart's confidence snapshot (written beside the chart's
    copy in .autogen/), None without one."""
    if not chart:
        return None
    from .feedback import snapshot_paths
    try:
        return os.stat(snapshot_paths(chart)[1]).st_mtime_ns
    except OSError:
        return None


def _read_song(folder, files, issues=None, tags=True):
    name = os.path.basename(os.path.normpath(folder))
    chart, hdr = "", {}
    charts = [f for f in files if _is_chart_name(f)]
    charts.sort(key=lambda f: (os.path.splitext(f)[0].lower() != name.lower(), f.lower()))
    for f in charts:
        h = read_header(os.path.join(folder, f))
        if h:
            chart, hdr = os.path.join(folder, f), h
            break
    e = SongEntry(folder=folder, chart=chart, issue=issue_of(folder, issues),
                  added=date_added(folder))
    if " - " in name:
        f_artist, f_title = (s.strip() for s in name.split(" - ", 1))
    else:
        f_artist, f_title = "", name
    e.artist = hdr.get("ARTIST") or f_artist
    e.title = hdr.get("TITLE") or f_title
    e.mp3 = _pick(folder, files, hdr.get("MP3"), AUDIO_EXT, name)
    e.video = _pick(folder, files, hdr.get("VIDEO"), VIDEO_EXT, name)
    e.cover = _pick(folder, files, hdr.get("COVER"), IMAGE_EXT, name, skip=("[bg]",))
    e.year, e.genre = hdr.get("YEAR", ""), hdr.get("GENRE", "")
    e.duet = bool(hdr.get("P1") or hdr.get("DUETSINGERP1"))
    e.res_pending = bool(e.video)
    if chart:
        e.confidence, e.confidence_note = read_confidence(chart)
    if (not e.year or not e.genre) and e.mp3:
        if tags:
            _add_tags(e)
        else:
            e.tags_pending = True
    return e


def _add_tags(e):
    """Year/genre the chart lacks, from the mp3's tags (opens the mp3: the slow
    part of reading a library from a USB stick)."""
    t = read_tags(e.mp3)
    e.year = e.year or t.get("year", "")
    e.genre = e.genre or t.get("genre", "")
    e.tags_pending = False


def read_confidence(chart):
    """(score, note) the generator left for this chart in .autogen/, or
    (None, "") for a chart it didn't make."""
    import json

    from .confidence import describe, from_snapshot
    from .feedback import snapshot_paths
    snap, meta_p = snapshot_paths(chart)
    try:
        with open(meta_p, encoding="utf-8") as f:
            c = from_snapshot(json.load(f))
    except (OSError, ValueError, AttributeError):
        return None, ""
    if not c:
        return None, ""
    note = "Confidence " + describe(c)
    try:
        if os.path.getmtime(chart) > os.path.getmtime(meta_p) + 2:
            note += "\n(scored as generated; the chart has been edited since)"
    except OSError:
        pass
    return c["score"], note


NOT_SONGS = {"playlists"}   # folders UltraStar keeps beside the songs (.upl playlists)


def song_folders(root):
    """Song folders directly under root, by name: hidden (".") folders and
    UltraStar's own folders (NOT_SONGS, any case) are left out."""
    try:
        with os.scandir(root) as it:        # is_dir() needs no stat call on Windows
            names = [d.name for d in it if not d.name.startswith(".")
                     and d.name.casefold() not in NOT_SONGS and _is_dir(d)]
    except OSError:
        return []
    return [os.path.join(root, n) for n in sorted(names, key=str.casefold)]


def _is_dir(d):
    try:
        return d.is_dir()
    except OSError:
        return False


SCAN_THREADS = 8      # folders read at once: a slow drive (USB, network, a virus
                      # scanner checking each file) then costs far less waiting


def scan(root, progress=None, current=None, tags=True):
    """-> [SongEntry] for every song folder directly under root, in name order.
    progress(done, total) is called about 5 times a second while reading (big
    libraries on slow drives take a while); current(), if given, is replaced by
    a function giving the folders being read right now (to show a slow one).
    Folders read before (this run or an earlier one, see load_scan_cache)
    whose files haven't changed aren't read again.  tags=False doesn't open
    the mp3s (entries with tags_pending get their year/genre from fill_tags)."""
    import threading
    import time
    from concurrent.futures import ThreadPoolExecutor
    issues = known_issues()
    load_scan_cache()
    folders = song_folders(root)
    n = len(folders)
    if progress:
        progress(0, n)
    busy, done = set(), [0]
    lock = threading.Lock()

    def one(f):
        with lock:
            busy.add(f)
        try:
            return read_song(f, issues, cached=True, tags=tags)
        finally:
            with lock:
                busy.discard(f)
                done[0] += 1
    if current is not None:
        current(lambda: sorted(busy))
    with ThreadPoolExecutor(SCAN_THREADS) as ex:
        futs = [ex.submit(one, f) for f in folders]
        last = 0.0
        while progress and not all(f.done() for f in futs):
            time.sleep(0.05)
            if time.monotonic() - last >= 0.2:
                last = time.monotonic()
                progress(done[0], n)
        out = [f.result() for f in futs]
    if progress:
        progress(n, n)
    save_scan_cache()
    return out


def fill_tags(entries, progress=None):
    """Read the mp3 tags of the entries scan(tags=False) left tags_pending
    (8 at once), in place, and keep them in the scan cache.  -> the entries
    that changed."""
    from concurrent.futures import ThreadPoolExecutor
    todo = [e for e in entries if e.tags_pending]

    def one(e):
        try:
            _add_tags(e)
        except Exception:                 # an unreadable mp3: no tags, like before
            e.tags_pending = False
        hit = _cache.get(os.path.normcase(os.path.abspath(e.folder)))
        if hit is not None and hit[1].chart == e.chart and hit[1].mp3 == e.mp3:
            hit[1].year, hit[1].genre, hit[1].tags_pending = e.year, e.genre, False
    from concurrent.futures import as_completed
    with ThreadPoolExecutor(SCAN_THREADS) as ex:      # progress from this thread only
        for i, _ in enumerate(as_completed([ex.submit(one, e) for e in todo]), 1):
            if progress:
                progress(i, len(todo))
    if todo:
        save_scan_cache()
    return todo


RES_THREADS = 4         # ffprobe processes at once


def _add_res(e):
    from .sources.audio_extract import probe_video
    try:
        h, _ = probe_video(e.video)
    except Exception:                     # unreadable: shown blank, not asked again
        h = 0
    e.res, e.res_pending = int(h or 0), False


def fill_res(entries, progress=None):
    """Measure the videos of the entries whose res is pending (a few at once,
    sources.audio_extract.probe_video), in place, and keep the heights in the
    scan cache (so a rescan doesn't measure an unchanged video again).
    -> the entries measured."""
    from concurrent.futures import ThreadPoolExecutor, as_completed
    todo = [e for e in entries if e.res_pending]

    def one(e):
        _add_res(e)
        hit = _cache.get(os.path.normcase(os.path.abspath(e.folder)))
        if hit is not None and hit[1].video == e.video:
            hit[1].res, hit[1].res_pending = e.res, False
    with ThreadPoolExecutor(RES_THREADS) as ex:
        for i, _ in enumerate(as_completed([ex.submit(one, e) for e in todo]), 1):
            if progress:
                progress(i, len(todo))
    if todo:
        save_scan_cache()
    return todo


# ------------------------------------------------- scan cache on disk ---
# What scan() read, kept between runs, so the app's next start only lists each
# folder instead of opening every chart and mp3 again.
SCAN_CACHE_VERSION = 2
_disk = {"loaded": False}


def _scan_cache_path():
    from .sources import webcache
    return os.path.join(webcache.folder(), "library_scan.json")


def load_scan_cache():
    """Fill the in-memory scan cache from disk (once per run)."""
    import json
    if _disk["loaded"]:
        return
    _disk["loaded"] = True
    try:
        with open(_scan_cache_path(), encoding="utf-8") as f:
            data = json.load(f)
        if data.get("version") != SCAN_CACHE_VERSION:
            return
        fields = {f.name for f in __import__("dataclasses").fields(SongEntry)}
        for key, (folder, sig, entry, meta) in data["songs"].items():
            if key in _cache or not isinstance(entry, dict) or set(entry) - fields:
                continue
            if "res_pending" not in entry:      # cached before video sizes were kept
                entry["res_pending"] = bool(entry.get("video"))
            _cache[key] = ((folder, tuple(tuple(x) for x in sig)), SongEntry(**entry), meta)
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        pass


def save_scan_cache():
    import dataclasses
    import json
    path = _scan_cache_path()
    songs = {}
    for key, (sig, entry, meta) in list(_cache.items()):
        if sig is None:
            continue
        folder, files = sig
        songs[key] = [folder, [list(x) for x in files], dataclasses.asdict(entry), meta]
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".part"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"version": SCAN_CACHE_VERSION, "songs": songs}, f)
        os.replace(tmp, path)
    except OSError:
        pass


# -------------------------------------------------------- known issues ---
# Problems found while working on a song (a damaged mp3 that stopped a run),
# remembered in the settings file so the Inventory can flag them for Repair.
def _issue_key(folder):
    return os.path.normcase(os.path.normpath(os.path.abspath(folder)))


def known_issues():
    """-> {folder key: text}."""
    from . import settings
    got = settings.get("issues") or {}
    return got if isinstance(got, dict) else {}


def issue_of(folder, issues=None):
    return (known_issues() if issues is None else issues).get(_issue_key(folder), "")


def set_issue(folder, text):
    from . import settings
    issues = known_issues()
    issues[_issue_key(folder)] = text
    settings.put("issues", issues)


def clear_issue(folder):
    from . import settings
    issues = known_issues()
    if issues.pop(_issue_key(folder), None) is not None:
        settings.put("issues", issues)


# Files the Health Check found blank on disk (health.looks_blank): the issue
# names them, e.g. "damaged on disk: mp3, video".  Any other issue (a run that
# stopped on a damaged mp3) is about the music.
DISK_DAMAGE = "damaged on disk: "


def disk_damage_issue(kinds):
    return DISK_DAMAGE + ", ".join(kinds) if kinds else ""


def issue_kinds(issue):
    """Which of mp3 / video / cover an issue says is damaged."""
    if not issue:
        return []
    if issue.startswith(DISK_DAMAGE):
        return [k.strip() for k in issue[len(DISK_DAMAGE):].split(",") if k.strip()]
    return ["mp3"]


# ------------------------------------------------------------- editing ---
def _rewrite_header(chart, change, reason="before a header change"):
    """Apply change(dict of header tags) to a chart, keeping its encoding,
    line order and every non-header line.  A dated copy goes to .backups/
    first (no copy, no change: backups.BackupFailed), and the chart is
    replaced in one step (fileio.atomic_write)."""
    data = _header_changed(chart, change)
    if data is None:
        return
    from .backups import make_backup
    make_backup(chart, reason)
    atomic_write(chart, data)


def _header_changed(chart, change):
    """-> the chart's bytes with change() applied to its header, or None when
    that changes nothing."""
    with open(chart, "rb") as f:
        text, enc = _decode(f.read())
    lines = text.splitlines()
    head = 0
    while head < len(lines) and lines[head].startswith("#"):
        head += 1
    tags = {}
    for ln in lines[:head]:
        k, _, v = ln[1:].partition(":")
        tags[k.strip().upper()] = v.strip()
    new = change(dict(tags))
    out = []
    for ln in lines[:head]:
        k = ln[1:].partition(":")[0].strip().upper()
        if k in new:
            out.append(f"#{ln[1:].partition(':')[0]}:{new[k]}")
        # tags removed by change() are dropped
    for k, v in new.items():
        if k not in tags:
            # new tags go after #MP3 (or at the end of the header)
            at = next((i + 1 for i, ln in enumerate(out) if ln.upper().startswith("#MP3:")),
                      len(out))
            out.insert(at, f"#{k}:{v}")
    if new == tags:
        return None
    return encode_chart("\n".join(out + lines[head:]) + "\n", enc)


def set_header_tag(chart, key, value):
    def change(tags):
        tags[key.upper()] = value
        return tags
    _rewrite_header(chart, change)


def add_preview_medley(chart, replace=False):
    """Write #PREVIEWSTART and #MEDLEYSTARTBEAT/#MEDLEYENDBEAT (the first
    chorus, chart.preview_medley) into a chart that lacks them.  Tags already
    there are kept unless replace.  -> the tags written ({} = nothing to do)."""
    from .chart import preview_medley
    from .chartdoc import ChartDoc
    doc = ChartDoc(chart)
    if doc.read_only:
        return {}
    have = {k: doc.tag(k) for k in ("PREVIEWSTART", "MEDLEYSTARTBEAT", "MEDLEYENDBEAT")}
    got = preview_medley(doc.line_spans(), doc.bpm, doc.gap_ms)
    if not replace:
        if have["PREVIEWSTART"]:
            got.pop("PREVIEWSTART", None)
        if have["MEDLEYSTARTBEAT"] or have["MEDLEYENDBEAT"]:
            got.pop("MEDLEYSTARTBEAT", None)
            got.pop("MEDLEYENDBEAT", None)
    if not got:
        return {}

    def change(tags):
        tags.update(got)
        return tags
    _rewrite_header(chart, change, "before setting the preview/medley")
    return got


def set_year_genre(entry, year="", genre=""):
    """Write year/genre into the song's chart header (or, without a chart,
    the MP3's tags).  Blank values are left alone.  -> what was written."""
    vals = {k: v for k, v in (("YEAR", year), ("GENRE", genre)) if v}
    if not vals:
        return {}
    if entry.chart:
        def change(tags):
            tags.update(vals)
            return tags
        _rewrite_header(entry.chart, change)
    elif entry.mp3:
        def change(f):
            if "YEAR" in vals:
                f["date"] = vals["YEAR"]
            if "GENRE" in vals:
                f["genre"] = vals["GENRE"]
        save_tags(entry.mp3, change)
    else:
        raise OSError("the song has no chart or MP3 to store year/genre in")
    return vals


# header tags that name a file in the song folder (UltraStar 1.1 adds AUDIO,
# VOCALS and INSTRUMENTAL)
FILE_TAGS = ("MP3", "AUDIO", "VOCALS", "INSTRUMENTAL", "COVER", "VIDEO", "BACKGROUND")
# audio files whose artist/title tags Rename updates (mutagen's easy tags:
# not .wav)
TAGGABLE_EXT = tuple(x for x in AUDIO_EXT if x != ".wav")


def _song_charts(folder):
    """Every UltraStar chart in a song folder: the main one and the extras
    ("... Good.txt", ".txt.orig" copies), i.e. text files with an #ARTIST or
    #TITLE header.  fetched_lyrics.txt and the like are left out."""
    out = []
    for fn in sorted(os.listdir(folder)):
        low = fn.lower()
        if not (low.endswith((".txt", ".txt.orig")) and not low.startswith("fetched_lyrics")):
            continue
        p = os.path.join(folder, fn)
        try:
            with open(p, "rb") as f:
                head = _decode(f.read(4096))[0].upper()
        except OSError:
            continue
        if head.startswith(("#", "\ufeff#")) and ("#ARTIST:" in head or "#TITLE:" in head):
            out.append(p)
    return out


def save_tags(path, change):
    """Change an audio file's tags (change(mutagen easy file)) without
    rewriting the file in place: mutagen saves into a copy beside it, which
    then replaces the file in one step.  A failure part-way (or a failing
    drive) leaves the music as it was."""
    import mutagen
    folder, base = os.path.split(os.path.abspath(path))
    tmp = os.path.join(folder, "~tagging_" + base)       # same extension: same format
    shutil.copyfile(path, tmp)
    try:
        f = mutagen.File(tmp, easy=True)
        if f is None:
            raise OSError(f"{base} is not an audio file mutagen can tag")
        if f.tags is None:
            f.add_tags()
        change(f)
        f.save()
        del f
        with open(tmp, "rb") as fh:                       # checked: it reads back
            if mutagen.File(fh) is None:
                raise OSError(f"the tagged copy of {base} doesn't read back")
        for i in range(10):
            try:
                os.replace(tmp, path)
                break
            except PermissionError:
                if i == 9:
                    raise
                import time
                time.sleep(0.05 * (i + 1))
    finally:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass


def _tag_audio(path, artist, title):
    """Set the artist/title tags of an audio file (save_tags)."""
    def change(f):
        f["artist"], f["title"] = artist, title
    save_tags(path, change)


def rename_song(folder, artist, title, problems=None):
    """Rename a song and keep everything that names it consistent:

    - the folder and every file named after the song ("Old - Name.mp3",
      "Old - Name [BG].jpg", "Old - Name Good.txt", "Old - Name.txt.orig"...);
    - in every chart in the folder, #ARTIST/#TITLE and the tags that name a
      file (#MP3, #AUDIO, #VOCALS, #INSTRUMENTAL, #COVER, #VIDEO, #BACKGROUND);
    - the artist/title tags of the song's audio files;
    - the chart's backups (.backups/) and generation snapshot (.autogen/), so
      Backups... and the confidence column still find them;
    - a remembered known issue (it follows the folder).

    "Old - Name" is the folder's name, and also the old Artist - Title and the
    chart's own name when those differ.  Backups keep their old contents (they
    are the history).  A step that can't be done (an audio file mutagen can't
    tag) is described in `problems` (a list) and the rest goes on.
    -> the new folder path.
    Raises FileExistsError when another song already has the new name."""
    from .feedback import SNAP_DIR
    artist, title = artist.strip(), title.strip()
    if not artist or not title:
        raise ValueError("Artist and Title can't be empty")
    problems = [] if problems is None else problems
    folder = os.path.normpath(folder)
    new = song_name(artist, title)
    parent = os.path.dirname(folder)
    dst = os.path.join(parent, new)
    if os.path.exists(dst) and os.path.normcase(dst) != os.path.normcase(folder) \
            and not (os.path.isdir(dst) and os.path.samefile(dst, folder)):
        raise FileExistsError(f'"{new}" already exists in the library')

    entry = read_song(folder)
    olds = {os.path.basename(folder)}
    if entry.artist or entry.title:
        olds.add(song_name(entry.artist, entry.title))
    if entry.chart:
        olds.add(os.path.splitext(os.path.basename(entry.chart))[0])
    olds = sorted((o for o in olds if o and o != new), key=len, reverse=True)

    def renamed(fn):
        for old in olds:
            if fn.lower().startswith(old.lower()) and fn[len(old):len(old) + 1] in (".", " ", "["):
                return new + fn[len(old):]
        return fn

    # Plan everything first: what to rename, and each chart / index file's
    # new contents (in memory).  Then rename the files and the folder, and
    # only then rewrite the charts; when a step fails, what was done is undone
    # and the song is left as it was.
    import json
    bdir = os.path.join(folder, ".backups")
    snap = os.path.join(folder, SNAP_DIR)
    moves = []                                   # (old path, new path)
    for d in (bdir, snap, folder):
        if not os.path.isdir(d):
            continue
        for fn in os.listdir(d):
            to = renamed(fn)
            if to != fn and os.path.isfile(os.path.join(d, fn)):
                moves.append((os.path.join(d, fn), os.path.join(d, to)))
    rewrites = []                                # (old path, new bytes, reason or None)

    def change(tags):
        tags["ARTIST"], tags["TITLE"] = artist, title
        for k in FILE_TAGS:
            if tags.get(k):
                tags[k] = renamed(tags[k])
        return tags
    for chart in _song_charts(folder):
        data = _header_changed(chart, change)
        if data is not None:
            rewrites.append((chart, data, "before Rename"))
    idx = os.path.join(bdir, "index.json")
    try:
        with open(idx, encoding="utf-8") as f:
            items = json.load(f)
        if isinstance(items, list):
            for it in items:
                for k in ("file", "original"):
                    if isinstance(it.get(k), str):
                        it[k] = renamed(it[k])
            rewrites.insert(0, (idx, json.dumps(items, indent=1).encode("utf-8"), None))
    except (OSError, ValueError):
        pass
    if os.path.isdir(snap):
        for fn in os.listdir(snap):
            if fn.lower().endswith(".json"):
                p = os.path.join(snap, fn)
                try:
                    with open(p, encoding="utf-8") as f:
                        meta = json.load(f)
                except (OSError, ValueError):
                    continue
                if isinstance(meta, dict) and isinstance(meta.get("chart"), str) \
                        and renamed(meta["chart"]) != meta["chart"]:
                    meta["chart"] = renamed(meta["chart"])
                    rewrites.insert(0, (p, json.dumps(meta, indent=1).encode("utf-8"), None))
    # pre-flight: free names, files that can be written
    for src, to in moves:
        if os.path.exists(to) and os.path.normcase(to) != os.path.normcase(src):
            raise FileExistsError(f'"{os.path.basename(to)}" already exists in the song '
                                  "folder; nothing was changed")
    for p in dict.fromkeys([m[0] for m in moves] + [r[0] for r in rewrites]):
        check_writable(p)
    originals = {}
    for p, _data, _why in rewrites:
        with open(p, "rb") as f:
            originals[p] = f.read()

    # 1. the files, then the folder
    done = []

    def undo():
        for a, b in reversed(done):
            try:
                os.rename(b, a)
            except OSError as err:
                problems.append(f"couldn't rename {os.path.basename(b)} back: {err}")
    steps = list(moves)
    if os.path.normpath(dst) != folder:
        steps.append((folder, dst))
    for src, to in steps:
        try:
            os.rename(src, to)
        except OSError as err:
            undo()
            raise OSError(f"couldn't rename {os.path.basename(src)}: {err}; "
                          "the song was left as it was") from err
        done.append((src, to))
    moved = dict(moves)

    def now_at(p):
        return os.path.join(dst, os.path.relpath(moved.get(p, p), folder))
    # 2. what the charts and index files say (each chart backed up first)
    from .backups import make_backup
    written = []
    try:
        for p, data, why in rewrites:
            q = now_at(p)
            if why:
                make_backup(q, why)
            atomic_write(q, data)
            written.append((q, originals[p]))
    except OSError as err:
        for q, orig in reversed(written):
            try:
                atomic_write(q, orig)
            except OSError as e2:
                problems.append(f"couldn't put {os.path.basename(q)} back: {e2}")
        undo()
        raise OSError(f"couldn't update {os.path.basename(p)}: {err}; "
                      "the song was left as it was") from err
    # 3. the audio files' own tags (optional: a failure is only reported)
    for fn in os.listdir(dst):
        if fn.lower().endswith(TAGGABLE_EXT):
            try:
                _tag_audio(os.path.join(dst, fn), artist, title)
            except Exception as err:            # noqa: BLE001 - reported, rename goes on
                problems.append(f"couldn't update the tags of {fn}: {err}")
    # 4. what the app remembers about the folder
    if os.path.normpath(dst) != folder:
        issue = issue_of(folder)
        if issue:
            clear_issue(folder)
            set_issue(dst, issue)
    return dst


def check_writable(path):
    """Raise PermissionError (with a plain message) when a file can't be
    opened for writing: in use by another program, or read-only."""
    try:
        fd = os.open(path, os.O_RDWR | getattr(os, "O_BINARY", 0))
    except FileNotFoundError:
        return
    except OSError as err:
        raise PermissionError(f"{os.path.basename(path)} is in use or read-only "
                              f"({err.strerror}); close the program using it and try "
                              "again. Nothing was changed.") from err
    os.close(fd)


class NoRecycleBin(OSError):
    """The drive has no Recycle Bin (USB stick, network drive...): sending a
    file "to the bin" there would delete it for good.  Ask the user first, then
    call send_to_trash(..., permanent_ok=True) - or keep the file."""


def has_recycle_bin(path):
    """True if Windows keeps a Recycle Bin on path's drive (SHQueryRecycleBinW
    answers S_OK for its root).  Removable, network and some virtual drives
    have none.  Elsewhere (send2trash) always True."""
    if os.name != "nt":
        return True
    import ctypes

    class SHQUERYRBINFO(ctypes.Structure):
        _fields_ = [("cbSize", ctypes.c_uint32), ("i64Size", ctypes.c_int64),
                    ("i64NumItems", ctypes.c_int64)]
    info = SHQUERYRBINFO(ctypes.sizeof(SHQUERYRBINFO), 0, 0)
    drive = os.path.splitdrive(os.path.abspath(path))[0]
    try:
        rc = ctypes.windll.shell32.SHQueryRecycleBinW(drive + os.sep, ctypes.byref(info))
    except (OSError, AttributeError):
        return False
    return rc == 0


# SHFileOperationW.  FOF_WANTNUKEWARNING makes Windows ask before it deletes
# for good anything the bin can't take (bin full or switched off, a file too
# big for it), even with FOF_NOCONFIRMATION.
FO_DELETE = 3
FOF_SILENT, FOF_NOCONFIRMATION, FOF_ALLOWUNDO, FOF_NOERRORUI, FOF_WANTNUKEWARNING = \
    0x4, 0x10, 0x40, 0x400, 0x4000
TRASH_FLAGS = (FOF_ALLOWUNDO | FOF_NOCONFIRMATION | FOF_SILENT | FOF_NOERRORUI
               | FOF_WANTNUKEWARNING)


def send_to_trash(path, permanent_ok=False):
    """Move a file or folder to the Recycle Bin (Windows) or the desktop's
    trash (send2trash, if installed).  On a drive with no Recycle Bin this
    raises NoRecycleBin and touches nothing, unless permanent_ok (the user
    agreed to delete it for good); where the bin can't take something, Windows
    itself asks first (FOF_WANTNUKEWARNING)."""
    path = os.path.abspath(path)
    if os.name == "nt":
        if not permanent_ok and not has_recycle_bin(path):
            raise NoRecycleBin(f"{os.path.splitdrive(path)[0] or 'This drive'} has no "
                               f"Recycle Bin, so {os.path.basename(path)} would be "
                               "deleted for good")
        import ctypes
        from ctypes import wintypes

        class SHFILEOPSTRUCTW(ctypes.Structure):
            _fields_ = [("hwnd", wintypes.HWND), ("wFunc", wintypes.UINT),
                        ("pFrom", wintypes.LPCWSTR), ("pTo", wintypes.LPCWSTR),
                        ("fFlags", ctypes.c_uint16), ("fAnyOperationsAborted", wintypes.BOOL),
                        ("hNameMappings", ctypes.c_void_p),
                        ("lpszProgressTitle", wintypes.LPCWSTR)]
        op = SHFILEOPSTRUCTW(None, FO_DELETE, path + "\0", None, TRASH_FLAGS,
                             False, None, None)
        rc = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))
        if rc or op.fAnyOperationsAborted or os.path.exists(path):
            raise OSError(f"couldn't move {path} to the Recycle Bin (code {rc})")
        return
    try:
        from send2trash import send2trash
    except ImportError:
        raise OSError("no trash available here (pip install send2trash)") from None
    send2trash(path)


def retire(path, log=print):
    """Get an old file out of the way: to the Recycle Bin, or - on a drive
    with no bin, or when that fails - kept beside it as '<name>.replaced'
    (never deleted for good).  -> where it was kept, or None (the bin)."""
    try:
        send_to_trash(path)
        return None
    except OSError as err:
        aside = path + ".replaced"
        n = 1
        while os.path.exists(aside):
            n += 1
            aside = f"{path}.replaced{n}"
        os.replace(path, aside)
        log(f"  WARNING: {os.path.basename(path)} not sent to the Recycle Bin ({err}); "
            f"kept as {os.path.basename(aside)}")
        return aside


def put_in_place(src, dst, olds=(), log=print):
    """Move a new file (src) to dst in a song folder, replacing dst and the
    files in olds, with no moment where the song has neither: the new file goes
    beside dst first (dst + '.new'), then the old ones are retired (bin, or
    kept as .replaced), then the new one takes dst's name.  When a step fails,
    files kept aside go back and the error is raised; the new file is never
    lost (left as dst + '.new' if it can't be put in place)."""
    part = dst + ".new"
    shutil.move(src, part)
    kept = []
    try:
        for p in dict.fromkeys(o for o in (*olds, dst) if o):
            if os.path.exists(p):
                kept.append((p, retire(p, log)))
        os.replace(part, dst)
    except BaseException:
        for p, aside in kept:
            if aside and not os.path.exists(p):
                try:
                    os.replace(aside, p)
                except OSError:
                    pass
        if not os.path.exists(dst):
            log(f"  the new file is kept as {os.path.basename(part)}")
        else:
            try:
                os.remove(part)
            except OSError:
                pass
        raise
    return dst


def open_folder(path):
    """Show a folder in Explorer (Finder / the file manager elsewhere)."""
    import subprocess
    import sys
    if os.name == "nt":
        os.startfile(path)            # noqa: S606 - the user's own folder
    else:
        subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", path])
