"""Lists of "top" songs from trusted sites, for the Music Search tab.

Every function returns rows: dicts with "rank", "artist", "title", "year"
(str, may be ''), "length" (seconds, 0 = unknown) and "source".

- Wikipedia (no key, CC BY-SA): Billboard Year-End Hot 100 for a year, a
  whole decade of them merged, and the UK Singles Chart number ones by decade.
- Last.fm (free API key, personal non-commercial use): top songs for a tag
  (genre, decade, mood: "britpop", "80s", "singalong"...) and the global chart.
- ListenBrainz (open data, no key): an artist's most played songs.
- KaraFun (public web page, no API): the most sung karaoke songs.  A web page
  can change, so this one is the most likely to need fixing one day.

Results are cached (sources/webcache.py): a past year's chart never changes,
the live charts are kept for a day.
"""
import datetime
import html
import json
import re
import threading
import time
import urllib.error
import urllib.parse
from html.parser import HTMLParser

from . import webcache
from .cover import fetch, fetch_musicbrainz

DAY = 24 * 3600
WIKI_INTERVAL = 1.0          # Wikipedia answers 429 to quick bursts: one page a second
WIKI_TRIES = 4
_wiki = {"last": 0.0, "lock": threading.Lock()}
FOREVER = None
WIKI_API = "https://en.wikipedia.org/w/api.php"
LASTFM_API = "https://ws.audioscrobbler.com/2.0/"
LISTENBRAINZ = "https://api.listenbrainz.org/1/popularity/top-recordings-for-artist/"
LISTENBRAINZ_VALIDATE = "https://api.listenbrainz.org/1/validate-token"
LB_TRIES = 3              # ListenBrainz: 30 requests per few seconds, then 429
KARAFUN = "https://www.karafun.com"
FIRST_BILLBOARD = 1959            # first Billboard Year-End Hot 100
DECADES = [f"{d}s" for d in range(1950, 2030, 10)]
# KaraFun playlists (name -> path); see https://www.karafun.com/karaoke/best-karaoke/
KARAFUN_LISTS = {
    "Most sung right now": "/karaoke/best-karaoke/",
    "Global top 100": "/karaoke/playlist/global-top-100/",
    "Top UK": "/karaoke/playlist/top-uk-23/",
    "Top 80s": "/karaoke/playlist/top-80-s-139/",
    "Top 90s": "/karaoke/playlist/top-90-s-138/",
}
# offered in the tag box; any Last.fm tag can be typed
TAGS = ["rock", "pop", "britpop", "indie", "alternative", "classic rock", "punk",
        "metal", "hip-hop", "rnb", "soul", "funk", "disco", "dance", "electronic",
        "country", "folk", "reggae", "jazz", "blues", "musicals", "soundtrack",
        "60s", "70s", "80s", "90s", "00s", "10s", "singalong", "party", "love",
        "female vocalists", "male vocalists", "christmas", "eurovision", "one hit wonders"]


# Last.fm tags that are genres, as they go in #GENRE (others - decades, moods,
# "female vocalists" - say nothing about the genre and are looked up instead)
GENRE_TAGS = {"rock": "Rock", "pop": "Pop", "britpop": "Britpop", "indie": "Indie",
              "alternative": "Alternative", "classic rock": "Classic Rock", "punk": "Punk",
              "metal": "Metal", "hip-hop": "Hip-Hop", "hip hop": "Hip-Hop", "rap": "Rap",
              "rnb": "R&B", "r&b": "R&B", "soul": "Soul", "funk": "Funk", "disco": "Disco",
              "dance": "Dance", "electronic": "Electronic", "country": "Country",
              "folk": "Folk", "reggae": "Reggae", "jazz": "Jazz", "blues": "Blues",
              "musicals": "Musicals", "soundtrack": "Soundtrack", "grunge": "Grunge",
              "new wave": "New Wave", "synthpop": "Synthpop", "hard rock": "Hard Rock",
              "indie rock": "Indie Rock", "pop rock": "Pop Rock", "punk rock": "Punk Rock",
              "heavy metal": "Heavy Metal", "eurovision": "Eurovision", "ska": "Ska",
              "gospel": "Gospel", "latin": "Latin", "k-pop": "K-Pop", "emo": "Emo",
              "motown": "Motown", "rock n roll": "Rock & Roll", "rockabilly": "Rockabilly"}


def tag_genre(tag):
    """A Last.fm tag as a #GENRE value, or '' when the tag isn't a genre."""
    return GENRE_TAGS.get((tag or "").strip().casefold(), "")


class SourceError(Exception):
    """A site answered, but not with a list (unknown page, bad key...)."""


def last_full_year(today=None):
    """Year-end charts come out in December: last year's is the newest one."""
    return (today or datetime.date.today()).year - 1


def row(rank, artist, title, year="", length=0, source=""):
    return {"rank": rank, "artist": artist, "title": title, "year": str(year or ""),
            "length": int(length or 0), "source": source}


def _cached(key, max_age, make):
    hit = webcache.get("charts", key, max_age)
    if hit is not None:
        return hit
    rows = make()
    if rows:
        webcache.put("charts", key, rows)
    return rows


def _json(data):
    try:
        return json.loads(data)
    except ValueError as e:
        raise SourceError(f"the site's answer wasn't readable ({e})") from None


# ------------------------------------------------------------ tidying ---
_FEAT = re.compile(r"\s*\b(?:featuring|feat\.?|ft\.?)\s+", re.IGNORECASE)


def clean_title(t):
    t = html.unescape(t or "").strip()
    t = re.sub(r"\[[^\]]{0,12}\]", "", t)               # footnote marks [1] [a] [note 2]
    if "\" / \"" in t or "\"/\"" in t:                    # double A-side: keep the first
        t = re.split(r"\"\s*/\s*\"", t)[0]
    t = t.strip().strip("\"“”‘’'").strip()
    return re.sub(r"\s+", " ", t)


def clean_artist(a):
    a = html.unescape(a or "").strip()
    a = re.sub(r"\[[^\]]{0,12}\]", "", a)
    a = _FEAT.sub(" feat. ", a)
    return re.sub(r"\s+", " ", a).strip(" ,")


# ---------------------------------------------------------- Wikipedia ---
class _Tables(HTMLParser):
    """Every <table class="wikitable"> as rows of cells: (text, colspan, rowspan,
    is_header).  Footnotes, hidden sort keys and nested tables are left out."""

    SKIP_CLASSES = ("reference", "sortkey", "mw-ref", "noprint")

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.tables, self.depth, self.skip = [], 0, []
        self.cell = None
        self.tag_stack = []
        self.heading = ""
        self.in_heading = False

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        cls = a.get("class") or ""
        if tag in ("h2", "h3", "h4") and not self.depth:
            self.in_heading, self.heading = True, ""
        if tag == "table":
            self.depth += 1
            if self.depth == 1:
                self.tables.append({"rows": [], "wiki": "wikitable" in cls,
                                    "heading": self.heading.strip()})
            return
        if self.depth != 1:
            return
        void = tag in ("br", "img", "hr", "meta", "link", "wbr", "input")
        hidden = ("display:none" in (a.get("style") or "").replace(" ", "")
                  or any(c in cls.split() for c in self.SKIP_CLASSES)
                  or tag in ("style", "script"))
        if not void:
            self.tag_stack.append(tag)
            self.skip.append(hidden)
        if tag == "tr":
            self.tables[-1]["rows"].append([])
        elif tag in ("td", "th") and self.tables[-1]["rows"]:
            self.cell = {"text": "", "colspan": _int(a.get("colspan")),
                         "rowspan": _int(a.get("rowspan")), "th": tag == "th"}
        elif tag == "br" and self.cell is not None:
            self.cell["text"] += " "

    def handle_endtag(self, tag):
        if tag in ("h2", "h3", "h4"):
            self.in_heading = False
        if tag == "table":
            self.depth -= 1
            return
        if self.depth != 1:
            return
        if tag in self.tag_stack:            # close up to the matching tag
            while self.tag_stack:
                t = self.tag_stack.pop()
                self.skip.pop()
                if t == tag:
                    break
        if tag in ("td", "th") and self.cell is not None:
            self.tables[-1]["rows"][-1].append(self.cell)
            self.cell = None

    def handle_data(self, data):
        if self.in_heading:
            self.heading += data
        if self.depth == 1 and self.cell is not None and not any(self.skip):
            self.cell["text"] += data


def _int(v):
    try:
        return max(1, int(str(v).strip()))
    except (TypeError, ValueError):
        return 1


def _grid(rows):
    """Cells with rowspan/colspan -> a plain grid of [(text, is_header)]."""
    out, carry = [], {}                       # carry: col -> [rows left, cell]
    for cells in rows:
        line = {}
        for col, (left, cell) in list(carry.items()):
            line[col] = (cell["text"], cell["th"])
            if left <= 1:
                del carry[col]
            else:
                carry[col] = [left - 1, cell]
        col = 0
        for cell in cells:
            while col in line:
                col += 1
            for k in range(cell["colspan"]):
                line[col + k] = (cell["text"], cell["th"])
                if cell["rowspan"] > 1:
                    carry[col + k] = [cell["rowspan"] - 1, cell]
            col += cell["colspan"]
        width = max(line) + 1 if line else 0
        out.append([(re.sub(r"\s+", " ", line.get(i, ("", False))[0]).strip(),
                     line.get(i, ("", False))[1]) for i in range(width)])
    return out


_TITLE_COL = re.compile(r"^(?:title|single|song|songs?\s*title|single\s*title)s?\b", re.I)
_ARTIST_COL = re.compile(r"^(?:artist|artists|artist\(s\)|performer)", re.I)
_RANK_COL = re.compile(r"^(?:no\.?|#|pos\.?|position|rank)$", re.I)
_DATE_COL = re.compile(r"date", re.I)
_YEAR_COL = re.compile(r"^year", re.I)


def parse_wiki_tables(page_html):
    """Song tables on a rendered Wikipedia page -> [{"rank", "artist", "title",
    "year", "heading"}] in page order.  A table counts when its header row names
    a title/single/song column and an artist column."""
    p = _Tables()
    p.feed(page_html)
    found = []
    for t in p.tables:
        if not t["wiki"] or not t["rows"]:
            continue
        grid = _grid(t["rows"])
        head_i = next((i for i, r in enumerate(grid[:3])
                       if any(_TITLE_COL.match(c) for c, _ in r)
                       and any(_ARTIST_COL.match(c) for c, _ in r)), None)
        if head_i is None:
            continue
        head = [c for c, _ in grid[head_i]]
        ti = next(i for i, c in enumerate(head) if _TITLE_COL.match(c))
        ai = next(i for i, c in enumerate(head) if _ARTIST_COL.match(c))
        ri = next((i for i, c in enumerate(head) if _RANK_COL.match(c)), None)
        di = next((i for i, c in enumerate(head) if _DATE_COL.search(c)),
                  next((i for i, c in enumerate(head) if _YEAR_COL.match(c)), None))
        year_of_table = (re.search(r"\b(19|20)\d\d\b", t["heading"]) or [""])[0]
        for r in grid[head_i + 1:]:
            if len(r) <= max(ti, ai) or all(th for _, th in r):
                continue
            title, artist = clean_title(r[ti][0]), clean_artist(r[ai][0])
            if not title or not artist or title.casefold() == head[ti].casefold():
                continue
            rank = None
            if ri is not None and ri < len(r):
                m = re.match(r"\d+", r[ri][0])
                rank = int(m.group(0)) if m else None
            year = ""
            if di is not None and di < len(r):
                m = re.search(r"\b(19|20)\d\d\b", r[di][0])
                year = m.group(0) if m else ""
            found.append({"rank": rank, "artist": artist, "title": title,
                          "year": year or year_of_table, "heading": t["heading"]})
    return found


def polite_fetch(url, state, interval, tries, sleep=time.sleep):
    """fetch() at most once per `interval` seconds (shared by all threads), and
    when the site says it is busy (429 / 503) wait as it asks and try again."""
    for n in range(tries):
        with state["lock"]:
            wait = state["last"] + interval - time.monotonic()
            if wait > 0:
                sleep(wait)
            state["last"] = time.monotonic()
        try:
            return fetch(url)
        except urllib.error.HTTPError as e:
            if e.code not in (429, 503) or n == tries - 1:
                raise
            try:
                after = float(e.headers.get("Retry-After") or 0)
            except (TypeError, ValueError, AttributeError):
                after = 0
            sleep(min(30.0, max(after, 3.0 * (n + 1))))


def friendly(err):
    """An exception -> words for the status line."""
    if isinstance(err, urllib.error.HTTPError) and err.code in (429, 503):
        host = urllib.parse.urlparse(err.url or "").netloc or "the site"
        return f"{host} is busy right now, try again in a minute"
    if isinstance(err, urllib.error.URLError):
        return f"no connection ({err.reason})"
    return str(err)


def wiki_page(page):
    """Rendered HTML of an English Wikipedia page (redirects followed)."""
    q = urllib.parse.urlencode({"action": "parse", "page": page, "prop": "text",
                                "format": "json", "formatversion": 2, "redirects": 1})
    data = _json(polite_fetch(f"{WIKI_API}?{q}", _wiki, WIKI_INTERVAL, WIKI_TRIES))
    if "error" in data:
        raise SourceError(f"Wikipedia has no page '{page}' "
                          f"({data['error'].get('info', 'error')})")
    return data["parse"]["text"]


def billboard_year(year):
    """Billboard Year-End Hot 100 for one year (1959 to last year)."""
    year = int(year)
    if not FIRST_BILLBOARD <= year <= last_full_year():
        raise SourceError(f"Billboard year-end charts exist for {FIRST_BILLBOARD}-"
                          f"{last_full_year()}")

    def make():
        found = parse_wiki_tables(wiki_page(f"Billboard Year-End Hot 100 singles of {year}"))
        out, seen = [], set()
        for n, f in enumerate(found, 1):
            k = (f["artist"].casefold(), f["title"].casefold())
            if k in seen:
                continue
            seen.add(k)
            out.append(row(f["rank"] or n, f["artist"], f["title"], year,
                           source="Billboard Year-End (Wikipedia)"))
        if not out:
            raise SourceError(f"no chart table found for {year} on Wikipedia")
        return out
    return _cached(f"billboard:{year}", FOREVER, make)


def billboard_decade(decade, limit=100, progress=lambda t: None):
    """The decade's biggest US hits: every year-end chart of the decade merged,
    101 - rank points per year a song was on it (so a hit across two years
    ranks above a one-year wonder at the same place)."""
    start = int(str(decade)[:4])
    years = [y for y in range(start, start + 10)
             if FIRST_BILLBOARD <= y <= last_full_year()]
    if not years:
        raise SourceError(f"no Billboard year-end charts for the {start}s")
    points, first = {}, {}
    for n, y in enumerate(years, 1):
        progress(f"Reading Billboard {y} ({n}/{len(years)})...")
        for r in billboard_year(y):
            k = (_key(r["artist"]), _key(r["title"]))
            points[k] = points.get(k, 0) + 101 - min(100, r["rank"])
            first.setdefault(k, r)
    best = sorted(points, key=lambda k: -points[k])[:limit]
    return [dict(first[k], rank=i, source=f"Billboard {start}s (Wikipedia)")
            for i, k in enumerate(best, 1)]


def uk_number_ones(decade):
    """Every UK Singles Chart number one of a decade (1950s on), in chart order."""
    start = int(str(decade)[:4])
    page = f"List of UK Singles Chart number ones of the {start}s"

    def make():
        out, seen = [], set()
        for f in parse_wiki_tables(wiki_page(page)):
            if not f["year"] or not start <= int(f["year"]) <= start + 9:
                continue        # summary tables ("by artist"), last decade's carry-over
            k = (_key(f["artist"]), _key(f["title"]))
            if k in seen:
                continue
            seen.add(k)
            out.append(row(len(out) + 1, f["artist"], f["title"], f["year"],
                           source="UK number ones (Wikipedia)"))
        if not out:
            raise SourceError(f"no number-one table found on '{page}'")
        return out
    done = start + 9 < datetime.date.today().year
    return _cached(f"uk1:{start}", FOREVER if done else DAY, make)


def _key(s):
    s = re.sub(r"\(.*?\)|\[.*?\]", " ", (s or "").casefold())
    s = re.sub(r"\b(?:feat|featuring|ft)\b.*$", " ", s)
    return re.sub(r"[^\w]+", " ", s).strip()


# ------------------------------------------------------------ Last.fm ---
def lastfm(method, key, **params):
    if not key:
        raise SourceError("needs a Last.fm API key (Last.fm key... button)")
    q = urllib.parse.urlencode(dict(params, method=method, api_key=key, format="json"))
    try:
        data = _json(fetch(f"{LASTFM_API}?{q}"))
    except Exception as e:                      # Last.fm answers errors with HTTP 4xx
        body = getattr(e, "read", None)
        data = None
        if body:
            try:
                data = json.loads(body())
            except ValueError:
                data = None
        if not data:
            raise
    if isinstance(data, dict) and "error" in data:
        raise SourceError(f"Last.fm: {data.get('message', 'error')}")
    return data


def parse_lastfm_tracks(data, source):
    tracks = (data.get("tracks") or data.get("toptracks") or {}).get("track") or []
    if isinstance(tracks, dict):
        tracks = [tracks]
    out = []
    for t in tracks:
        artist = t.get("artist")
        artist = artist.get("name", "") if isinstance(artist, dict) else (artist or "")
        rank = _int((t.get("@attr") or {}).get("rank")) if t.get("@attr") else len(out) + 1
        if t.get("name") and artist:
            out.append(row(rank, clean_artist(artist), t["name"].strip(),
                           length=_int(t.get("duration")) if t.get("duration") not in
                           (None, "", "0", 0) else 0, source=source))
    return out


def _lastfm_pages(method, key, limit, source, **params):
    out, page = [], 1
    while len(out) < limit:
        per = min(200, limit - len(out)) if page == 1 else 200
        got = parse_lastfm_tracks(lastfm(method, key, limit=per, page=page, **params),
                                  source)
        if not got:
            break
        out += got
        page += 1
        if len(got) < per:
            break
    for i, r in enumerate(out[:limit], 1):
        r["rank"] = i
    return out[:limit]


def lastfm_tag(tag, key, limit=100):
    tag = (tag or "").strip()
    if not tag:
        raise SourceError("type a genre or tag first")
    return _cached(f"lastfm-tag:{tag.casefold()}:{limit}", DAY,
                   lambda: _lastfm_pages("tag.gettoptracks", key, limit,
                                         f"Last.fm tag '{tag}'", tag=tag))


def lastfm_chart(key, limit=100):
    return _cached(f"lastfm-chart:{limit}", DAY,
                   lambda: _lastfm_pages("chart.gettoptracks", key, limit, "Last.fm chart"))


def lastfm_top_tags(key):
    """Most used Last.fm tags (for the tag box)."""
    def make():
        tags = lastfm("chart.gettoptags", key, limit=100).get("tags", {}).get("tag", [])
        return [t["name"] for t in tags if t.get("name")]
    return _cached("lastfm-tags", 7 * DAY, make)


# -------------------------------------------------------- ListenBrainz ---
def parse_mb_artists(data, name):
    """MusicBrainz artist search -> (mbid, name) of the best match, or None."""
    want = _key(name)
    arts = _json(data).get("artists") or []
    for a in arts:                        # an exact name first, then the top score
        if _key(a.get("name")) == want or _key(a.get("sort-name")) == want:
            return a["id"], a["name"]
    arts = [a for a in arts if (a.get("score") or 0) >= 90]
    return (arts[0]["id"], arts[0]["name"]) if arts else None


def parse_listenbrainz(data, limit=100):
    rows = _json(data) if isinstance(data, (bytes, str)) else data
    out, seen = [], set()
    for r in rows or []:
        title, artist = (r.get("recording_name") or "").strip(), r.get("artist_name") or ""
        if not title or not artist:
            continue
        k = _key(re.sub(r"\s+-\s+.*$", "", title))     # "Song - 2014 Remaster" = Song
        version = " ".join(" ".join(g) for g in            # the "(Live ...)" part
                           re.findall(r"\((.*?)\)|\[(.*?)\]|\s-\s(.*)$", title))
        if k in seen or re.search(r"\b(?:live|demo|instrumental|acoustic)\b", version, re.I):
            continue
        seen.add(k)
        out.append(row(len(out) + 1, clean_artist(artist), title,
                       length=round((r.get("length") or 0) / 1000),
                       source="ListenBrainz"))
        if len(out) >= limit:
            break
    return out


class TokenNeeded(SourceError):
    """ListenBrainz refused: no user token, or one it doesn't accept."""


def lb_fetch(url, token, tries=LB_TRIES, sleep=time.sleep):
    """GET a ListenBrainz API URL with the user's token ("Authorization:
    Token ..."; since 2025 the popularity endpoints need one).  Waits for the
    rate limit (429, X-RateLimit-Reset-In) and retries."""
    import urllib.request

    from .cover import USER_AGENT
    if not token:
        raise TokenNeeded("ListenBrainz lists need your own ListenBrainz user token "
                          "(ListenBrainz token...)")
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT,
                                               "Authorization": f"Token {token}"})
    for n in range(tries):
        try:
            with urllib.request.urlopen(req, timeout=20) as r:   # noqa: S310 - https only
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code == 401:
                raise TokenNeeded("ListenBrainz didn't accept the saved user token: copy "
                                  "it again from listenbrainz.org/settings "
                                  "(ListenBrainz token...)") from None
            if e.code not in (429, 502, 503) or n == tries - 1:
                raise
            try:
                wait = float(e.headers.get("X-RateLimit-Reset-In") or 0)
            except (TypeError, ValueError, AttributeError):
                wait = 0
            sleep(min(10.0, max(1.0, wait or 2 ** n)))


def lb_check_token(token):
    """-> the ListenBrainz user name the token belongs to; TokenNeeded if not valid."""
    data = _json(lb_fetch(LISTENBRAINZ_VALIDATE, token))
    if not data.get("valid"):
        raise TokenNeeded("ListenBrainz says that token isn't valid")
    return data.get("user_name") or ""


def listenbrainz_artist(name, limit=100, token=""):
    name = (name or "").strip()
    if not name:
        raise SourceError("type an artist first")

    def make():
        if not token:             # say so before asking MusicBrainz anything
            lb_fetch(LISTENBRAINZ, token)
        q = urllib.parse.urlencode({"query": f'artist:"{name}"', "fmt": "json", "limit": 5})
        hit = parse_mb_artists(fetch_musicbrainz(
            "https://musicbrainz.org/ws/2/artist?" + q), name)
        if not hit:
            raise SourceError(f"MusicBrainz doesn't know an artist called '{name}'")
        return parse_listenbrainz(lb_fetch(LISTENBRAINZ + hit[0], token), limit)
    return _cached(f"lb:{_key(name)}:{limit}", 7 * DAY, make)


# ------------------------------------------------------------- KaraFun ---
class _Links(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.links, self.href, self.text = [], None, ""

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self.href, self.text = dict(attrs).get("href") or "", ""

    def handle_endtag(self, tag):
        if tag == "a" and self.href is not None:
            self.links.append((self.href, re.sub(r"\s+", " ", self.text).strip()))
            self.href = None

    def handle_data(self, data):
        if self.href is not None:
            self.text += data


_KF_SONG = re.compile(r"^(?:https?://www\.karafun\.[a-z.]+)?(?:/[a-z]{2}(?:-[a-z]{2})?)?"
                      r"/karaoke/([^/?#]+)/([^/?#]+)/?$")
_KF_ARTIST = re.compile(r"^(?:https?://www\.karafun\.[a-z.]+)?(?:/[a-z]{2}(?:-[a-z]{2})?)?"
                        r"/karaoke/([^/?#]+)/?$")
_KF_NOT_ARTIST = {"playlist", "best-karaoke", "genre", "artist", "new", "search", "songs"}


def parse_karafun(page_html, source="KaraFun"):
    p = _Links()
    p.feed(page_html)
    names = {}
    for href, text in p.links:
        m = _KF_ARTIST.match(href)
        if m and text and m.group(1) not in _KF_NOT_ARTIST:
            names.setdefault(m.group(1), text)
    out, seen = [], set()
    for href, text in p.links:
        m = _KF_SONG.match(href)
        if not m or m.group(1) in _KF_NOT_ARTIST or not text:
            continue
        if (m.group(1), m.group(2)) in seen:
            continue
        seen.add((m.group(1), m.group(2)))
        artist = names.get(m.group(1)) or m.group(1).replace("-", " ").title()
        out.append(row(len(out) + 1, clean_artist(artist), clean_title(text), source=source))
    return out


def karafun(name):
    path = KARAFUN_LISTS.get(name, name)

    def make():
        rows = parse_karafun(fetch(KARAFUN + path).decode("utf-8", "replace"),
                             f"KaraFun {name}")
        if not rows:
            raise SourceError("KaraFun's page has changed: no songs found on it")
        return rows
    return _cached(f"karafun:{path}", DAY, make)
