"""USDB (https://usdb.animux.de), the community UltraStar chart database:
sign in with the user's own free account, search, fetch a song's chart.

How the site works follows the open-source usdb_syncer (bohning/usdb_syncer):

  sign in      POST /            user, pass, login=Login
                                 (wrong: "Login or Password invalid")
  search       POST /index.php?link=list   interpret, title, order, ud,
                                 limit, start, details=1 -> rows
                                 <tr class="list_trN" data-songid=... >
  chart        POST /index.php?link=gettxt&id=N   wd=1 -> <textarea>
  details      GET  /index.php?link=detail&id=N   (comments with videos)
  cover        /data/cover/N.jpg

Pages that need a login say "You are not logged in"; we sign in again once.
Polite by design: one request at a time for the whole app (a lock) and at
least REQUEST_GAP_S between requests.  Only the user's own credentials are
used (credentials.py); nothing here stores them.  No Tk."""
import html
import http.cookiejar
import re
import threading
import time
import urllib.parse
import urllib.request

BASE = "https://usdb.animux.de/"
USER_AGENT = "UltraStarSongManager/1.0 (personal karaoke library)"
TIMEOUT = 20
REQUEST_GAP_S = 1.5
LOGIN_INVALID = "Login or Password invalid"
NOT_LOGGED_IN = "You are not logged in"
NOT_FOUND = "Datensatz nicht gefunden"
# search form fields (the site's list filter; "interpret" = artist)
ARTIST_FIELD, TITLE_FIELD = "interpret", "title"

_lock = threading.Lock()
_last = [0.0]

ROW = re.compile(
    r'<tr class="list_tr\d"\s+data-songid="(?P<id>\d+)"[^>]*>(?P<cells>.*?)</tr>', re.S)
CELL = re.compile(r"<td[^>]*>(.*?)</td>", re.S)
TAG = re.compile(r"<[^>]+>")
TEXTAREA = re.compile(r"<textarea[^>]*>(.*?)</textarea>", re.S | re.I)
YOUTUBE_ID = re.compile(r"^[\w-]{11}$")
YOUTUBE_URL = re.compile(r"(?:youtu\.be/|[?&]v=|/embed/|/shorts/)([\w-]{11})")


class UsdbError(RuntimeError):
    pass


class UsdbLoginError(UsdbError):
    """Not signed in, or the username/password were refused."""


def _text(cell):
    return html.unescape(TAG.sub("", cell)).strip()


def parse_list(page):
    """Search result page -> [dict(id, artist, title, genre, year, edition,
    golden, language, creator, rating, views)].  The columns after the
    sample and cover cells, as usdb_syncer reads them."""
    out = []
    for m in ROW.finditer(page):
        cells = CELL.findall(m.group("cells"))
        # skip the audio-sample and cover cells: the first ones with no text
        # (the artist always has some)
        while cells and not _text(cells[0]):
            cells = cells[1:]
        if len(cells) < 10:
            continue
        artist, title, genre, year, edition, golden, lang, creator, rating, views = cells[:10]
        stars = rating.count("/star.png") + 0.5 * rating.count("/half_star.png")
        y = _text(year)
        out.append(dict(id=int(m.group("id")), artist=_text(artist), title=_text(title),
                        genre=_text(genre), year=y if re.fullmatch(r"\d{4}", y) else "",
                        edition=_text(edition), golden=_text(golden).lower() in
                        ("yes", "ja", "oui"), language=_text(lang), creator=_text(creator),
                        rating=stars, views=int(_text(views) or 0)
                        if _text(views).isdigit() else 0))
    return out


def parse_txt(page):
    """The chart text from a gettxt page (its <textarea>)."""
    m = TEXTAREA.search(page)
    if not m:
        raise UsdbError("USDB sent no chart (the page had no text box)")
    return html.unescape(m.group(1)).replace("\r\n", "\n").lstrip("\n")


def meta_tags(chart_text):
    """usdb_syncer-style tags in #VIDEO ('v=ID,co=cover.jpg,...') -> dict,
    or {} when #VIDEO is a plain file name."""
    m = re.search(r"^#VIDEO:(.*)$", chart_text, re.M | re.I)
    if not m or "=" not in m.group(1):
        return {}
    out = {}
    for part in m.group(1).strip().split(","):
        k, sep, v = part.partition("=")
        if sep:
            out[k.strip()] = v.strip().replace("%2C", ",")
    return out


def youtube_id(value):
    """'dQw4w9WgXcQ' or a YouTube URL -> the 11-character id, else None."""
    value = (value or "").strip()
    if YOUTUBE_ID.match(value):
        return value
    m = YOUTUBE_URL.search(value)
    return m.group(1) if m else None


def video_url(chart_text, comments_html=""):
    """The YouTube video the chart was timed to: #VIDEO v= (or a= audio),
    else the newest YouTube link in the song's comments.  -> URL or None."""
    tags = meta_tags(chart_text)
    for key in ("v", "a"):
        vid = youtube_id(tags.get(key, ""))
        if vid:
            return f"https://www.youtube.com/watch?v={vid}"
    for m in YOUTUBE_URL.finditer(comments_html or ""):
        return f"https://www.youtube.com/watch?v={m.group(1)}"
    return None


def norm(s):
    return re.sub(r"[^a-z0-9]+", " ", (s or "").casefold()).strip()


class Client:
    """One signed-in session.  login: (user, password) or a callable that
    returns them (credentials.load_login), read when a sign-in is needed."""

    def __init__(self, login, opener=None, sleep=time.sleep):
        self.login_info = login
        self.jar = http.cookiejar.CookieJar()
        self.opener = opener or urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(self.jar))
        self.sleep = sleep
        self.signed_in = False

    # ---- one polite request ------------------------------------------
    def _request(self, path, params=None, data=None):
        url = BASE + path + ("?" + urllib.parse.urlencode(params) if params else "")
        body = urllib.parse.urlencode(data).encode("utf-8") if data is not None else None
        req = urllib.request.Request(url, data=body, headers={
            "User-Agent": USER_AGENT,
            **({"Content-Type": "application/x-www-form-urlencoded"} if body else {})})
        with _lock:
            wait = _last[0] + REQUEST_GAP_S - time.monotonic()
            if wait > 0:
                self.sleep(wait)
            try:
                with self.opener.open(req, timeout=TIMEOUT) as r:
                    raw = r.read()
            finally:
                _last[0] = time.monotonic()
        return raw.decode("utf-8", errors="replace")

    def _creds(self):
        got = self.login_info() if callable(self.login_info) else self.login_info
        if not got or not got[0]:
            raise UsdbLoginError("no USDB login saved (Music Search > USDB login...)")
        return got

    def sign_in(self):
        user, password = self._creds()
        page = self._request("", data={"user": user, "pass": password, "login": "Login"})
        if LOGIN_INVALID in page:
            raise UsdbLoginError("USDB refused the username or password")
        self.signed_in = True
        return True

    def page(self, path, params=None, data=None):
        """A page that needs a login: signs in first, and once more if the
        session ran out."""
        if not self.signed_in:
            self.sign_in()
        text = self._request(path, params, data)
        if NOT_LOGGED_IN in text:
            self.sign_in()
            text = self._request(path, params, data)
            if NOT_LOGGED_IN in text:
                raise UsdbLoginError("USDB says this account isn't signed in")
        if NOT_FOUND in text:
            raise UsdbError("USDB has no such song")
        return text

    # ---- what the app uses -------------------------------------------
    def search(self, artist="", title="", limit=100):
        data = {ARTIST_FIELD: artist, TITLE_FIELD: title, "order": "rating", "ud": "desc",
                "limit": str(min(int(limit), 100)), "start": "0", "details": "1"}
        return parse_list(self.page("index.php", {"link": "list"}, data))[:limit]

    def chart(self, song_id):
        return parse_txt(self.page("index.php", {"link": "gettxt", "id": str(int(song_id))},
                                   {"wd": "1"}))

    def details(self, song_id):
        return self.page("index.php", {"link": "detail", "id": str(int(song_id))})

    def find(self, artist, title):
        """The best USDB chart of this song (the same artist and title once
        tidied: case, punctuation, "The", "(Remastered)"... don't matter; the
        best rated, then the most viewed), or None.  Searches by title first,
        then by artist: USDB's title search misses titles written with other
        punctuation ("What's Up?" / "Whats Up")."""
        from .. import songmatch
        bare = re.sub(r"\s*[(\[][^)\]]*[)\]]", "", title).strip() or title  # "(Remastered)"
        plain = re.sub(r"[^\w\s]", " ", bare)
        plain = re.sub(r"\s+", " ", plain).strip()
        queries = [dict(title=bare)]
        if plain and plain != bare:
            queries.append(dict(title=plain))
        queries.append(dict(artist=artist))
        seen = set()
        for q in queries:
            rows = [r for r in self.search(limit=100, **q) if r["id"] not in seen]
            seen |= {r["id"] for r in rows}
            hits = []
            for r in rows:
                idx = songmatch.LibraryIndex()
                idx.add(f"{r['artist']} - {r['title']}", r["artist"], r["title"])
                if idx.lookup(artist, title)[0] == "have":
                    hits.append(r)
            if hits:
                hits.sort(key=lambda r: (-r["rating"], -r["views"], r["id"]))
                return hits[0]
        return None


def local_chart(text, mp3, video="", cover="", own_video=True):
    """A USDB chart made to point at this folder's files: #MP3 (and #AUDIO),
    #VIDEO and #COVER become our file names (USDB's #VIDEO holds 'v=...'
    tags, not a file).  #VIDEOGAP is kept only when our video is the one the
    chart names (own_video); otherwise it is 0."""
    head, body, in_head = [], [], True
    for ln in text.replace("\r\n", "\n").split("\n"):
        if in_head and ln.startswith("#"):
            head.append(ln)
        else:
            in_head = False
            body.append(ln)
    want = {"MP3": mp3, "AUDIO": mp3, "VIDEO": video, "COVER": cover}
    out, seen = [], set()
    for ln in head:
        k = ln[1:].partition(":")[0].strip().upper()
        if k in want:
            seen.add(k)
            if want[k] and (k != "AUDIO" or "AUDIO" in seen):
                out.append(f"#{k}:{want[k]}")
            continue
        if k == "VIDEOGAP" and not own_video:
            out.append("#VIDEOGAP:0")
            continue
        out.append(ln)
    for k in ("MP3", "VIDEO", "COVER"):
        if want[k] and k not in seen:
            out.append(f"#{k}:{want[k]}")
    return "\n".join(out + body).rstrip("\n") + "\n"


def cover_url(song_id):
    return f"{BASE}data/cover/{int(song_id)}.jpg"
