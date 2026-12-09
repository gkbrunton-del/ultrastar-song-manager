"""Better video check: is there a YouTube video for a song that matches at
least as well as the one in the library and has a taller picture?  Run on
demand for chosen songs (a YouTube search per song is too slow for a whole
library inside the Health Check).  Nothing is downloaded or changed here:
the Inventory's results window queues the replacements (app.queue_repair).

    r = check_song(entry)        # -> Result (r.better: the candidate or None)
    remember_source(folder, url, info)   # batch.py, after a video download

How the current video is scored: the video a song's folder was downloaded
from is remembered from now on (remember_source, by batch.py; webcache
"video_source"); before that, the video picked by hand in Music Search
(ytmatch's "chosen") stands in.  That video is scored by ytmatch.score like
any candidate, and a candidate must score at least as much.  When nothing is
known about the current video, a candidate needs a high score (HIGH_SCORE,
ytmatch's "High").  A candidate also has to be about as long as the song's
music (LENGTH_TOL) and offer a taller picture than the current video, counted
up to what a download fetches (MAX_HEIGHT).  No Tk."""
import os
from dataclasses import dataclass, field

HIGH_SCORE = 70            # ytmatch.confidence "High"
LENGTH_TOL = 6             # seconds between the candidate and the song's music
MAX_HEIGHT = 1080          # sources/video.FORMAT fetches at most 1080p
HEIGHT_CACHE_DAYS = 30


@dataclass
class Result:
    entry: object
    height: int = 0               # current video's picture height (0 = unknown)
    score: object = None          # current video's match score (None = unknown)
    better: dict = None           # the candidate (ytmatch fields + "height") or None
    note: str = ""                # why there is none (no video, already 1080p...)
    video_len: float = 0          # current video's length (s), 0 = unknown
    music_len: float = 0          # the song's mp3 length (s), 0 = unknown
    source: dict = field(default_factory=dict)


LEVELS = (("High", 70), ("Medium", 45), ("Low", None))     # ytmatch.confidence

MATCH_HELP = (
    "How well a YouTube video fits the song, as the app scores every search result:\n"
    "  + all the title's words in the video title (30), the artist's own channel (25)\n"
    "    or the artist in the title (15), a VEVO / official audio channel (12 / 8)\n"
    "  + 'official video' / 'official audio' in the title (up to 40)\n"
    "  + a length close to the song's music (20 within 6 s), views (up to 10)\n"
    "  - live, cover, karaoke, remix, lyrics, sped up... (unless the song is called so)\n"
    f"High = {LEVELS[0][1]} or more, Medium = {LEVELS[1][1]}-{LEVELS[0][1] - 1}, "
    "Low = below.\n\n"
    "A video is listed only when it matches at least as well as your current video "
    "(High when that isn't known), is within 6 s of the song's music and has a sharper "
    "picture.")
CURRENT_HELP = (
    "How well the video you have now matches, scored the same way.\n"
    "Not recorded: the app didn't keep which YouTube video this song's video came "
    "from (songs downloaded before this version, or added by hand), so a better "
    "one must score High.  Videos downloaded from now on are remembered.")


def match_text(score):
    """'High (123)' for a score, 'Not recorded' for None."""
    if score is None:
        return "Not recorded"
    from .sources.ytmatch import confidence
    return f"{confidence(score)} ({score})"


def _key(folder):
    return os.path.normcase(os.path.abspath(folder))


def remember_source(folder, url, info=None):
    """Remember which video a song folder's video came from (title, channel
    and length too, so it can be scored later).  Never fails a download."""
    try:
        from .sources import webcache
        info = info or {}
        webcache.put("video_source", _key(folder), {
            "url": url, "title": info.get("title") or "",
            "channel": info.get("channel") or info.get("uploader") or "",
            "duration": int(info.get("duration") or 0),
            "height": int(info.get("height") or 0)})
    except Exception:                    # noqa: BLE001 - only a hint for later checks
        pass


def current_source(e):
    """-> the remembered source of the song's video ({url, title, channel,
    duration}), else the video picked by hand for the song, else None."""
    from .sources import webcache, ytmatch
    got = webcache.get("video_source", _key(e.folder))
    if got and got.get("url"):
        return dict(got, how="remembered download")
    hit = webcache.get("youtube", ytmatch.cache_key(e.artist, e.title)) or {}
    cand = hit.get("chosen_cand")
    if cand and cand.get("url"):
        return dict(cand, how="picked in Music Search")
    return None


def candidate_height(url):
    """Tallest picture a YouTube video offers (cached; no download)."""
    from .sources import video, webcache
    hit = webcache.get("ytheight", url, HEIGHT_CACHE_DAYS * 24 * 3600)
    if hit is not None:
        return int(hit)
    h = video.max_height(url)
    webcache.put("ytheight", url, int(h))
    return int(h)


def music_length(e):
    from .health import audio_length
    return audio_length(e.mp3) if e.mp3 else None


def check_song(e, find=None, height_of=None, probe=None):
    """-> Result for one library.SongEntry.  find / height_of / probe stand
    in for ytmatch.find, candidate_height and audio_extract.probe_video."""
    from .sources import audio_extract, video, ytmatch
    find = find or ytmatch.find
    height_of = height_of or candidate_height
    probe = probe or audio_extract.probe_video
    r = Result(e)
    if not e.video:
        r.note = "no video (Repair gets one)"
        return r
    h, vlen = probe(e.video)
    r.height, r.video_len = int(h or 0), float(vlen or 0)
    if not r.height:
        r.note = "couldn't read the video's size"
        return r
    if r.height >= MAX_HEIGHT:
        r.note = f"already {r.height}p"
        return r
    r.music_len = float(music_length(e) or 0)
    length = r.music_len or vlen or 0
    src = current_source(e)
    if src:
        r.source = src
        r.score = ytmatch.score(src, e.artist, e.title, length)[0]
    need = r.score if r.score is not None else HIGH_SCORE
    cands = ytmatch.rank(find(e.artist, e.title, length=length).get("candidates") or [],
                         e.artist, e.title, length)
    for c in cands:
        if c["score"] < need:
            break
        if src and c.get("url") == src.get("url"):
            continue
        if c.get("age_restricted") or ytmatch.is_restricted(c):
            continue                     # can't be downloaded without signing in
        if length and abs((c.get("duration") or 0) - length) > LENGTH_TOL:
            continue
        try:
            ch = min(int(height_of(c["url"]) or 0), MAX_HEIGHT)
        except video.AgeRestricted:
            ytmatch.mark_restricted(c["url"])
            continue
        if ch > r.height:
            r.better = dict(c, height=ch)
            return r
    r.note = "no better video found"
    return r


def check_songs(entries, report=lambda r: None, stop=None, check=None, **kw):
    """check_song (or check) for each song, report(Result) after each one;
    stop: an object with is_set() (threading.Event) that ends the run early.  One
    song's error doesn't stop the rest (its Result.note says it).
    -> [Result]."""
    out = []
    for e in entries:
        if stop is not None and stop.is_set():
            break
        try:
            r = (check or check_song)(e, **kw)
        except Exception as err:             # noqa: BLE001 - shown in the results
            r = Result(e, note=f"failed: {(str(err).splitlines() or [type(err).__name__])[0]}")
            from .sources.video import BotCheck
            if isinstance(err, BotCheck):    # YouTube is throttling: asking more makes it worse
                out.append(r)
                report(r)
                break
        out.append(r)
        report(r)
    return out
