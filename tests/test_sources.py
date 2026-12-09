"""sources: video title guessing, links, cover search parsing, ffmpeg steps."""
import json
import shutil
import subprocess

import pytest

from ultrastar.sources import audio_extract, cover, video


@pytest.mark.parametrize("title, uploader, want", [
    ("Oasis - Wonderwall (Official Video)", "Oasis", ("Oasis", "Wonderwall")),
    ("Oasis - Champagne Supernova [Official HD Remastered Video]", "", ("Oasis", "Champagne Supernova")),
    ("Blur – Song 2 (Official Music Video) | HD", "", ("Blur", "Song 2")),
    ("Don't Look Back In Anger", "OasisVEVO", ("Oasis", "Don't Look Back In Anger")),
    ("Wonderwall (Remastered)", "Oasis - Topic", ("Oasis", "Wonderwall")),
    ("Pulp - Common People (Live at Glastonbury 1995)", "", ("Pulp", "Common People")),
    ('Queen - "Bohemian Rhapsody" Lyrics', "", ("Queen", "Bohemian Rhapsody")),
])
def test_artist_title_from_video(title, uploader, want):
    assert video.artist_title_from_video(title, uploader) == want


def test_playlist_links():
    u = "https://www.youtube.com/watch?v=mzJj5-lubeM&list=PL7DA3D097D6FDBC02&index=18"
    assert video.has_playlist(u) and not video.is_playlist_only(u)
    assert video.single_video_url(u) == "https://www.youtube.com/watch?v=mzJj5-lubeM"
    assert video.is_playlist_only("https://www.youtube.com/playlist?list=PL7DA3D097D6FDBC02")
    assert not video.has_playlist("https://youtu.be/mzJj5-lubeM")


def test_list_entries_flat_playlist(monkeypatch):
    class FakeYDL:
        def __init__(self, opts):
            self.opts = opts

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def extract_info(self, url, download):
            assert not download and self.opts["noplaylist"] is False
            return {"_type": "playlist", "entries": [
                {"id": "a1", "url": "a1", "title": "Oasis - Wonderwall", "uploader": "x"},
                {"id": "b2", "title": "[Deleted video]"}, None]}
    monkeypatch.setattr(video, "_ydl", lambda opts=None: FakeYDL(opts or {}))
    rows = video.list_entries("https://www.youtube.com/watch?v=a1&list=PL1", playlist=True)
    assert rows == [{"url": "https://www.youtube.com/watch?v=a1", "id": "a1",
                     "title": "Oasis - Wonderwall", "uploader": "x"}]


ITUNES = {"results": [
    {"artistName": "Oasis", "trackName": "Wonderwall", "collectionName": "Time Flies (Live)",
     "releaseDate": "2010-06-14T07:00:00Z",
     "artworkUrl100": "https://is1.mzstatic.com/a/100x100bb.jpg"},
    {"artistName": "Oasis", "trackName": "Wonderwall", "collectionName": "(What's the Story) Morning Glory?",
     "releaseDate": "1995-10-02T07:00:00Z",
     "artworkUrl100": "https://is1.mzstatic.com/b/100x100bb.jpg"},
    {"artistName": "Someone Else", "trackName": "Wonderwall (Cover)",
     "artworkUrl100": "https://is1.mzstatic.com/c/100x100bb.jpg"},
    {"artistName": "Oasis", "trackName": "Wonderwall", "collectionName": "dup",
     "artworkUrl100": "https://is1.mzstatic.com/b/100x100bb.jpg"}]}


def test_parse_itunes_prefers_matching_studio_album():
    c = cover.parse_itunes(json.dumps(ITUNES), "Oasis", "Wonderwall")
    assert [x.url for x in c] == ["https://is1.mzstatic.com/b/600x600bb.jpg",
                                  "https://is1.mzstatic.com/a/600x600bb.jpg",
                                  "https://is1.mzstatic.com/c/600x600bb.jpg"]
    assert c[0].label == "(What's the Story) Morning Glory? (1995)"


def test_parse_musicbrainz_albums_first_one_per_group():
    data = {"recordings": [{"releases": [
        {"id": "r1", "title": "Single", "status": "Official", "date": "1995",
         "release-group": {"id": "g1", "primary-type": "Single"}},
        {"id": "r2", "title": "Morning Glory", "status": "Official", "date": "1995-10-02",
         "release-group": {"id": "g2", "primary-type": "Album"}},
        {"id": "r3", "title": "Morning Glory", "status": "Official", "date": "2014",
         "release-group": {"id": "g2", "primary-type": "Album"}}]}]}
    c = cover.parse_musicbrainz(json.dumps(data))
    assert [x.url for x in c] == ["https://coverartarchive.org/release/r2/front-500",
                                  "https://coverartarchive.org/release/r1/front-500"]


def test_search_covers_survives_a_failing_source(monkeypatch):
    monkeypatch.setattr(cover, "search_itunes", lambda a, t: (_ for _ in ()).throw(OSError("off")))
    monkeypatch.setattr(cover, "search_musicbrainz",
                        lambda a, t: [cover.Candidate("u", "t", "L", "MusicBrainz")])
    msgs = []
    assert [c.url for c in cover.search_covers("A", "B", msgs.append)] == ["u"]
    assert msgs[0].startswith("  (note: iTunes")          # a note, not a failure
    monkeypatch.setattr(cover, "search_musicbrainz", lambda a, t: [])
    msgs.clear()
    cover.search_covers("A", "B", msgs.append)
    assert msgs[0].startswith("  cover search failed: iTunes")


def test_musicbrainz_spacing_and_503_retry(monkeypatch):
    import urllib.error
    answers = [urllib.error.HTTPError("u", 503, "busy", None, None), b"ok"]
    calls, sleeps = [], []

    def fake_fetch(url):
        calls.append(url)
        a = answers.pop(0)
        if isinstance(a, Exception):
            raise a
        return a
    monkeypatch.setattr(cover, "fetch", fake_fetch)
    cover._mb["last"] = 0.0
    assert cover.fetch_musicbrainz("u", sleep=sleeps.append) == b"ok"
    assert len(calls) == 2 and 1 in sleeps                 # backed off 1 s, then retried
    assert any(0 < s <= cover.MB_INTERVAL for s in sleeps)  # kept 1 request/s
    monkeypatch.setattr(cover, "fetch", lambda url: (_ for _ in ()).throw(
        urllib.error.HTTPError("u", 404, "nope", None, None)))
    with pytest.raises(urllib.error.HTTPError):
        cover.fetch_musicbrainz("u", sleep=lambda s: None)   # other errors aren't retried


def test_to_jpeg_square_crop():
    PIL = pytest.importorskip("PIL.Image")
    import io
    buf = io.BytesIO()
    PIL.new("RGB", (160, 90), "red").save(buf, "PNG")
    out = PIL.open(io.BytesIO(cover.to_jpeg(buf.getvalue(), square=True)))
    assert out.format == "JPEG" and out.size == (90, 90)


def test_auto_cover_falls_back_to_thumbnail(monkeypatch, tmp_path):
    monkeypatch.setattr(cover, "search_covers", lambda a, t, log: [cover.Candidate("bad", "", "X", "iTunes")])
    saved = []

    def fake_save(url, dst, square=False):
        if url == "bad":
            raise OSError("404")
        saved.append((url, square))
        return dst
    monkeypatch.setattr(cover, "save_cover", fake_save)
    dst, how = cover.auto_cover("A", "B", str(tmp_path / "c.jpg"), "thumb")
    assert how == "video thumbnail" and saved == [("thumb", True)]


def test_ffmpeg_commands():
    cmd = audio_extract.mp3_cmd("ffmpeg", "v.mp4", "s.mp3", "Oasis", "Wonderwall")
    assert cmd[-1] == "s.mp3" and "320k" in cmd and "artist=Oasis" in cmd
    copy = audio_extract.silent_video_cmd("ffmpeg", "v.mp4", "o.mp4", copy=True)
    assert "-an" in copy and copy[copy.index("-c:v") + 1] == "copy"
    enc = audio_extract.silent_video_cmd("ffmpeg", "v.webm", "o.mp4", copy=False)
    assert enc[enc.index("-c:v") + 1] == "libx264"


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")
def test_ffmpeg_extract_and_strip_for_real(tmp_path):
    src = str(tmp_path / "in.mp4")
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i",
                    "testsrc=size=160x120:rate=10:duration=1", "-f", "lavfi", "-i",
                    "sine=frequency=440:duration=1", "-c:v", "libx264", "-c:a", "aac",
                    "-shortest", src], check=True)
    mp3 = audio_extract.extract_mp3(src, str(tmp_path / "s.mp3"), "A", "B")
    out = audio_extract.silent_video(src, str(tmp_path / "s.mp4"), "avc1.64001F")
    probe = subprocess.run(["ffmpeg", "-hide_banner", "-i", out], capture_output=True, text=True).stderr
    assert "Video: h264" in probe and "Audio:" not in probe
    import mutagen
    assert str(mutagen.File(mp3, easy=True)["artist"][0]) == "A"


class _Fake403YDL:
    """yt-dlp stand-in whose download is refused with HTTP 403 `fails` times."""
    calls = 0
    removed = 0
    fails = 1

    def __init__(self, opts):
        self.opts = opts
        self.cache = self

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def remove(self):
        type(self).removed += 1

    def extract_info(self, url, download):
        from yt_dlp.utils import DownloadError
        type(self).calls += 1
        if type(self).calls <= type(self).fails:
            raise DownloadError("ERROR: unable to download video data: HTTP Error 403: Forbidden")
        return {"filepath": "x.mp4", "vcodec": "avc1"}


def _fake_ydl(monkeypatch, fails):
    pytest.importorskip("yt_dlp")
    fake = type("F", (_Fake403YDL,), {"calls": 0, "removed": 0, "fails": fails})
    monkeypatch.setattr(video, "_ydl", lambda opts=None: fake(opts or {}))
    return fake


def test_a_403_clears_the_cache_and_retries_once(monkeypatch):
    fake = _fake_ydl(monkeypatch, fails=1)
    said = []
    path, info = video.download("https://youtu.be/abc", "stem", progress=said.append)
    assert path == "x.mp4" and fake.calls == 2 and fake.removed == 1
    assert any("403" in s for s in said)


def test_a_lasting_403_says_to_update_yt_dlp(monkeypatch):
    fake = _fake_ydl(monkeypatch, fails=99)
    with pytest.raises(video.DownloadFailed) as e:
        video.download("https://youtu.be/abc", "stem")
    assert fake.calls == 2                                   # one retry, no more
    first, *rest = str(e.value).splitlines()
    assert "403" in first and "update yt-dlp" in first      # the Downloads row shows this
    assert any("Install.bat" in ln for ln in rest)
    assert any("HTTP Error 403" in ln for ln in rest)        # yt-dlp's own words kept


def test_other_download_errors_are_not_retried(monkeypatch):
    pytest.importorskip("yt_dlp")
    from yt_dlp.utils import DownloadError
    calls = []

    class F(_Fake403YDL):
        def extract_info(self, url, download):
            calls.append(url)
            raise DownloadError("ERROR: [youtube] abc: Video unavailable")
    monkeypatch.setattr(video, "_ydl", lambda opts=None: F(opts or {}))
    with pytest.raises(video.DownloadFailed, match="(?s)won't play this video.*Video unavailable"):
        video.download("https://youtu.be/abc", "stem")
    assert len(calls) == 1


def test_an_unavailable_video_says_so_without_colour_codes():
    err = "\x1b[0;31mERROR:\x1b[0m [youtube] x: Video unavailable. This video is not available"
    msg = video.explain_error(err)
    first, *rest = msg.splitlines()
    assert "\x1b" not in msg and "ERROR:" not in msg
    assert "won't play" in first and "choose another video" in first
    assert rest == ["  (yt-dlp said: [youtube] x: Video unavailable. "
                    "This video is not available)"]


def test_other_errors_lose_colour_codes_but_keep_their_words():
    msg = video.explain_error("\x1b[0;31mERROR:\x1b[0m Requested format is not available")
    assert msg == "Download failed: Requested format is not available"


def test_yt_dlp_is_asked_for_no_colour():
    pytest.importorskip("yt_dlp")
    with video._ydl() as y:
        assert y.params["color"] == {"stdout": "no_color", "stderr": "no_color"}


def test_yt_dlp_messages_stay_out_of_the_terminal():
    pytest.importorskip("yt_dlp")
    with video._ydl() as y:
        assert isinstance(y.params["logger"], video._QuietLogger)


def test_max_height_reads_the_format_list(monkeypatch):
    class FakeYDL:
        def __init__(self, opts):
            self.opts = opts

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def extract_info(self, url, download):
            assert not download and url == "https://www.youtube.com/watch?v=a1"
            return {"formats": [{"height": 2160, "vcodec": "none"},   # audio only
                                {"height": 720, "vcodec": "avc1"}, {"vcodec": "vp9"},
                                {"height": 1080, "vcodec": "vp9"}]}
    monkeypatch.setattr(video, "_ydl", lambda opts=None: FakeYDL(opts or {}))
    assert video.max_height("https://www.youtube.com/watch?v=a1&list=PL1") == 1080


AGE_MSG = ("ERROR: [youtube] c023U4oQGr4: Sign in to confirm your age. This video may be "
           "inappropriate for some users. Use --cookies-from-browser or --cookies for the "
           "authentication.")


def test_age_restricted_videos_get_their_own_error(monkeypatch, tmp_path):
    from yt_dlp.utils import DownloadError
    assert video.explain_error(AGE_MSG) == video.AGE_RESTRICTED
    assert "\n" not in video.AGE_RESTRICTED and "Pick another one" in video.AGE_RESTRICTED

    class FakeYDL:
        def __init__(self, opts=None):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def extract_info(self, url, download):
            raise DownloadError(AGE_MSG)
    monkeypatch.setattr(video, "_ydl", FakeYDL)
    import pytest
    with pytest.raises(video.AgeRestricted, match="age-restricted on YouTube"):
        video.download("https://www.youtube.com/watch?v=c023U4oQGr4", str(tmp_path / "d"))
    with pytest.raises(video.AgeRestricted):
        video.max_height("https://www.youtube.com/watch?v=c023U4oQGr4")
    assert issubclass(video.AgeRestricted, video.DownloadFailed)
    assert video.AgeRestricted.expected            # worker.py: no traceback for it


BOT_MSG = ("ERROR: [youtube] IIEVqFB4WUo: Sign in to confirm you’re not a bot. This helps "
           "protect our community. Use --cookies-from-browser or --cookies for the "
           "authentication.")


def test_youtube_bot_check_gets_its_own_error(monkeypatch, tmp_path):
    """The message from a real download (with YouTube's curly apostrophe)."""
    from yt_dlp.utils import DownloadError

    from ultrastar.sources import ytmatch
    assert video.is_bot_check(BOT_MSG) and not video.is_bot_check(AGE_MSG)
    assert video.explain_error(BOT_MSG) == video.BOT_CHECK and "\n" not in video.BOT_CHECK

    class FakeYDL:
        def __init__(self, opts=None):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def extract_info(self, url, download):
            raise DownloadError(BOT_MSG)
    monkeypatch.setattr(video, "_ydl", FakeYDL)
    monkeypatch.setattr(ytmatch, "_ydl", FakeYDL)
    import pytest
    with pytest.raises(video.BotCheck):
        video.download("https://www.youtube.com/watch?v=IIEVqFB4WUo", str(tmp_path / "d"))
    with pytest.raises(video.BotCheck):
        video.max_height("https://www.youtube.com/watch?v=IIEVqFB4WUo")
    with pytest.raises(video.BotCheck):
        ytmatch.search("Oasis Wonderwall")
    assert video.BotCheck.expected                   # no traceback in the log


# ---- optional: the user's YouTube login from a browser (never a real browser here) ----
class _FakeYoutubeDL:
    made = []
    fail = None

    def __init__(self, params):
        self.params = params
        _FakeYoutubeDL.made.append(params)

    @property
    def cookiejar(self):
        if _FakeYoutubeDL.fail:
            raise _FakeYoutubeDL.fail
        return {}


def _fake_ytdlp(monkeypatch):
    import yt_dlp
    _FakeYoutubeDL.made, _FakeYoutubeDL.fail = [], None
    monkeypatch.setattr(yt_dlp, "YoutubeDL", _FakeYoutubeDL)


def test_youtube_login_is_off_unless_chosen_and_then_used_everywhere(monkeypatch):
    from ultrastar import settings
    _fake_ytdlp(monkeypatch)
    assert video.cookie_browser() == ""
    video._ydl({"skip_download": True})
    assert "cookiesfrombrowser" not in _FakeYoutubeDL.made[-1]
    settings.put(video.COOKIE_SETTING, "firefox")
    assert video.cookie_browser() == "firefox"
    video._ydl({"skip_download": True})                  # downloads, searches, Watch...
    assert _FakeYoutubeDL.made[-1]["cookiesfrombrowser"] == ("firefox",)
    settings.put(video.COOKIE_SETTING, "netscape")       # not a browser we offer: off
    assert video.cookie_browser() == ""


def test_a_login_that_cannot_be_read_says_what_to_do(monkeypatch):
    import pytest

    from ultrastar import settings
    _fake_ytdlp(monkeypatch)
    settings.put(video.COOKIE_SETTING, "chrome")
    _FakeYoutubeDL.fail = OSError("Could not copy Chrome cookie database. See "
                                  "https://github.com/yt-dlp/yt-dlp/issues/7271")
    with pytest.raises(video.CookieError) as got:
        video._ydl()
    msg = str(got.value)
    assert msg.startswith("Couldn't read your YouTube login from Chrome (Could not copy")
    assert "close Chrome, or use Firefox instead" in msg and "\n" not in msg
    assert video.CookieError.expected                    # no traceback in the log
    assert video.is_cookie_error("ERROR: could not find firefox cookies database in x")
    assert not video.is_cookie_error(AGE_MSG)


def test_messages_follow_the_login_setting():
    from ultrastar import settings
    from ultrastar.sources import ytmatch
    assert "use your YouTube login from Firefox" in video.bot_check_text()
    assert str(video.AgeRestricted()) == video.AGE_RESTRICTED
    c = {"url": "https://www.youtube.com/watch?v=aaaaaaaaaaa", "age_limit": 18}
    assert ytmatch.is_restricted(c)
    settings.put(video.COOKIE_SETTING, "firefox")
    assert "your Firefox login was used" in video.bot_check_text()
    assert video.is_bot_check(video.bot_check_text())
    assert "Firefox login can't open it" in str(video.AgeRestricted())
    assert not ytmatch.is_restricted(c)                  # the login can open it: try it
