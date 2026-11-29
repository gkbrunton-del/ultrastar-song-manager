"""Cover pictures from the internet: iTunes Search (fast, 600x600 album art,
no key) and MusicBrainz + Cover Art Archive (fallback / more choice).

    cands = search_covers("Oasis", "Wonderwall")    # [Candidate]
    save_cover(cands[0].url, "C:/.../Oasis - Wonderwall.jpg")
"""
import io
import json
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass

# MusicBrainz asks for a descriptive "AppName/version ( contact )" agent
USER_AGENT = "UltraStarMaker/1.0 ( personal karaoke library tool )"
TIMEOUT = 15
MB_INTERVAL = 1.1          # MusicBrainz allows 1 request per second per client
_mb = {"last": 0.0, "lock": threading.Lock()}


@dataclass
class Candidate:
    url: str            # full-size picture
    thumb: str          # small picture for the chooser
    label: str          # "Album (1995)"
    source: str         # "iTunes" / "MusicBrainz" / "YouTube"


def fetch(url, timeout=TIMEOUT):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as r:   # noqa: S310 - https only
        return r.read()


def fetch_musicbrainz(url, tries=3, sleep=time.sleep):
    """fetch() for musicbrainz.org: at most one request a second (shared by
    all threads), and a short back-off retry when the server says it is busy
    (503 = rate limited / overloaded)."""
    for n in range(tries):
        with _mb["lock"]:
            wait = _mb["last"] + MB_INTERVAL - time.monotonic()
            if wait > 0:
                sleep(wait)
            _mb["last"] = time.monotonic()
        try:
            return fetch(url)
        except urllib.error.HTTPError as e:
            if e.code not in (502, 503) or n == tries - 1:
                raise
            sleep(2 ** n)                      # 1 s, 2 s


def _norm(s):
    s = re.sub(r"\(.*?\)|\[.*?\]", " ", (s or "").casefold())
    return re.sub(r"[^\w]+", " ", s).strip()


def parse_itunes(data, artist, title):
    """iTunes Search JSON -> [Candidate], best matches first."""
    out, seen = [], set()
    want_a, want_t = _norm(artist), _norm(title)
    rows = json.loads(data).get("results", [])

    def score(r):
        a, t = _norm(r.get("artistName")), _norm(r.get("trackName"))
        album = (r.get("collectionName") or "").casefold()
        return (-(a == want_a) - (t == want_t) - (want_a in a) * 0.5,
                ("live" in album) + ("greatest" in album or "best of" in album) * 0.5)
    for r in sorted(rows, key=score):
        art = r.get("artworkUrl100")
        if not art:
            continue
        big = re.sub(r"/\d+x\d+bb\.", "/600x600bb.", art)
        if big in seen:
            continue
        seen.add(big)
        year = (r.get("releaseDate") or "")[:4]
        label = r.get("collectionName") or r.get("trackName") or "?"
        out.append(Candidate(big, art, f"{label} ({year})" if year else label, "iTunes"))
    return out


def search_itunes(artist, title, limit=12):
    q = urllib.parse.urlencode({"term": f"{artist} {title}", "entity": "song",
                                "media": "music", "limit": limit})
    return parse_itunes(fetch("https://itunes.apple.com/search?" + q), artist, title)


def parse_musicbrainz(data):
    """MusicBrainz recording search JSON -> [Candidate] (Cover Art Archive
    front pictures of the releases, albums first, one per release group)."""
    out, groups = [], set()
    rels = []
    for rec in json.loads(data).get("recordings", []):
        for rel in rec.get("releases", []):
            rg = rel.get("release-group", {})
            kind = rg.get("primary-type") or ""
            rels.append(((kind != "Album", rel.get("status") != "Official",
                          rel.get("date") or "9999"), rel, rg))
    for _, rel, rg in sorted(rels, key=lambda x: x[0]):
        key = rg.get("id") or rel.get("id")
        if key in groups:
            continue
        groups.add(key)
        base = f"https://coverartarchive.org/release/{rel['id']}/front"
        year = (rel.get("date") or "")[:4]
        label = rel.get("title") or "?"
        out.append(Candidate(base + "-500", base + "-250",
                             f"{label} ({year})" if year else label, "MusicBrainz"))
    return out


def search_musicbrainz(artist, title, limit=10):
    q = f'recording:"{title}" AND artist:"{artist}"'
    url = ("https://musicbrainz.org/ws/2/recording?" +
           urllib.parse.urlencode({"query": q, "fmt": "json", "limit": limit}))
    return parse_musicbrainz(fetch_musicbrainz(url))


def search_covers(artist, title, log=lambda m: None, max_results=8):
    """iTunes first, then MusicBrainz.  A source that fails is skipped; that
    is only logged as a problem when no source found anything."""
    out, failed = [], []
    for name, fn in (("iTunes", search_itunes), ("MusicBrainz", search_musicbrainz)):
        try:
            out += fn(artist, title)
        except Exception as e:                      # offline, busy, rate limited...
            failed.append(f"{name} ({e})")
    if failed:
        if out:
            log(f"  (note: {', '.join(failed)} didn't answer; used the other source)")
        else:
            log(f"  cover search failed: {', '.join(failed)}")
    return out[:max_results]


def to_jpeg(data, square=False, max_size=1000):
    """Picture bytes -> JPEG bytes (needs Pillow for anything but a JPEG).
    square=True centre-crops (for a 16:9 video thumbnail)."""
    try:
        from PIL import Image
    except ImportError:
        if data[:3] == b"\xff\xd8\xff" and not square:
            return data
        raise RuntimeError("Pillow is needed to convert the cover (pip install pillow)") from None
    im = Image.open(io.BytesIO(data))
    im = im.convert("RGB")
    if square and im.width != im.height:
        s = min(im.size)
        left, top = (im.width - s) // 2, (im.height - s) // 2
        im = im.crop((left, top, left + s, top + s))
    if max(im.size) > max_size:
        im.thumbnail((max_size, max_size))
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=92)
    return buf.getvalue()


def save_cover(url_or_bytes, dst, square=False):
    """Download (or take) a picture and write it to dst as a JPEG. -> dst"""
    data = url_or_bytes if isinstance(url_or_bytes, bytes) else fetch(url_or_bytes)
    data = to_jpeg(data, square=square)
    tmp = dst + ".part"
    with open(tmp, "wb") as f:
        f.write(data)
    os.replace(tmp, dst)
    return dst


def auto_cover(artist, title, dst, fallback_url="", log=lambda m: None):
    """Save the best cover found online to dst (the top search result, else
    fallback_url, e.g. the video's thumbnail, centre-cropped square).
    -> (dst, label) or (None, reason)."""
    for c in search_covers(artist, title, log):
        try:
            save_cover(c.url, dst)
            return dst, f"{c.source}: {c.label}"
        except Exception as e:                  # e.g. no front picture at the archive
            log(f"  cover {c.label} ({c.source}) couldn't be used: {e}")
    if fallback_url:
        try:
            save_cover(fallback_url, dst, square=True)
            return dst, "video thumbnail"
        except Exception as e:
            log(f"  video thumbnail couldn't be used: {e}")
    return None, "no cover found"
