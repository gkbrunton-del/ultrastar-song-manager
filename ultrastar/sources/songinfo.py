"""Year and genre for a song, looked up online.

iTunes Search gives the genre and release dates; MusicBrainz gives the
recording's *first* release date, which is the original year even when the
only albums on iTunes are remasters or compilations.  The earliest year found
across matching results wins; genre comes from iTunes (MusicBrainz tags as a
fallback).

    info = lookup("Oasis", "Wonderwall")   # {"year": "1995", "genre": "Rock", "source": "..."}
"""
import json
import re
import urllib.parse
from collections import Counter

from .cover import _norm, fetch, fetch_musicbrainz


def _same(a, b):
    a, b = _norm(a), _norm(b)
    return bool(a) and (a == b or a.startswith(b + " ") or b.startswith(a + " "))


def _year(date):
    m = re.match(r"(\d{4})", date or "")
    return m.group(1) if m and 1900 < int(m.group(1)) < 2100 else ""


def parse_itunes(data, artist, title):
    """-> (earliest year, most common genre) among results by this artist with this title."""
    rows = [r for r in json.loads(data).get("results", [])
            if _same(r.get("artistName"), artist) and _same(r.get("trackName"), title)]
    years = [y for y in (_year(r.get("releaseDate")) for r in rows) if y]
    genres = Counter(r.get("primaryGenreName") for r in rows if r.get("primaryGenreName"))
    return (min(years) if years else ""), (genres.most_common(1)[0][0] if genres else "")


def parse_musicbrainz(data, artist, title):
    """-> (earliest first-release year, top tag) of matching recordings."""
    years, tags = [], Counter()
    for rec in json.loads(data).get("recordings", []):
        credit = " ".join(c.get("name", "") + c.get("joinphrase", "")
                          for c in rec.get("artist-credit", []))
        if not (_same(rec.get("title"), title) and _same(credit, artist)):
            continue
        if (rec.get("score") or 100) < 80:
            continue
        y = _year(rec.get("first-release-date"))
        if y:
            years.append(y)
        for t in rec.get("tags", []):
            tags[t.get("name", "").title()] += t.get("count", 1)
    return (min(years) if years else ""), (tags.most_common(1)[0][0] if tags else "")


def lookup(artist, title, log=lambda m: None):
    """-> {"year", "genre", "source"} ('' where nothing was found)."""
    found, failed = {}, []
    try:
        q = urllib.parse.urlencode({"term": f"{artist} {title}", "entity": "song",
                                    "media": "music", "limit": 25})
        found["iTunes"] = parse_itunes(fetch("https://itunes.apple.com/search?" + q),
                                       artist, title)
    except Exception as e:
        failed.append(f"iTunes ({e})")
    try:
        q = f'recording:"{title}" AND artist:"{artist}"'
        url = ("https://musicbrainz.org/ws/2/recording?" +
               urllib.parse.urlencode({"query": q, "fmt": "json", "limit": 25}))
        found["MusicBrainz"] = parse_musicbrainz(fetch_musicbrainz(url), artist, title)
    except Exception as e:
        failed.append(f"MusicBrainz ({e})")
    years = [(y, src) for src, (y, _g) in found.items() if y]
    year, ysrc = min(years) if years else ("", "")
    genre, gsrc = next(((g, src) for src in ("iTunes", "MusicBrainz")
                        for g in [found.get(src, ("", ""))[1]] if g), ("", ""))
    if failed:
        log(("  (note: " if (year or genre) else "  year/genre lookup failed: ")
            + ", ".join(failed) + (")" if (year or genre) else ""))
    src = ", ".join(sorted({s for s in (ysrc, gsrc) if s}))
    return {"year": year, "genre": genre, "source": src}
