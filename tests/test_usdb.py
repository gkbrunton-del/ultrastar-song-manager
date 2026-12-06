"""USDB (sources/usdb.py), the saved login (credentials.py), USDB in Music
Search and in Downloads.  Offline: the site is replaced by a fake opener."""
import io
import os
import urllib.parse

import pytest

from ultrastar import batch, credentials, pipeline, search_tab
from ultrastar.core import Options
from ultrastar.sources import usdb

ROW = ('<tr class="list_tr1" data-songid="{id}" data-lastchange="1700000000">\n'
       '<td></td><td onclick="x"><img src="data/cover/{id}.jpg" width="40"></td>'
       '<td onclick="show_detail({id})">{artist}</td>\n'
       '<td onclick="show_detail({id})"><a href="?link=detail&id={id}">{title}</a></td>\n'
       '<td>Pop</td>\n<td>{year}</td>\n<td>{edition}</td>\n<td>Yes</td>\n<td>English</td>\n'
       '<td>someone</td>\n<td><img src="images/star.png"><img src="images/star.png">'
       '<img src="images/half_star.png"></td>\n<td>{views}</td>\n</tr>\n')


def rows(*songs):
    return "<table>" + "".join(ROW.format(**s) for s in songs) + "</table>"


SONGS = [dict(id=12, artist="Oasis", title="Wonderwall", year="1995", edition="", views=900),
         dict(id=34, artist="Oasis", title="Don&#039;t Look Back in Anger", year="1996",
              edition="SingStar", views=40)]
CHART = ("#TITLE:Wonderwall\n#ARTIST:Oasis\n#MP3:Oasis - Wonderwall.mp3\n"
         "#VIDEO:v=6hzrDeceEKc,co=cover.jpg\n#VIDEOGAP:1.5\n#BPM:174\n#GAP:900\n"
         ": 0 4 5 To\nE\n")
TXT_PAGE = "<html><form><textarea name='txt'>" + CHART.replace("'", "&#039;") + \
    "</textarea></form></html>"


class FakeSite:
    """Answers like usdb.animux.de: sign-in, list, gettxt, detail."""

    def __init__(self, password="pw", expire_after=None):
        self.password, self.calls, self.signed = password, [], False
        self.expire_after = expire_after

    def open(self, req, timeout=None):
        q = urllib.parse.urlparse(req.full_url).query
        params = dict(urllib.parse.parse_qsl(q))
        data = dict(urllib.parse.parse_qsl((req.data or b"").decode()))
        self.calls.append((params.get("link", ""), data))
        if not params and "login" in data:
            self.signed = data.get("pass") == self.password
            page = "Welcome" if self.signed else "Login or Password invalid, please try again."
        elif not self.signed:
            page = "You are not logged in. Login to use this function."
        elif params.get("link") == "list":
            page = rows(*[s for s in SONGS
                          if data.get("interpret", "").lower() in s["artist"].lower()
                          and data.get("title", "").lower() in s["title"].lower()])
        elif params.get("link") == "gettxt":
            page = TXT_PAGE
        else:
            page = "<p>Comment: https://youtu.be/abcdefghijk great</p>"
        if self.expire_after is not None and len(self.calls) >= self.expire_after:
            self.signed, self.expire_after = False, None      # the session runs out
        return io.BytesIO(page.encode("utf-8"))


def client(site, login=("me", "pw")):
    return usdb.Client(login, opener=site, sleep=lambda s: None)


def test_parse_list_reads_the_columns():
    got = usdb.parse_list(rows(*SONGS))
    assert [(r["id"], r["artist"], r["title"]) for r in got] == [
        (12, "Oasis", "Wonderwall"), (34, "Oasis", "Don't Look Back in Anger")]
    r = got[0]
    assert (r["year"], r["genre"], r["golden"], r["language"], r["rating"], r["views"]) == \
        ("1995", "Pop", True, "English", 2.5, 900)
    assert got[1]["edition"] == "SingStar"


def test_chart_text_meta_tags_and_video():
    text = usdb.parse_txt(TXT_PAGE)
    assert text == CHART
    assert usdb.meta_tags(text) == {"v": "6hzrDeceEKc", "co": "cover.jpg"}
    assert usdb.video_url(text) == "https://www.youtube.com/watch?v=6hzrDeceEKc"
    assert usdb.video_url("#VIDEO:a=https://youtu.be/abcdefghijk\n") == \
        "https://www.youtube.com/watch?v=abcdefghijk"
    assert usdb.video_url("#VIDEO:song.mp4\n", "see https://www.youtube.com/watch?v=zzzzzzzzzzz") \
        == "https://www.youtube.com/watch?v=zzzzzzzzzzz"
    assert usdb.video_url("#VIDEO:song.mp4\n") is None
    with pytest.raises(usdb.UsdbError):
        usdb.parse_txt("<html>nothing</html>")


def test_local_chart_points_at_our_files():
    out = usdb.local_chart(CHART, "A - T.mp3", "A - T.mp4", "A - T.jpg", own_video=True)
    head = [ln for ln in out.splitlines() if ln.startswith("#")]
    assert "#MP3:A - T.mp3" in head and "#VIDEO:A - T.mp4" in head
    assert "#COVER:A - T.jpg" in head and "#VIDEOGAP:1.5" in head
    assert ": 0 4 5 To" in out and out.endswith("E\n")
    other = usdb.local_chart(CHART, "A - T.mp3", "A - T.mp4", "", own_video=False)
    assert "#VIDEOGAP:0" in other and "#COVER" not in other


def test_client_signs_in_searches_and_fetches():
    site = FakeSite()
    c = client(site)
    assert [r["id"] for r in c.search(artist="oasis")] == [12, 34]
    assert site.calls[0] == ("", {"user": "me", "pass": "pw", "login": "Login"})
    assert c.chart(12) == CHART
    assert site.calls[-1] == ("gettxt", {"wd": "1"})
    assert c.find("Oasis", "Wonderwall (Remastered)")["id"] == 12
    assert c.find("Blur", "Wonderwall") is None


def test_find_forgives_case_and_punctuation_and_falls_back_to_the_artist():
    # "4 Non Blondes - What's Up?" was generated although USDB has it: the
    # title search finds nothing for another spelling, the artist search does
    c = client(FakeSite())
    asked = []
    row = {"id": 77, "artist": "4 Non Blondes", "title": "What's Up", "rating": 3.0,
           "views": 5}

    def search(artist="", title="", limit=100):
        asked.append((artist, title))
        return [row] if artist else []
    c.search = search
    assert c.find("4 non blondes", "Whats Up?")["id"] == 77
    assert asked == [("", "Whats Up?"), ("", "Whats Up"), ("4 non blondes", "")]
    assert c.find("4 Non Blondes", "Dear Mr. President") is None


def test_client_signs_in_again_when_the_session_runs_out():
    site = FakeSite(expire_after=2)
    c = client(site)
    c.search(artist="oasis")
    assert c.chart(12) == CHART
    assert [k for k, _ in site.calls].count("") == 2           # signed in twice


def test_refused_or_missing_login():
    with pytest.raises(usdb.UsdbLoginError):
        client(FakeSite(), ("me", "wrong")).search(artist="x")
    with pytest.raises(usdb.UsdbLoginError):
        client(FakeSite(), lambda: None).search(artist="x")


def test_requests_are_spaced_out():
    waits = []
    usdb._last[0] = 0.0
    c = usdb.Client(("me", "pw"), opener=FakeSite(), sleep=waits.append)
    c.search(artist="oasis")
    assert waits and all(0 < w <= usdb.REQUEST_GAP_S for w in waits)


def test_saved_login_round_trip_and_forget():
    from ultrastar import settings
    assert credentials.load_login("usdb") is None
    credentials.save_login("usdb", "me", "s3cret!")
    assert credentials.load_login("usdb") == ("me", "s3cret!")
    assert "s3cret" not in str(settings.get("usdb_login"))       # only in the vault
    assert credentials.vault.items["UltraStarSongManager:usdb"] == ("me", "s3cret!")
    credentials.save_login("usdb", "", "")
    assert credentials.load_login("usdb") is None
    assert not credentials.vault.items


def test_password_gone_from_the_vault_means_no_login():
    credentials.save_login("usdb", "me", "pw", validated=True)
    credentials.vault.items.clear()                    # removed in Credential Manager
    assert credentials.load_login("usdb") is None and not credentials.has_valid_login("usdb")


def test_windows_credential_manager_round_trip():
    real = credentials.WindowsVault()
    if not real.available():
        pytest.skip("Windows Credential Manager is only on Windows")
    target = "UltraStarSongManager:test-" + os.urandom(4).hex()
    try:
        real.write(target, "me", "pässwörd!")
        assert real.read(target) == ("me", "pässwörd!")
    finally:
        real.delete(target)
    assert real.read(target) is None
    real.delete(target)                                # deleting twice is fine


def test_music_search_usdb_rows():
    c = client(FakeSite())
    got = search_tab.usdb_rows("oasis", 10, client=c)
    assert [(r["rank"], r["title"], r["usdb_id"]) for r in got] == [
        (1, "Wonderwall", 12), (2, "Don't Look Back in Anger", 34)]
    assert got[0]["source"] == "USDB" and "rating 2.5" in got[0]["usdb_note"]
    assert [r["usdb_id"] for r in search_tab.usdb_rows("Oasis - Wonder", 10, client=c)] == [12]


def _fake_sources(monkeypatch, urls):
    def download(url, stem, progress, ffmpeg):
        urls.append(url)
        p = stem + ".mp4"
        open(p, "wb").write(b"video")
        return p, {"vcodec": "avc1", "thumbnail": ""}
    monkeypatch.setattr(batch.audio_extract, "find_ffmpeg", lambda: "ffmpeg")
    monkeypatch.setattr(batch.video, "download", download)
    monkeypatch.setattr(batch.audio_extract, "extract_mp3",
                        lambda v, dst, a, t, ffmpeg: (open(dst, "wb").write(b"m"), dst)[1])
    monkeypatch.setattr(batch.audio_extract, "silent_video",
                        lambda v, dst, c, ffmpeg: (open(dst, "wb").write(b"s"), dst)[1])
    monkeypatch.setattr(batch.cover, "auto_cover",
                        lambda a, t, dst, fb, log: (open(dst, "wb").write(b"j"), (dst, "x"))[1])


def test_download_uses_the_usdb_chart_and_its_video(tmp_path, monkeypatch):
    from ultrastar.sources import usdb as usdb_mod
    site = FakeSite()
    real = usdb.Client
    monkeypatch.setattr(usdb_mod, "Client",
                        lambda login, **k: real(login, opener=site, sleep=lambda s: None))
    credentials.save_login("usdb", "me", "pw", validated=True)
    urls, logs = [], []
    _fake_sources(monkeypatch, urls)
    monkeypatch.setattr(pipeline, "generate", lambda o, log: pytest.fail("must not generate"))
    item = {"url": "https://www.youtube.com/watch?v=otherother1", "artist": "Oasis",
            "title": "Wonderwall", "library": str(tmp_path), "key": 1, "generate": True,
            "opts": Options(mp3=""), "use_usdb": True}
    res = batch.process_item(item, logs.append)
    assert urls == ["https://www.youtube.com/watch?v=6hzrDeceEKc"]     # the chart's video
    text = open(res, encoding="utf-8").read()
    assert "#MP3:Oasis - Wonderwall.mp3" in text and "#VIDEO:Oasis - Wonderwall.mp4" in text
    assert "#VIDEOGAP:1.5" in text
    assert any("found on USDB: song 12" in m for m in logs)


def test_download_generates_when_not_on_usdb_or_no_login(tmp_path, monkeypatch):
    from ultrastar.sources import usdb as usdb_mod
    site = FakeSite()
    real = usdb.Client
    monkeypatch.setattr(usdb_mod, "Client",
                        lambda login, **k: real(login, opener=site, sleep=lambda s: None))
    urls, logs, gen = [], [], []
    _fake_sources(monkeypatch, urls)
    monkeypatch.setattr(pipeline, "generate",
                        lambda o, log: gen.append(o) or os.path.join(o.out_dir, "x.txt"))
    base = {"url": "https://youtu.be/aaaaaaaaaaa", "library": str(tmp_path),
            "generate": True, "opts": Options(mp3=""), "use_usdb": True}
    batch.process_item(dict(base, artist="Blur", title="Song 2", key=1), logs.append)
    assert len(gen) == 1 and site.calls == []                  # no login saved: no USDB
    credentials.save_login("usdb", "me", "pw", validated=True)
    batch.process_item(dict(base, artist="Pulp", title="Common People", key=2), logs.append)
    assert len(gen) == 2 and any("not on USDB" in m for m in logs)
    assert urls == ["https://youtu.be/aaaaaaaaaaa"] * 2


def _fail_for(monkeypatch, urls, bad):
    """video.download that fails like YouTube's 'Video unavailable' for `bad`."""
    _fake_sources(monkeypatch, urls)
    ok = batch.video.download

    def download(url, stem, progress, ffmpeg):
        if bad in url:
            urls.append(url)
            raise batch.video.DownloadFailed(
                "YouTube won't play this video here (unavailable, removed or blocked "
                "in your country) - choose another video for the song\n"
                "  (yt-dlp said: [youtube] x: Video unavailable)")
        return ok(url, stem, progress, ffmpeg)
    monkeypatch.setattr(batch.video, "download", download)


def test_a_usdb_video_that_wont_download_falls_back_to_the_link(tmp_path, monkeypatch):
    # "Speak Now": the USDB chart's Topic video is blocked here, the picked one plays
    from ultrastar.sources import usdb as usdb_mod
    site = FakeSite()
    real = usdb.Client
    monkeypatch.setattr(usdb_mod, "Client",
                        lambda login, **k: real(login, opener=site, sleep=lambda s: None))
    credentials.save_login("usdb", "me", "pw", validated=True)
    urls, logs = [], []
    _fail_for(monkeypatch, urls, "6hzrDeceEKc")
    monkeypatch.setattr(pipeline, "generate", lambda o, log: pytest.fail("must not generate"))
    item = {"url": "https://www.youtube.com/watch?v=otherother1", "artist": "Oasis",
            "title": "Wonderwall", "library": str(tmp_path), "key": 1, "generate": True,
            "opts": Options(mp3=""), "use_usdb": True}
    res = batch.process_item(item, logs.append)
    assert urls == ["https://www.youtube.com/watch?v=6hzrDeceEKc", item["url"]]
    warn = [m for m in logs if "WARNING: the USDB chart's video can't be downloaded" in m]
    assert len(warn) == 1 and "won't play this video" in warn[0]
    assert "using your link instead" in warn[0] and "Preview Song" in warn[0]
    text = open(res, encoding="utf-8").read()                 # the USDB chart, our video
    assert "#VIDEO:Oasis - Wonderwall.mp4" in text and "#VIDEOGAP:0" in text
    assert os.path.isfile(os.path.join(tmp_path, "Oasis - Wonderwall", "Oasis - Wonderwall.mp4"))


def test_a_failing_own_link_still_fails(tmp_path, monkeypatch):
    urls = []
    _fail_for(monkeypatch, urls, "aaaaaaaaaaa")
    item = {"url": "https://youtu.be/aaaaaaaaaaa", "artist": "Blur", "title": "Song 2",
            "library": str(tmp_path), "key": 1, "generate": False, "opts": None}
    with pytest.raises(batch.video.DownloadFailed):
        batch.process_item(item, lambda m: None)
    assert urls == ["https://youtu.be/aaaaaaaaaaa"]             # tried once, no fallback
    assert not os.path.exists(os.path.join(tmp_path, "Blur - Song 2"))



def test_only_a_validated_login_counts():
    credentials.save_login("usdb", "me", "pw")                  # not checked yet
    assert credentials.load_login("usdb") and not credentials.has_valid_login("usdb")
    credentials.save_login("usdb", "me", "pw", validated=True)
    assert credentials.has_valid_login("usdb")


def test_usdb_list_and_tick_box_wait_for_a_validated_login(tmp_path, monkeypatch):
    tk = pytest.importorskip("tkinter")
    import types

    from ultrastar import downloads_tab
    try:
        root = tk.Tk()
    except tk.TclError as e:
        pytest.skip(f"no display: {e}")
    root.withdraw()
    try:
        labels = search_tab.SearchTab.source_labels()
        assert not any("USDB" in s for s in labels)
        app = types.SimpleNamespace(root=root, library=lambda: str(tmp_path),
                                    run_bg=lambda fn, done, failed=None, progress=None:
                                    done(fn(lambda t: None)))
        app.options = lambda: None
        f = tk.Frame(root)
        dl = downloads_tab.DownloadsTab(f, app)
        assert dl.usdb_cb.instate(["disabled"])
        credentials.save_login("usdb", "me", "pw", validated=True)
        dl.usdb_login_changed()
        assert not dl.usdb_cb.instate(["disabled"])
        assert any("USDB" in s for s in search_tab.SearchTab.source_labels())
    finally:
        root.destroy()
