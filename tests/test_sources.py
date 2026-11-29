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
