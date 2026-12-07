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

from .fileio import keep_original
from .library import put_in_place, read_song, set_year_genre, song_name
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


def usdb_chart(item, log, client=None):
    """The USDB chart to use for this download, if USDB has the song:
    item["usdb_id"] (picked in Music Search), else a search by artist and
    title when item["use_usdb"] is on and a USDB login is saved.
    -> dict(id, text, video) or None (not there, no login, or USDB failed:
    the song is then generated as before)."""
    if not (item.get("usdb_id") or item.get("use_usdb")):
        if "use_usdb" in item:               # from the Downloads tab: say why not
            log("  USDB not checked: 'Use the USDB chart' is off or no USDB login is "
                "saved (Music Search > USDB login...)")
        return None
    try:
        from .credentials import has_valid_login, load_login
        from .sources import usdb
        if client is None:
            if not has_valid_login("usdb"):
                log("  (no USDB login saved: generating instead; Music Search > "
                    "USDB login...)")
                return None
            client = usdb.Client(lambda: load_login("usdb"))
        song_id = item.get("usdb_id")
        if not song_id:
            hit = client.find(item["artist"], item["title"])
            if not hit:
                log("  not on USDB: generating the UltraStar file")
                return None
            song_id = hit["id"]
            log(f"  found on USDB: song {song_id} ({hit['artist']} - {hit['title']}, "
                f"rating {hit['rating']:g}, {hit['views']} views)")
        text = client.chart(song_id)
        vurl = usdb.video_url(text)
        if not vurl:                      # older charts name the video in a comment
            vurl = usdb.video_url("", client.details(song_id))
        return {"id": int(song_id), "text": text, "video": vurl}
    except Exception as e:                       # USDB is optional: never stop a download
        log(f"  (USDB chart not used: {e})")
        return None


AUTO_TRIES = 3      # an automatically picked video that's age-restricted: the next matches


def fetch_video(url, stem, status, ffmpeg, log, auto=None, tries=AUTO_TRIES):
    """video.download, and when the video was picked automatically (auto =
    (artist, title)) and YouTube wants a signed-in adult for it, the next
    match from the same search (ytmatch.next_match), up to `tries` videos.
    Every age-restricted video is remembered (ytmatch.mark_restricted).  A
    video picked by hand is never swapped: its AgeRestricted error says to
    pick another.  -> (url used, path, info)."""
    from .sources import ytmatch
    tried = []
    while True:
        try:
            path, info = video.download(url, stem, progress=status, ffmpeg=ffmpeg)
            return url, path, info
        except video.AgeRestricted:
            ytmatch.mark_restricted(url)
            tried.append(url)
            nxt = ytmatch.next_match(*auto, tried) if auto and len(tried) < tries else None
            if nxt is None:
                if auto:
                    raise video.AgeRestricted(
                        f"The {len(tried)} best YouTube match(es) for this song are "
                        "age-restricted, so they can't be downloaded without signing in. "
                        "Pick another video (Replace Video...).") from None
                raise
            log(f"  {url} is age-restricted, trying the next match: "
                f"{nxt.get('title', '')} ({nxt['url']})")
            url = nxt["url"]
            status("Downloading")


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
    usdb = usdb_chart(item, log)
    url = item["url"]
    own_video = True
    if usdb:
        from .sources.usdb import youtube_id
        if usdb["video"] and youtube_id(usdb["video"]) != youtube_id(url or ""):
            log(f"  using the video the USDB chart was timed to: {usdb['video']}")
            url = usdb["video"]
        elif not usdb["video"]:
            own_video = False
            log("  WARNING: the USDB chart names no video: its timing may not fit this one")
    work = work_dir(library, item.get("key", "0"))
    shutil.rmtree(work, ignore_errors=True)
    os.makedirs(work)
    try:
        ffmpeg = audio_extract.find_ffmpeg()
        if not ffmpeg:
            raise RuntimeError("ffmpeg not found (winget install Gyan.FFmpeg)")
        status("Downloading")
        log(f"Downloading {url}")
        # a video Music Search picked (not by hand) may give way to the next match
        auto = (artist, title) if item.get("auto_video") and url == item["url"] else None
        try:
            url, path, info = fetch_video(url, os.path.join(work, "download"), status,
                                          ffmpeg, log, auto)
        except video.DownloadFailed as e:
            if not item["url"] or url == item["url"]:
                raise
            # the USDB chart's video won't download: the user's own link instead
            why = (str(e).splitlines() or [type(e).__name__])[0]
            log(f"  WARNING: the USDB chart's video can't be downloaded ({why}) - using "
                "your link instead; the chart's timing may not fit it, check it in "
                "Preview Song")
            url, own_video = item["url"], False
            log(f"Downloading {url}")
            path, info = video.download(url, os.path.join(work, "download"),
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
        if mp4:
            from .videocheck import remember_source
            remember_source(final, url, info)       # Find Better Video scores it later
    finally:
        shutil.rmtree(work, ignore_errors=True)
    log(f"Wrote {final}")
    tag_year_genre(final, artist, title, item.get("year", ""), item.get("genre", ""), log)
    if usdb:
        from .sources.usdb import local_chart
        chart = os.path.join(final, name + ".txt")
        have = set(os.listdir(final))
        text = local_chart(usdb["text"], name + ".mp3",
                           name + ".mp4" if name + ".mp4" in have else "",
                           name + ".jpg" if name + ".jpg" in have else "", own_video)
        with open(chart, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        log(f"UltraStar file from USDB (song {usdb['id']}): {chart}")
        return chart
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
    #VIDEO tags follow the new files.  A new video for the folder's old music
    gets the #VIDEOGAP that lines its sound up with that music (videosync).  New music + generate -> a new chart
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
    auto = None if url else (e.artist, e.title)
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
        url, path, info = fetch_video(url, os.path.join(work, "download"), status, ffmpeg,
                                      log, auto)
        if "mp3" in need:
            status("Extracting MP3")
            new["mp3"] = audio_extract.extract_mp3(path, os.path.join(work, name + ".mp3"),
                                                   e.artist, e.title, ffmpeg=ffmpeg)
        gap = None
        if "video" in need and "mp3" not in need and e.mp3 and os.path.isfile(e.mp3):
            status("Lining the video up with the music")
            gap = video_gap(e.mp3, path, ffmpeg, log)
        elif "video" in need:
            gap = 0.0                        # music and video from the same upload
        if "video" in need:
            status("Removing sound from video")
            new["video"] = audio_extract.silent_video(path, os.path.join(work, name + ".mp4"),
                                                      info.get("vcodec", ""), ffmpeg=ffmpeg)
        for kind, src in new.items():
            old = getattr(e, kind)
            dst = os.path.join(folder, os.path.basename(src))
            put_in_place(src, dst, [old], log)
            log(f"  new {'music' if kind == 'mp3' else 'video'}: {os.path.basename(dst)}")
            if e.chart:
                lib.set_header_tag(e.chart, "MP3" if kind == "mp3" else "VIDEO",
                                   os.path.basename(dst))
        if "video" in new:
            from .videocheck import remember_source
            remember_source(folder, url, info)      # Find Better Video scores it later
        if e.chart and "video" in new and gap is not None:
            lib.set_header_tag(e.chart, "VIDEOGAP", f"{gap:g}")
    finally:
        shutil.rmtree(work, ignore_errors=True)
    # the known issue is cleared by the GUI when it sees this repair finish:
    # only the GUI process writes the settings file's issues
    if "mp3" in new:
        tag_year_genre(folder, e.artist, e.title, e.year, e.genre, log)
    if not ("mp3" in new and item.get("generate") and item.get("opts") is not None):
        return folder
    status("Generating UltraStar file")
    from . import pipeline
    keep_original(e.chart)
    opts = copy.copy(item["opts"])
    f_artist, sep, f_title = name.partition(" - ")
    opts.mp3 = os.path.join(folder, os.path.basename(new["mp3"]))
    opts.out_dir, opts.lyrics = os.path.dirname(os.path.normpath(folder)), ""
    opts.artist, opts.title = (f_artist, f_title) if sep else (e.artist, e.title)
    # the chart is replaced where it is, whatever the folder and chart are called
    opts.out_folder = os.path.normpath(folder)
    opts.chart_name = os.path.splitext(os.path.basename(e.chart))[0] if e.chart else ""
    return pipeline.generate(opts, log)


def video_gap(music, video_file, ffmpeg, log=print):
    """#VIDEOGAP (seconds) for showing video_file with the song's music, from
    where their sound matches; 0 (with a warning) when it can't tell."""
    from . import videosync
    try:
        gap, sure = videosync.video_offset(music, video_file, ffmpeg)
    except Exception as ex:                  # noqa: BLE001 - the video is still used
        log(f"  WARNING: couldn't compare the video's sound with the music ({ex}); "
            "#VIDEOGAP set to 0 - check it in Preview Song")
        return 0.0
    if sure < videosync.MIN_SURE:
        log(f"  WARNING: the video's sound doesn't clearly match the music (match "
            f"{sure:.2f}); #VIDEOGAP set to 0 - check it in Preview Song")
        return 0.0
    when = ("the new video starts with the music" if abs(gap) < 0.05 else
            f"the music starts {gap:.2f} s into the new video" if gap > 0 else
            f"the new video starts {-gap:.2f} s into the music")
    log(f"  {when}: #VIDEOGAP {gap:g} (match {sure:.2f})")
    return gap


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
