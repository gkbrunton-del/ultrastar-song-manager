"""Top-song lists (sources/charts.py) and the web cache.  Offline: every
site's answer is a small hand-written sample."""
import json

import pytest

from ultrastar import search_tab
from ultrastar.sources import charts, webcache

@pytest.fixture(autouse=True)
def _no_waiting(monkeypatch):
    monkeypatch.setattr(charts, "WIKI_INTERVAL", 0)


BILLBOARD_HTML = """
<h2>Year-end list</h2>
<table class="wikitable sortable">
<tbody><tr><th>No.</th><th>Title</th><th>Artist(s)</th></tr>
<tr><th scope="row">1</th><td>"<a href="/wiki/G">Gangsta's Paradise</a>"</td>
    <td><a>Coolio</a> featuring <a>L.V.</a></td></tr>
<tr><th>2</th><td>"Waterfalls"<sup class="reference">[3]</sup></td><td>TLC</td></tr>
<tr><th>3</th><td><span style="display:none">zzz</span>"Creep"</td>
    <td rowspan="2">TLC</td></tr>
<tr><th>4</th><td>"Kiss from a Rose"&#160;/ "I'm Alive"</td></tr>
<tr><th>5</th><td>"Wonderwall" / "Round Are Way"</td><td>Oasis</td></tr>
</tbody></table>
<table class="wikitable"><tr><th>Year</th><th>Notes</th></tr><tr><td>1</td><td>x</td></tr></table>
"""

UK_HTML = """
<h3>1995</h3>
<table class="wikitable">
<tr><th>No.</th><th>Issue date</th><th>Song</th><th>Artist(s)</th><th>Weeks</th></tr>
<tr><td>712</td><td>7 January 1995</td><td>"Cotton Eye Joe"</td><td>Rednex</td><td>3</td></tr>
<tr><td>713</td><td>28 January 1995</td><td>"Think Twice"</td><td>Celine Dion</td><td>7</td></tr>
<tr><td></td><td>2 April 1995</td><td>"Think Twice"</td><td>Celine Dion</td><td></td></tr>
</table>
<h3>1996</h3>
<table class="wikitable">
<tr><th>Date</th><th>Single</th><th>Artist</th></tr>
<tr><td>6 January</td><td>"Earth Song"</td><td>Michael Jackson</td></tr>
</table>
"""


def wiki_json(html):
    return json.dumps({"parse": {"title": "x", "text": html}}).encode()


def test_wikipedia_tables_are_read_with_footnotes_rowspans_and_a_sides_tidied():
    rows = charts.parse_wiki_tables(BILLBOARD_HTML)
    assert [(r["rank"], r["artist"], r["title"]) for r in rows] == [
        (1, "Coolio feat. L.V.", "Gangsta's Paradise"), (2, "TLC", "Waterfalls"),
        (3, "TLC", "Creep"), (4, "TLC", "Kiss from a Rose"), (5, "Oasis", "Wonderwall")]


def test_uk_number_ones_take_the_year_from_the_date_or_heading(monkeypatch):
    monkeypatch.setattr(charts, "fetch", lambda url, **k: wiki_json(UK_HTML))
    rows = charts.uk_number_ones("1990s")
    assert [(r["rank"], r["artist"], r["title"], r["year"]) for r in rows] == [
        (1, "Rednex", "Cotton Eye Joe", "1995"), (2, "Celine Dion", "Think Twice", "1995"),
        (3, "Michael Jackson", "Earth Song", "1996")]


def test_uk_number_ones_leave_out_summary_tables_and_other_decades(monkeypatch):
    page = UK_HTML.replace("7 January 1995", "30 December 1989") + """
<h2>By artist</h2>
<table class="wikitable"><tr><th>Artist</th><th>Song</th></tr>
<tr><td>Sean Paul</td><td>List "Rockabye" (9 weeks)</td></tr></table>"""
    monkeypatch.setattr(charts, "fetch", lambda url, **k: wiki_json(page))
    assert [r["title"] for r in charts.uk_number_ones("1990s")] == ["Think Twice", "Earth Song"]


def test_billboard_year_asks_wikipedia_once_then_uses_the_cache(monkeypatch):
    asked = []
    monkeypatch.setattr(charts, "fetch",
                        lambda url, **k: asked.append(url) or wiki_json(BILLBOARD_HTML))
    first = charts.billboard_year(1995)
    again = charts.billboard_year(1995)
    assert first == again and len(asked) == 1
    assert "Billboard+Year-End+Hot+100+singles+of+1995" in asked[0]
    assert first[0] == {"rank": 1, "artist": "Coolio feat. L.V.", "title": "Gangsta's Paradise",
                        "year": "1995", "length": 0, "source": "Billboard Year-End (Wikipedia)"}
    with pytest.raises(charts.SourceError):
        charts.billboard_year(1950)


def test_unknown_wikipedia_page_is_a_clear_error(monkeypatch):
    monkeypatch.setattr(charts, "fetch", lambda url, **k: json.dumps(
        {"error": {"code": "missingtitle", "info": "The page you specified doesn't exist."}}
    ).encode())
    with pytest.raises(charts.SourceError, match="no page"):
        charts.billboard_year(1999)


def test_billboard_decade_adds_points_across_years(monkeypatch):
    def year(y):
        if y == 1990:
            return [charts.row(1, "A", "One", y), charts.row(2, "B", "Two", y)]
        if y == 1991:
            return [charts.row(5, "B", "Two", y), charts.row(1, "C", "Three", y)]
        return []
    monkeypatch.setattr(charts, "billboard_year", year)
    rows = charts.billboard_decade("1990s", limit=2)
    assert [(r["rank"], r["artist"], r["title"], r["year"]) for r in rows] == [
        (1, "B", "Two", "1990"), (2, "A", "One", "1990")]


LASTFM = {"tracks": {"track": [
    {"name": "Wonderwall", "duration": "258", "artist": {"name": "Oasis"},
     "@attr": {"rank": "1"}},
    {"name": "Song 2", "duration": "0", "artist": {"name": "Blur"}, "@attr": {"rank": "2"}},
]}}


def test_lastfm_tag_rows_lengths_and_key_errors(monkeypatch):
    urls = []
    monkeypatch.setattr(charts, "fetch",
                        lambda url, **k: urls.append(url) or json.dumps(LASTFM).encode())
    rows = charts.lastfm_tag("britpop", "KEY", limit=2)
    assert [(r["rank"], r["artist"], r["title"], r["length"]) for r in rows] == [
        (1, "Oasis", "Wonderwall", 258), (2, "Blur", "Song 2", 0)]
    assert "method=tag.gettoptracks" in urls[0] and "tag=britpop" in urls[0]
    with pytest.raises(charts.SourceError, match="key"):
        charts.lastfm_tag("rock", "")
    monkeypatch.setattr(charts, "fetch", lambda url, **k: json.dumps(
        {"error": 10, "message": "Invalid API key"}).encode())
    with pytest.raises(charts.SourceError, match="Invalid API key"):
        charts.lastfm_chart("BAD", limit=5)


def test_listenbrainz_artist_top_songs_skip_live_and_remaster_repeats(monkeypatch):
    mb = {"artists": [{"id": "mbid-oasis", "name": "Oasis", "score": 100}]}
    lb = [{"artist_name": "Oasis", "recording_name": "Wonderwall", "length": 258000},
          {"artist_name": "Oasis", "recording_name": "Wonderwall - Remastered", "length": 1},
          {"artist_name": "Oasis", "recording_name": "Live Forever (Live at Knebworth)",
           "length": 1},
          {"artist_name": "Oasis", "recording_name": "Live Forever", "length": 276000}]
    monkeypatch.setattr(charts, "fetch_musicbrainz", lambda url: json.dumps(mb).encode())
    seen = []
    monkeypatch.setattr(charts, "lb_fetch",
                        lambda url, token: seen.append((url, token)) or json.dumps(lb).encode())
    rows = charts.listenbrainz_artist("oasis", token="TOK")
    assert [(r["title"], r["length"]) for r in rows] == [("Wonderwall", 258),
                                                       ("Live Forever", 276)]
    assert seen[0][0].endswith("/mbid-oasis") and seen[0][1] == "TOK"


def test_listenbrainz_unknown_artist(monkeypatch):
    monkeypatch.setattr(charts, "fetch_musicbrainz",
                        lambda url: json.dumps({"artists": [{"id": "x", "name": "Other",
                                                             "score": 40}]}).encode())
    with pytest.raises(charts.SourceError, match="doesn't know"):
        charts.listenbrainz_artist("Nobody Here", token="TOK")


def test_listenbrainz_needs_a_token_and_says_so(monkeypatch):
    monkeypatch.setattr(charts, "fetch_musicbrainz",
                        lambda url: pytest.fail("no MusicBrainz lookup without a token"))
    with pytest.raises(charts.TokenNeeded, match="user token"):
        charts.listenbrainz_artist("Oasis")


def _http_error(code, reset=""):
    import email.message
    import urllib.error
    h = email.message.Message()
    if reset:
        h["X-RateLimit-Reset-In"] = reset
    return urllib.error.HTTPError("https://api.listenbrainz.org/x", code, "no", h, None)


def test_listenbrainz_token_header_rate_limit_and_refusal(monkeypatch):
    import io
    import urllib.request
    sent, waits, answers = [], [], [_http_error(429, "3"), b'[{"x": 1}]']

    def urlopen(req, timeout):
        sent.append(req.get_header("Authorization"))
        a = answers.pop(0)
        if isinstance(a, Exception):
            raise a
        return io.BytesIO(a)
    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    got = charts.lb_fetch("https://api.listenbrainz.org/x", "TOK", sleep=waits.append)
    assert got == b'[{"x": 1}]'
    assert sent == ["Token TOK", "Token TOK"] and waits == [3.0]     # waited as told
    answers[:] = [_http_error(401)]
    with pytest.raises(charts.TokenNeeded, match="didn't accept"):
        charts.lb_fetch("https://api.listenbrainz.org/x", "OLD", sleep=waits.append)


KARAFUN_HTML = """
<a href="/karaoke/radiohead/creep/"><img src="c.jpg"></a>
<a href="/karaoke/radiohead/creep/">Creep</a>
<a href="/karaoke/radiohead/">Radiohead</a>
<a href="https://www.karafun.com/karaoke/chris-stapleton/tennessee-whiskey/">Tennessee Whiskey</a>
<a href="/karaoke/playlist/top-90-s-138/">Top 90's</a>
"""


def test_karafun_page_links_become_songs():
    rows = charts.parse_karafun(KARAFUN_HTML)
    assert [(r["rank"], r["artist"], r["title"]) for r in rows] == [
        (1, "Radiohead", "Creep"), (2, "Chris Stapleton", "Tennessee Whiskey")]


def test_web_cache_round_trip_and_age(tmp_path):
    webcache.put("t", "k", [1, 2])
    assert webcache.get("t", "k") == [1, 2]
    assert webcache.get("t", "k", max_age=-1) is None
    assert webcache.get("t", "missing") is None


def test_music_search_sends_every_list_to_its_source(monkeypatch):
    calls = []
    ROWS = [charts.row(1, "A", "B"), charts.row(2, "C", "D"), charts.row(3, "E", "F")]
    for name in ("billboard_year", "billboard_decade", "uk_number_ones", "lastfm_tag",
                 "lastfm_chart", "listenbrainz_artist", "karafun"):
        monkeypatch.setattr(charts, name,
                            lambda *a, _n=name, **k: calls.append(_n) or list(ROWS))
    monkeypatch.setattr(search_tab, "usdb_rows",          # USDB: test_usdb.py
                        lambda *a, **k: calls.append("usdb") or list(ROWS))
    for _label, key, _needs in search_tab.SOURCES:
        assert len(search_tab.fetch_rows(key, "x", 2, "K")) == 2
    assert len(calls) == len(search_tab.SOURCES)


def test_busy_wikipedia_is_waited_for_and_retried(monkeypatch):
    import io
    import threading
    import urllib.error
    calls, slept = [], []

    def fetch(url, **k):
        calls.append(url)
        if len(calls) < 3:
            raise urllib.error.HTTPError(url, 429, "Too Many Requests",
                                         {"Retry-After": "2"}, io.BytesIO(b""))
        return b"ok"
    monkeypatch.setattr(charts, "fetch", fetch)
    state = {"last": 0.0, "lock": threading.Lock()}
    assert charts.polite_fetch("https://x/", state, 0, 4, sleep=slept.append) == b"ok"
    assert len(calls) == 3 and slept[:2] == [3.0, 6.0]
    err = urllib.error.HTTPError("https://en.wikipedia.org/w/api.php", 429, "busy", {}, None)
    assert "en.wikipedia.org is busy" in charts.friendly(err)
    calls.clear()
    with pytest.raises(urllib.error.HTTPError):
        charts.polite_fetch("https://x/", state, 0, 2, sleep=slept.append)


def test_only_genre_tags_become_a_genre():
    assert charts.tag_genre("britpop") == "Britpop" and charts.tag_genre(" RnB ") == "R&B"
    assert charts.tag_genre("80s") == "" and charts.tag_genre("female vocalists") == ""



def test_web_cache_keeps_what_another_process_wrote(tmp_path):
    """The GUI and the worker each hold the cache in memory: a put reads the
    file again first, so the other's new entries (hand-picked videos) stay (L4)."""
    import json
    import os
    webcache.put("t2", "mine", 1)
    p = webcache._path("t2")
    data = json.load(open(p, encoding="utf-8"))
    data["theirs"] = {"time": 0, "value": 2}            # the other process
    open(p, "w", encoding="utf-8").write(json.dumps(data))
    webcache.put("t2", "mine2", 3)
    assert webcache.get("t2", "theirs") == 2 and webcache.get("t2", "mine") == 1
    assert [f for f in os.listdir(os.path.dirname(p)) if f.endswith(".tmp")] == []
