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

from .library import song_name
from .sources import audio_extract, cover, video

TARGET = "ultrastar.batch:process_item"
STATUS = "@status "
SKIPPED = "skipped:"


def work_dir(library, key):
    return os.path.join(library, ".work", f"download_{key}")


def process_item(item, log=print):
    """item: dict(url, artist, title, library, key, generate, opts).
    -> chart path, the song folder (generate off or failed to start), or
    'skipped:<reason>'."""
    def status(text):
        log(STATUS + text)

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
    if not item.get("generate") or item.get("opts") is None:
        return final
    status("Generating UltraStar file")
    from . import pipeline
    opts = copy.copy(item["opts"])
    opts.mp3 = os.path.join(final, name + ".mp3")
    opts.out_dir, opts.artist, opts.title, opts.lyrics = library, artist, title, ""
    return pipeline.generate(opts, log)
