"""Find the YouTube video for a song: a yt-dlp search (titles only, nothing is
downloaded), each result scored, the best first.  Results are cached, and a
video picked by hand ("Choose Video...") is remembered for that song.

    m = find("Oasis", "Wonderwall", length=258)
    m["best"]          # {"url", "title", "channel", "duration", "score", "confidence"} or None
    m["candidates"]    # every result, best first
    choose("Oasis", "Wonderwall", m["candidates"][2])   # use another one from now on

Scoring (score(), higher is better): the artist's own channel / VEVO / "Topic"
channel, "official video/audio" in the title, all the song's words in the title,
a length close to the real song's; minus live, cover, karaoke, remix, lyrics,
sped up and so on, unless the song itself is called that ("Live Forever").
"""
import math
import re
import unicodedata

from . import webcache

SEARCH_RESULTS = 6
CACHE_DAYS = 60
CACHE_VERSION = 3          # bump when score() changes, so old picks are re-scored

# word in the video title -> penalty (only if the song's own title hasn't got it)
PENALTIES = {
    "live": 35, "concert": 30, "tour": 15, "festival": 25, "session": 12,
    "unplugged": 25, "acoustic": 15, "rehearsal": 30, "demo": 20,
    "cover": 45, "covers": 45, "karaoke": 45, "instrumental": 45, "backing track": 45,
    "remix": 30, "mix": 10, "edit": 8, "extended": 15, "mashup": 40, "medley": 35,
    "sped up": 45, "slowed": 45, "reverb": 30, "nightcore": 45, "8d": 35,
    "bass boosted": 45, "1 hour": 50, "10 hours": 50, "loop": 30,
    "reaction": 55, "reacts": 55, "tutorial": 55, "lesson": 55, "how to play": 55,
    "guitar": 20, "piano": 20, "drum": 20, "bass cover": 45, "chords": 40,
    "parody": 45, "tribute": 35, "full album": 55, "album": 8, "interview": 50,
    "documentary": 50, "behind the scenes": 45, "making of": 45, "teaser": 40,
    "trailer": 40, "shorts": 40, "tiktok": 30, "lyrics": 6, "lyric": 6,
}
# "Official" in the title is the strongest sign: it is the release the synced
# lyrics are timed to, so it wins over an unlabelled upload on the artist's
# own or "Topic" channel (artist channel 25 + Topic 8 = 33; artist in the
# title 15 + "official" 30 = 45)
GOOD = (("official music video", 40), ("official video", 40), ("official hd video", 40),
        ("official lyric video", 35), ("official audio", 32), ("official", 30),
        ("remastered", 2), ("hd", 1))


def norm(s):
    s = unicodedata.normalize("NFKD", s or "")
    s = "".join(c for c in s if not unicodedata.combining(c)).casefold()
    s = s.replace("&", " and ")
    return re.sub(r"[^\w]+", " ", s).strip()


def _words(s):
    return [w for w in norm(s).split() if w not in ("the", "a", "and", "feat", "ft")]


def _has(text, phrase):
    return re.search(r"(?<!\w)" + re.escape(phrase) + r"(?!\w)", text) is not None


def _main_artist(artist):
    return re.split(r"\s+(?:feat\.?|featuring|ft\.?|with|x|&|and|,)\s+",
                    artist or "", maxsplit=1, flags=re.I)[0]


def score(cand, artist, title, length=0):
    """-> (score, reasons) for one search result {"title", "channel", "duration"}."""
    vt, ch = norm(cand.get("title")), norm(cand.get("channel"))
    want_t, want_a = norm(title), norm(_main_artist(artist))
    s, why = 0, []
    tw = _words(re.sub(r"\(.*?\)|\[.*?\]", " ", title or "")) or _words(title)
    if tw and all(_has(vt, w) for w in tw):
        s += 30
        why.append("title matches")
    elif tw and sum(_has(vt, w) for w in tw) >= max(1, len(tw) - 1):
        s += 12
        why.append("title nearly matches")
    else:
        s -= 25
        why.append("different title")
    aw = _words(_main_artist(artist))
    chan = re.sub(r"\b(?:official|music|topic|tv|records|channel)\b", " ",
                  re.sub(r"vevo$", "", ch)).strip()
    chan_c, art_c = chan.replace(" ", ""), want_a.replace(" ", "")
    if art_c and chan_c and (chan_c == art_c or chan_c == "the" + art_c
                             or art_c == "the" + chan_c):
        s += 25
        why.append("artist's channel")
    elif aw and all(_has(vt, w) for w in aw):
        s += 15
        why.append("artist in title")
    elif aw and all(_has(ch, w) for w in aw):
        s += 10
        why.append("artist in channel")
    if ch.endswith("vevo") or ch.replace(" ", "").endswith("vevo"):
        s += 12
        why.append("VEVO")
    elif ch.endswith(" topic"):
        s += 8
        why.append("official audio channel")
    for phrase, pts in GOOD:
        if _has(vt, phrase):
            s += pts
            why.append(phrase)
            break
    for phrase, pts in PENALTIES.items():
        if _has(vt, phrase) and not _has(want_t, phrase) and not _has(want_a, phrase):
            s -= pts
            why.append(f"-{phrase}")
    dur = cand.get("duration") or 0
    if dur and length:
        diff = abs(dur - length)
        # music videos often add an intro or outro: up to 30 s still counts
        pts = 20 if diff <= 6 else 12 if diff <= 30 else 0 if diff <= 60 else -25
        s += pts
        why.append(f"length {'matches' if pts > 0 else 'off by %ds' % diff}")
    elif dur:
        if dur > 9 * 60 or dur < 80:
            s -= 25
            why.append("odd length")
    views = cand.get("views") or 0
    if views:
        s += min(10, int(math.log10(max(1, views))))
    return s, why


def confidence(points):
    return "High" if points >= 70 else "Medium" if points >= 45 else "Low"


def _ydl(opts):
    from . import video
    return video._ydl(opts)


def search(query, n=SEARCH_RESULTS):
    """yt-dlp YouTube search, titles only -> [{"url", "id", "title", "channel",
    "duration", "views"}]."""
    from yt_dlp.utils import DownloadError

    from .video import _failed
    try:
        with _ydl({"extract_flat": True, "skip_download": True}) as y:
            info = y.extract_info(f"ytsearch{n}:{query}", download=False)
    except DownloadError as e:
        raise _failed(e) from None             # BotCheck: callers stop searching
    out = []
    for e in (info or {}).get("entries") or []:
        if not e or not e.get("id"):
            continue
        c = {"url": f"https://www.youtube.com/watch?v={e['id']}", "id": e["id"],
             "title": e.get("title") or "",
             "channel": e.get("channel") or e.get("uploader") or "",
             "duration": int(e.get("duration") or 0),
             "views": int(e.get("view_count") or 0)}
        if e.get("age_limit"):            # the search says so (not always given)
            c["age_limit"] = int(e["age_limit"])
        out.append(c)
    return out


RESTRICTED = "yt_age_restricted"      # webcache: videos found to need a signed-in adult


def video_id(url):
    m = re.search(r"(?:v=|youtu\.be/|shorts/)([\w-]{6,})", url or "")
    return m.group(1) if m else (url or "")


def mark_restricted(url):
    """Remember that YouTube wants a signed-in adult for this video: later
    searches rank it out (no download, no Better Video suggestion)."""
    webcache.put(RESTRICTED, video_id(url), True)


def is_restricted(cand):
    """Age-restricted: the search said so (age_limit >= 18) or a download found out.
    Never when the user's YouTube login is used (it can open them)."""
    from .video import cookie_browser
    if cookie_browser():
        return False
    return (cand.get("age_limit") or 0) >= 18 or bool(
        webcache.get(RESTRICTED, video_id(cand.get("url", ""))))


def next_match(artist, title, tried=(), length=0):
    """The best candidate for the song that isn't age-restricted, scores above
    0 (the same rule as find's best) and isn't one of the urls tried; None."""
    for c in find(artist, title, length)["candidates"]:
        if c["score"] > 0 and not c.get("age_restricted") and c["url"] not in tried:
            return c
    return None


def cache_key(artist, title):
    return f"{norm(artist)}|{norm(title)}"


def rank(cands, artist, title, length=0):
    out = []
    for c in cands:
        pts, why = score(c, artist, title, length)
        out.append(dict(c, score=pts, confidence=confidence(pts), why=", ".join(why)))
    out.sort(key=lambda c: -c["score"])
    return out


def find(artist, title, length=0, use_cache=True):
    """-> {"best": candidate or None, "candidates": [...], "chosen": bool}."""
    key = cache_key(artist, title)
    hit = webcache.get("youtube", key, CACHE_DAYS * 24 * 3600) if use_cache else None
    if not (hit and hit.get("v") == CACHE_VERSION and hit.get("candidates") is not None):
        prev = webcache.get("youtube", key) or {}
        cands = rank(search(f"{_main_artist(artist)} {title} official"), artist, title, length)
        hit = {"v": CACHE_VERSION, "candidates": cands, "chosen": prev.get("chosen"),
               "chosen_cand": prev.get("chosen_cand")}
        webcache.put("youtube", key, hit)
    cands = [dict(c, age_restricted=is_restricted(c)) for c in hit["candidates"]]
    chosen = next((c for c in cands if c["url"] == hit.get("chosen")), None)
    if chosen is None and hit.get("chosen_cand"):
        chosen = hit["chosen_cand"]
    best = chosen or next((c for c in cands if c["score"] > 0 and not c["age_restricted"]),
                          None)
    return {"best": best, "candidates": cands, "chosen": chosen is not None}


def choose(artist, title, cand):
    """Remember a hand-picked video for this song."""
    key = cache_key(artist, title)
    hit = webcache.get("youtube", key) or {"v": CACHE_VERSION, "candidates": []}
    hit["chosen"] = cand["url"]
    hit["chosen_cand"] = cand
    webcache.put("youtube", key, hit)
