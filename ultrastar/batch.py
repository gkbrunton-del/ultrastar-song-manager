"""Download-and-make for the Downloads tab: one YouTube link -> a finished
song folder in the library.  A thin loop over existing pieces:

    sources.video (yt-dlp) -> sources.audio_extract (MP3 + silent MP4, ffmpeg)
    -> sources.cover -> pipeline.generate (the UltraStar chart)

process_item runs in the worker process (worker.Job(target=TARGET)), so the
GUI stays live and Stop kills yt-dlp/ffmpeg/Demucs.  Progress goes through
log() as "@status <text>" lines; the rest is ordinary log text.
An existing song folder is never touched: the item is skipped."""
import copy
import os
import shutil

from .library import read_song, set_year_genre, song_name
from .sources import audio_extract, cover, songinfo, video

TARGET = "ultrastar.batch:process_item"
STATUS = "@status "
SKIPPED = "skipped:"
LYRICS_WARN = "WARNING: lyrics don't fit"   # log prefix the Downloads tab looks for
LYRIC_FIT_S = 10.0     # LRCLIB's song length may differ this much from the download
LYRIC_END_S = 2.0      # the last synced line may start this far past the end


def lyric_end(synced):
    """Time (s) of the last sung line in LRC text, or None."""
    from .lyrics import parse_lrc
    times = [t for t, body in parse_lrc(synced or "") if body.strip()]
    return max(times) if times else None


def lyrics_fit(version, audio_s):
    """Does one LRCLIB version (a fetch_lyrics dict) fit a recording of
    audio_s seconds?  -> (True, "") or (False, why)."""
    dur, end = version.get("duration"), lyric_end(version.get("synced"))
    if dur and abs(dur - audio_s) > LYRIC_FIT_S:
        return False, f"the lyrics are timed for a {dur:.0f} s version, the download is " \
                      f"{audio_s:.0f} s"
    if end is not None and end > audio_s + LYRIC_END_S:
        return False, f"the last synced line is at {end:.0f} s but the download ends at " \
                      f"{audio_s:.0f} s"
    return True, ""


def check_lyrics(mp3, artist, title, log, fetch=None, length=None):
    """After a download: are there time-synced lyrics that fit its length?
    A music-video cut (long intro, skit, shortened ending) puts every synced
    line in the wrong place.  Logs what it found; when no version fits, a
    LYRICS_WARN line.  -> dict(ok, note); ok is None when nothing could be
    checked (no lyrics online, unknown length).  Never raises."""
    try:
        if length is None:
            from .pipeline import header_duration
            length = header_duration(mp3)
        if not length:
            return {"ok": None, "note": "length unknown"}
        if fetch is None:
            from .lyrics import fetch_lyrics as fetch
        got = fetch(artist, title, length, log)
        versions = [v for v in ([got] + list(got.get("others") or []) if got else [])
                    if v.get("synced")]
        if not versions:
            return {"ok": None, "note": "no time-synced lyrics online"}
        checks = [(v, *lyrics_fit(v, length)) for v in versions]
        if checks[0][1]:
            log(f"  lyrics fit the download ({length:.0f} s)")
            return {"ok": True, "note": ""}
        why = checks[0][2]
        if any(ok for _, ok, _ in checks[1:]):
            log(f"  the first LRCLIB version doesn't fit ({why}); another one does, and "
                "generating compares them with what is heard")
            return {"ok": True, "note": why}
        log(f"{LYRICS_WARN} the downloaded song: {why}. The video may be another edit "
            "(long intro, music-video cut). Check the chart, or pick another video "
            "(Music Search > Choose Video...).")
        return {"ok": False, "note": why}
    except Exception as e:                       # a check: never stop a download
        log(f"  (couldn't check the lyrics against the song length: {e})")
        return {"ok": None, "note": str(e)}


def work_dir(library, key):
    return os.path.join(library, ".work", f"download_{key}")


def process_item(item, log=print):
    """item: dict(url, artist, title, year, genre, library, key, generate, opts).
    Year/genre (from Music Search, else looked up online) go into the MP3's
    tags, so the chart and the Inventory get them even without generating.
    -> chart path, the song folder (generate off or failed to start), or
    'skipped:<reason>'."""
    def status(text):
        log(STATUS + text)

    if item.get("repair"):
        return repair_item(item, log)
    artist, title = item["artist"].strip(), item["title"].strip()
    if not artist or not title:
        raise ValueError("Artist and Title are needed to name the song folder")
    library = item["library"]
    name = song_name(artist, title)
    final = os.path.join(library, name)
    if os.path.exists(final):
        log(f"WARNING: {name} is already in the library - skipped (delete the folder "
            "to make it again)")
        return SKIPPED + "folder already exists"
    work = work_dir(library, item.get("key", "0"))
    shutil.rmtree(work, ignore_errors=True)
    os.makedirs(work)
    try:
        ffmpeg = audio_extract.find_ffmpeg()
        if not ffmpeg:
            raise RuntimeError("ffmpeg not found (winget install Gyan.FFmpeg)")
        status("Downloading")
        log(f"Downloading {item['url']}")
        path, info = video.download(item["url"], os.path.join(work, "download"),
                                    progress=status, ffmpeg=ffmpeg)
        status("Extracting MP3")
        mp3 = audio_extract.extract_mp3(path, os.path.join(work, name + ".mp3"),
                                        artist, title, ffmpeg=ffmpeg)
        status("Removing sound from video")
        mp4 = audio_extract.silent_video(path, os.path.join(work, name + ".mp4"),
                                         info.get("vcodec", ""), ffmpeg=ffmpeg)
        os.remove(path)
        status("Finding cover")
        jpg, how = cover.auto_cover(artist, title, os.path.join(work, name + ".jpg"),
                                    info.get("thumbnail") or "", log)
        log(f"  cover: {how}")
        if os.path.exists(final):
            return SKIPPED + "folder appeared while downloading"
        os.makedirs(final)
        for p in (mp3, mp4, jpg):
            if p:
                shutil.move(p, os.path.join(final, os.path.basename(p)))
    finally:
        shutil.rmtree(work, ignore_errors=True)
    log(f"Wrote {final}")
    tag_year_genre(final, artist, title, item.get("year", ""), item.get("genre", ""), log)
    status("Checking lyrics timing")
    check_lyrics(os.path.join(final, name + ".mp3"), artist, title, log)
    if not item.get("generate") or item.get("opts") is None:
        return final
    status("Generating UltraStar file")
    from . import pipeline
    opts = copy.copy(item["opts"])
    opts.mp3 = os.path.join(final, name + ".mp3")
    opts.out_dir, opts.artist, opts.title, opts.lyrics = library, artist, title, ""
    return pipeline.generate(opts, log)


def repair_item(item, log=print):
    """Inventory > Repair: download an existing song's video and/or music
    again into its folder.  item: dict(repair=<song folder>, need=["video",
    "mp3"], url (blank: the video ytmatch picks for the song), library, key,
    generate, opts).  Replaced files go to the Recycle Bin; the chart's #MP3 /
    #VIDEO tags follow the new files.  New music + generate -> a new chart
    (the old one kept as .bak).  -> chart path or the folder."""
    from . import library as lib
    from .sources import ytmatch

    def status(text):
        log(STATUS + text)

    folder, need = item["repair"], set(item.get("need") or ("video", "mp3"))
    e = read_song(folder)
    if not os.path.isdir(folder):
        raise FileNotFoundError(f"song folder not found: {folder}")
    name = os.path.basename(os.path.normpath(folder))
    url = item.get("url") or ""
    if not url:
        status("Finding the video")
        best = ytmatch.find(e.artist, e.title)["best"]
        if not best:
            raise RuntimeError(f"no YouTube video found for {e.artist} - {e.title}")
        url = best["url"]
        log(f"Video for {name}: {best.get('title', '')} ({url})")
    work = work_dir(item["library"] or os.path.dirname(folder), item.get("key", "0"))
    shutil.rmtree(work, ignore_errors=True)
    os.makedirs(work)
    new = {}
    try:
        ffmpeg = audio_extract.find_ffmpeg()
        if not ffmpeg:
            raise RuntimeError("ffmpeg not found (winget install Gyan.FFmpeg)")
        status("Downloading")
        log(f"Downloading {url}")
        path, info = video.download(url, os.path.join(work, "download"),
                                    progress=status, ffmpeg=ffmpeg)
        if "mp3" in need:
            status("Extracting MP3")
            new["mp3"] = audio_extract.extract_mp3(path, os.path.join(work, name + ".mp3"),
                                                   e.artist, e.title, ffmpeg=ffmpeg)
        if "video" in need:
            status("Removing sound from video")
            new["video"] = audio_extract.silent_video(path, os.path.join(work, name + ".mp4"),
                                                      info.get("vcodec", ""), ffmpeg=ffmpeg)
        for kind, src in new.items():
            old = getattr(e, kind)
            dst = os.path.join(folder, os.path.basename(src))
            for p in {old, dst} - {""}:
                if os.path.exists(p):
                    lib.send_to_trash(p)
            shutil.move(src, dst)
            log(f"  new {'music' if kind == 'mp3' else 'video'}: {os.path.basename(dst)}")
            if e.chart:
                lib.set_header_tag(e.chart, "MP3" if kind == "mp3" else "VIDEO",
                                   os.path.basename(dst))
    finally:
        shutil.rmtree(work, ignore_errors=True)
    lib.clear_issue(folder)
    if "mp3" in new:
        tag_year_genre(folder, e.artist, e.title, e.year, e.genre, log)
    if not ("mp3" in new and item.get("generate") and item.get("opts") is not None):
        return folder
    status("Generating UltraStar file")
    from . import pipeline
    if e.chart and not os.path.exists(e.chart + ".bak"):
        shutil.copyfile(e.chart, e.chart + ".bak")
    opts = copy.copy(item["opts"])
    f_artist, sep, f_title = name.partition(" - ")
    opts.mp3 = os.path.join(folder, os.path.basename(new["mp3"]))
    opts.out_dir, opts.lyrics = os.path.dirname(os.path.normpath(folder)), ""
    opts.artist, opts.title = (f_artist, f_title) if sep else (e.artist, e.title)
    return pipeline.generate(opts, log)


def tag_year_genre(folder, artist, title, year="", genre="", log=print):
    """Write year/genre into the new song's MP3 tags; what's missing is looked
    up online first.  Optional: a failure is only logged."""
    year, genre = str(year or ""), genre or ""
    if not (year and genre):
        try:
            info = songinfo.lookup(artist, title, log)
            year, genre = year or info.get("year", ""), genre or info.get("genre", "")
        except Exception as e:                  # noqa: BLE001 - never stop a download
            log(f"  (year/genre lookup skipped: {e})")
    if not (year or genre):
        return {}
    try:
        done = set_year_genre(read_song(folder), year, genre)
        log(f"  year {year or '?'}, genre {genre or '?'}")
        return done
    except Exception as e:                      # noqa: BLE001
        log(f"  (couldn't write year/genre to the MP3: {e})")
        return {}
