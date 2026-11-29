"""Song metadata: audio tags, title cleanup, header tags, cover art and video."""
import os
import re
import shutil

from .chart import read_header


def clean_title(artist, title):
    """Strip a leading 'Artist - ' from the title (tags often include it)."""
    if not artist or not title:
        return title
    pat = r"^\s*" + re.escape(artist.strip()) + r"\s*[-\u2013\u2014:]\s*"
    cleaned = re.sub(pat, "", title, count=1, flags=re.IGNORECASE)
    return cleaned.strip() or title


def guess_artist_title(path, meta=None):
    """Best guess at (artist, title) for an audio file: its tags first, then
    an "Artist - Title" file name, then an "Artist - Title" folder name.
    The title never repeats the artist ("Oasis - Wonderwall" -> "Wonderwall")."""
    meta = read_tags(path) if meta is None else meta
    base = os.path.splitext(os.path.basename(path))[0].strip()
    folder = os.path.basename(os.path.dirname(os.path.abspath(path))).strip()
    named = next((n.split(" - ", 1) for n in (base, folder) if " - " in n), None)
    artist = meta.get("artist") or (named[0].strip() if named else "Unknown")
    title = meta.get("title") or (named[1].strip() if named else base)
    return artist, clean_title(artist, title)


def read_tags(path):
    meta = {}
    try:
        import mutagen
        f = mutagen.File(path, easy=True)
        if f:
            for k, dst in (("title", "title"), ("artist", "artist"),
                           ("genre", "genre"), ("date", "year")):
                if f.get(k):
                    meta[dst] = str(f[k][0])[:4] if k == "date" else str(f[k][0])
    except Exception:
        pass
    if meta.get("title") and meta.get("artist"):
        meta["title"] = clean_title(meta["artist"], meta["title"])
    return meta


IMAGE_EXT = (".jpg", ".jpeg", ".png")
VIDEO_EXT = (".mp4", ".avi", ".mkv", ".webm", ".mpg", ".mpeg", ".divx", ".flv", ".mov", ".m4v")
CARRY_TAGS = ("EDITION", "GENRE", "YEAR", "CREATOR", "COVER", "BACKGROUND", "VIDEO",
              "VIDEOGAP", "START", "END", "PREVIEWSTART")
FILE_TAGS = ("COVER", "BACKGROUND", "VIDEO")


def _same_song(hdr, artist, title):
    a = hdr.get("ARTIST", "").casefold().strip()
    t = clean_title(hdr.get("ARTIST", ""), hdr.get("TITLE", "")).casefold().strip()
    return a == artist.casefold().strip() and t == title.casefold().strip()


def _embedded_cover(mp3):
    """(bytes, ext) of cover art embedded in the audio file, or None."""
    try:
        import mutagen
        f = mutagen.File(mp3)
        if f is None or f.tags is None:
            return None
        if hasattr(f.tags, "getall"):                       # ID3 (mp3)
            pics = f.tags.getall("APIC")
            if pics:
                pic = next((p for p in pics if getattr(p, "type", 0) == 3), pics[0])
                return pic.data, ".png" if "png" in (pic.mime or "") else ".jpg"
        if getattr(f, "pictures", None):                    # FLAC
            pic = f.pictures[0]
            return pic.data, ".png" if "png" in (pic.mime or "") else ".jpg"
        covr = f.tags.get("covr") if hasattr(f.tags, "get") else None   # MP4/M4A
        if covr:
            return bytes(covr[0]), ".png" if getattr(covr[0], "imageformat", 0) == 14 else ".jpg"
    except Exception:
        return None
    return None


def collect_tags(mp3, out, name, own_txt, artist, title, log):
    """Header tags the bare pipeline can't know: carried over from an existing
    chart of the same song in the output folder (e.g. a hand-made one), plus
    cover art and video found next to the song (copied into the output
    folder) or embedded in the audio file."""
    tags = {}
    donors = []
    for fn in sorted(os.listdir(out)):
        p = os.path.join(out, fn)
        if not fn.lower().endswith(".txt") or not os.path.isfile(p):
            continue
        hdr = read_header(p)
        if hdr and _same_song(hdr, artist, title):
            is_own = os.path.abspath(p) == os.path.abspath(own_txt)
            donors.append((is_own, -sum(k in hdr for k in CARRY_TAGS), fn, hdr))
    for _, _, fn, hdr in sorted(donors):
        for k in CARRY_TAGS:
            v = hdr.get(k)
            if not v or k in tags:
                continue
            if k in FILE_TAGS and not os.path.isfile(os.path.join(out, v)):
                continue
            tags[k] = v
    if donors and tags:
        log(f"  header tags carried over from {sorted(donors)[0][2]}: {', '.join(tags)}")

    src_dir = os.path.dirname(os.path.abspath(mp3))
    base = os.path.splitext(os.path.basename(mp3))[0]

    def find(exts, stems):
        for d in (out, src_dir):
            for stem in stems:
                for ext in exts:
                    for e in (ext, ext.upper()):
                        p = os.path.join(d, stem + e)
                        if os.path.isfile(p):
                            return p
        return None

    def bring(p, suffix=""):
        """Copy p into the output folder as '<name><suffix><ext>'; return its file name."""
        dst = os.path.join(out, name + suffix + os.path.splitext(p)[1].lower())
        if os.path.abspath(os.path.dirname(p)) == os.path.abspath(out):
            return os.path.basename(p)
        if not os.path.exists(dst):
            log(f"  copying {os.path.basename(p)} into the song folder")
            shutil.copyfile(p, dst)
        return os.path.basename(dst)

    if "COVER" not in tags:
        p = find(IMAGE_EXT, (name, base, name + " [CO]", base + " [CO]",
                             "cover", "folder", "front", "Cover", "Folder", "Front"))
        if p:
            tags["COVER"] = bring(p)
        else:
            art = _embedded_cover(mp3)
            if art:
                fn = name + art[1]
                with open(os.path.join(out, fn), "wb") as f:
                    f.write(art[0])
                tags["COVER"] = fn
                log("  cover art taken from the audio file's tags")
    if "BACKGROUND" not in tags:
        p = find(IMAGE_EXT, (name + " [BG]", base + " [BG]"))
        if p:
            tags["BACKGROUND"] = bring(p, " [BG]")     # not over the cover's name
    if "VIDEO" not in tags:
        p = find(VIDEO_EXT, (name, base))
        if p:
            tags["VIDEO"] = bring(p)
            tags.setdefault("VIDEOGAP", "0")
    return tags
