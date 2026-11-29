"""Gaps the module tests didn't reach: LRCLIB lookup (mocked network), audio
tags and embedded covers (real mutagen on a tiny generated MP3), library
rename/trash edge cases, the yt-dlp download wrapper and ffmpeg lookup."""
import io
import json
import os
import sys
import types
import urllib.error

import pytest

from ultrastar import library, lyrics, metadata
from ultrastar.sources import audio_extract, video


# ------------------------------------------------------------ LRCLIB lookup ---
class FakeHTTP:
    """urllib.request.urlopen stand-in: url substring -> JSON or exception."""

    def __init__(self, routes):
        self.routes, self.urls = routes, []

    def __call__(self, req, timeout=None):
        url = req.full_url
        self.urls.append(url)
        assert "User-Agent" in req.headers or "User-agent" in req.headers
        for key, val in self.routes.items():
            if key in url:
                if isinstance(val, Exception):
                    raise val
                return io.BytesIO(json.dumps(val).encode())
        raise AssertionError(f"unexpected url {url}")


def http_error(code):
    return urllib.error.HTTPError("u", code, "x", {}, None)


def test_fetch_lyrics_prefers_synced_of_the_same_length(monkeypatch):
    fake = FakeHTTP({
        "/get?": {"artistName": "Oasis", "trackName": "Wonderwall", "duration": 259,
                  "plainLyrics": "plain only", "syncedLyrics": None},
        "/search?": [{"duration": 300, "plainLyrics": "far", "syncedLyrics": "[00:01.00]far"},
                     {"duration": 260, "plainLyrics": "near", "syncedLyrics": "[00:01.00]near"},
                     "junk"],
    })
    monkeypatch.setattr("urllib.request.urlopen", fake)
    logs = []
    got = lyrics.fetch_lyrics("Oasis", "Wonderwall", 258.6, logs.append)
    assert {k: got[k] for k in ("plain", "synced")} == {"plain": "near", "synced": "[00:01.00]near"}
    assert got["duration"] == 260
    assert "duration=259" in fake.urls[0] and "artist_name=Oasis" in fake.urls[0]
    assert any("time-synced" in m for m in logs)


def test_fetch_lyrics_get_404_still_searches(monkeypatch):
    monkeypatch.setattr("urllib.request.urlopen", FakeHTTP({
        "/get?": http_error(404),
        "/search?": [{"duration": 100, "plainLyrics": "words", "syncedLyrics": None}]}))
    got = lyrics.fetch_lyrics("A", "T", 100, lambda m: None)
    assert {k: got[k] for k in ("plain", "synced")} == {"plain": "words", "synced": None}


def test_fetch_lyrics_nothing_found_or_offline(monkeypatch):
    monkeypatch.setattr("urllib.request.urlopen", FakeHTTP({
        "/get?": http_error(404), "/search?": [{"duration": 1}]}))
    logs = []
    assert lyrics.fetch_lyrics("A", "T", 100, logs.append) is None
    assert any("No lyrics found" in m for m in logs)
    monkeypatch.setattr("urllib.request.urlopen", FakeHTTP({
        "/get?": http_error(404), "/search?": urllib.error.URLError("offline")}))
    logs = []
    assert lyrics.fetch_lyrics("A", "T", 100, logs.append) is None
    assert any("lookup failed" in m for m in logs)


def test_parse_lyrics_skips_section_headers_and_blank_lines():
    text = "[Chorus]\n\nHello (hello) world\n(Ooh ooh)\n  Goodbye  \n"
    assert lyrics.parse_lyrics(text) == [["Hello", "world"], ["Goodbye"]]
    assert lyrics.parse_lyrics(text, keep_backing=True) == [
        ["Hello", "(hello)", "world"], ["Goodbye"]]


# ------------------------------------------------------- tags and covers ---
def tiny_mp3(path, **tags):
    """A few silent MPEG-1 Layer III frames plus ID3 tags (mutagen)."""
    mutagen = pytest.importorskip("mutagen")
    from mutagen import id3
    frame = b"\xff\xfb\x90\x64" + b"\x00" * 413          # 128 kbit/s, 44.1 kHz
    with open(path, "wb") as f:
        f.write(frame * 20)
    t = id3.ID3()
    if "title" in tags:
        t.add(id3.TIT2(encoding=3, text=tags["title"]))
    if "artist" in tags:
        t.add(id3.TPE1(encoding=3, text=tags["artist"]))
    if "date" in tags:
        t.add(id3.TDRC(encoding=3, text=tags["date"]))
    if "genre" in tags:
        t.add(id3.TCON(encoding=3, text=tags["genre"]))
    for kind, data, mime in tags.get("pics", []):
        t.add(id3.APIC(encoding=3, mime=mime, type=kind, desc=str(kind), data=data))
    t.save(str(path))
    assert mutagen.File(str(path)) is not None
    return str(path)


def test_read_tags_year_and_title_cleanup(tmp_path):
    p = tiny_mp3(tmp_path / "x.mp3", title="Oasis - Wonderwall", artist="Oasis",
                 date="1995-10-30", genre="Britpop")
    assert metadata.read_tags(p) == {"title": "Wonderwall", "artist": "Oasis",
                                     "year": "1995", "genre": "Britpop"}
    assert metadata.guess_artist_title(p) == ("Oasis", "Wonderwall")


def test_read_tags_of_a_broken_file_is_empty(tmp_path):
    p = tmp_path / "broken.mp3"
    p.write_bytes(b"not audio at all")
    assert metadata.read_tags(str(p)) == {}
    assert metadata.guess_artist_title(str(p)) == ("Unknown", "broken")


def test_embedded_front_cover_is_written_to_the_song_folder(tmp_path):
    src = tmp_path / "src"
    out = tmp_path / "out"
    src.mkdir()
    out.mkdir()
    mp3 = tiny_mp3(src / "A - T.mp3", pics=[(0, b"other", "image/jpeg"),
                                            (3, b"\x89PNGfront", "image/png")])
    logs = []
    tags = metadata.collect_tags(mp3, str(out), "A - T", str(out / "A - T.txt"),
                                 "A", "T", logs.append)
    assert tags == {"COVER": "A - T.png"}
    assert (out / "A - T.png").read_bytes() == b"\x89PNGfront"
    assert any("cover art taken" in m for m in logs)


def test_background_and_uppercase_extensions_are_found(tmp_path):
    src = tmp_path / "src"
    out = tmp_path / "out"
    src.mkdir()
    out.mkdir()
    (src / "A - T.mp3").write_bytes(b"x")
    (src / "A - T [BG].JPG").write_bytes(b"bg")
    (src / "cover.jpg").write_bytes(b"cv")
    (src / "A - T.MKV").write_bytes(b"vid")
    tags = metadata.collect_tags(str(src / "A - T.mp3"), str(out), "A - T",
                                 str(out / "A - T.txt"), "A", "T", lambda m: None)
    assert tags["COVER"] == "A - T.jpg" and (out / "A - T.jpg").read_bytes() == b"cv"
    assert tags["VIDEO"] == "A - T.mkv" and tags["VIDEOGAP"] == "0"
    assert tags["BACKGROUND"] == "A - T [BG].jpg"   # was given the cover's name
    assert (out / tags["BACKGROUND"]).read_bytes() == b"bg"
    assert (out / "A - T.mkv").read_bytes() == b"vid"


def test_carried_file_tags_must_exist(tmp_path):
    out = tmp_path / "out"
    out.mkdir()
    (out / "old.txt").write_text("#ARTIST:A\n#TITLE:T\n#COVER:gone.jpg\n#YEAR:1999\n"
                                 "#BPM:300\n: 0 1 1 a\nE\n", encoding="utf-8")
    (out / "A - T.mp3").write_bytes(b"x")
    tags = metadata.collect_tags(str(out / "A - T.mp3"), str(out), "A - T",
                                 str(out / "A - T.txt"), "A", "T", lambda m: None)
    assert tags.get("YEAR") == "1999" and "COVER" not in tags


# ----------------------------------------------------------------- library ---
def song(tmp_path, name="Old - Song", chart=True):
    d = tmp_path / name
    d.mkdir()
    (d / f"{name}.mp3").write_bytes(b"m")
    (d / f"{name} [BG].jpg").write_bytes(b"b")
    (d / "notes.md").write_text("mine", encoding="utf-8")
    if chart:
        (d / f"{name}.txt").write_text(
            f"#ARTIST:Old\n#TITLE:Song\n#MP3:{name}.mp3\n#BACKGROUND:{name} [BG].jpg\n"
            "#BPM:300\n#GAP:0\n: 0 2 1 la\nE\n", encoding="utf-8")
    return d


def test_rename_case_only_and_files_without_chart(tmp_path):
    d = song(tmp_path, chart=False)
    new = library.rename_song(str(d), "OLD", "SONG")
    assert os.path.basename(new) == "OLD - SONG"
    names = sorted(os.listdir(new))
    assert names == ["OLD - SONG [BG].jpg", "OLD - SONG.mp3", "notes.md"]


def test_rename_rewrites_header_file_tags(tmp_path):
    d = song(tmp_path)
    new = library.rename_song(str(d), " New ", " Name ")
    txt = open(os.path.join(new, "New - Name.txt"), encoding="utf-8").read()
    assert "#ARTIST:New" in txt and "#TITLE:Name" in txt
    assert "#MP3:New - Name.mp3" in txt and "#BACKGROUND:New - Name [BG].jpg" in txt
    assert ": 0 2 1 la" in txt


def test_rename_needs_artist_and_title(tmp_path):
    d = song(tmp_path)
    with pytest.raises(ValueError):
        library.rename_song(str(d), "", "x")


@pytest.mark.skipif(os.name == "nt", reason="the Windows Recycle Bin path is used there")
def test_send_to_trash_uses_send2trash_and_never_deletes(tmp_path, monkeypatch):
    d = song(tmp_path)
    got = []
    monkeypatch.setitem(sys.modules, "send2trash",
                        types.SimpleNamespace(send2trash=got.append))
    library.send_to_trash(str(d))
    assert got == [str(d)] and d.exists()
    monkeypatch.setitem(sys.modules, "send2trash", None)
    with pytest.raises(OSError, match="no trash"):
        library.send_to_trash(str(d))
    assert d.exists()


# ------------------------------------------------------- yt-dlp / ffmpeg ---
class FakeYDL:
    made = []

    def __init__(self, opts):
        self.opts = opts
        FakeYDL.made.append(self)

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def extract_info(self, url, download):
        assert download and "list=" not in url
        for pct in (0, 2, 10, 50, 100):
            for h in self.opts["progress_hooks"]:
                h({"status": "downloading", "downloaded_bytes": pct, "total_bytes": 100})
        self.opts["progress_hooks"][0]({"status": "finished"})
        return {"vcodec": "none", "requested_downloads": [{"filepath": "/x/video.mp4"}],
                "requested_formats": [{"vcodec": "none"}, {"vcodec": "avc1.64001F"}]}


def test_download_options_progress_and_codec(monkeypatch):
    FakeYDL.made.clear()
    monkeypatch.setitem(sys.modules, "yt_dlp", types.SimpleNamespace(YoutubeDL=FakeYDL))
    msgs = []
    path, info = video.download("https://www.youtube.com/watch?v=abc&list=PL1", "/x/video",
                                progress=msgs.append, ffmpeg="/bin/ffmpeg")
    assert path == "/x/video.mp4" and info["vcodec"].startswith("avc1")
    o = FakeYDL.made[0].opts
    assert o["noplaylist"] and o["outtmpl"] == "/x/video.%(ext)s"
    assert o["ffmpeg_location"] == "/bin/ffmpeg" and o["merge_output_format"] == "mp4"
    assert msgs == ["Downloading 0%", "Downloading 10%", "Downloading 50%",
                    "Downloading 100%"]
    # never logs in or uses cookies (CLAUDE.md: the user's own library only)
    assert not any("cookie" in k or k in ("username", "password") for k in o)


def test_find_ffmpeg_order(monkeypatch):
    monkeypatch.setattr(audio_extract.shutil, "which", lambda n: "/usr/bin/ffmpeg")
    assert audio_extract.find_ffmpeg() == "/usr/bin/ffmpeg"
    monkeypatch.setattr(audio_extract.shutil, "which", lambda n: None)
    monkeypatch.setattr(audio_extract.os, "name", "posix")
    monkeypatch.setitem(sys.modules, "imageio_ffmpeg",
                        types.SimpleNamespace(get_ffmpeg_exe=lambda: "/venv/ffmpeg"))
    assert audio_extract.find_ffmpeg() == "/venv/ffmpeg"
    monkeypatch.setitem(sys.modules, "imageio_ffmpeg", None)
    assert audio_extract.find_ffmpeg() is None


def test_ffmpeg_failure_message(monkeypatch):
    import subprocess
    monkeypatch.setattr(audio_extract.subprocess, "run", lambda cmd, **k:
                        subprocess.CompletedProcess(cmd, 1, "", "a\nb\nInvalid data found"))
    with pytest.raises(RuntimeError, match="Invalid data found"):
        audio_extract._run(["ffmpeg"])


# ------------------------------------------------------------ transcribe ---
def test_transcribe_words_and_gpu_to_cpu_fallback(monkeypatch):
    import numpy as np
    from ultrastar import core, transcribe as tr
    made = []

    class Model:
        def __init__(self, name, device, compute_type):
            made.append((name, device, compute_type))
            self.device = device

        def transcribe(self, y, **kw):
            assert y.dtype == np.float32 and kw["word_timestamps"]
            assert kw["language"] == "en" and kw["initial_prompt"] == "hello"

            def segs():
                if self.device == "auto":
                    raise RuntimeError("cublas64_12.dll not found")    # GPU error in the generator
                W = types.SimpleNamespace
                yield W(words=[W(word=" Hello", start=1.0, end=1.4, probability=0.8),
                               W(word=" ", start=1.4, end=1.5, probability=0.1),
                               W(word=" world", start=1.5, end=2.0, probability=0.9)])
                yield W(words=None)
            return segs(), None

    monkeypatch.setitem(sys.modules, "faster_whisper", types.SimpleNamespace(WhisperModel=Model))
    logs = []
    words = tr.transcribe(np.zeros(10, dtype=np.float64), core.Options(mp3="x"),
                          logs.append, prompt="hello")
    assert made == [("medium", "auto", "auto"), ("medium", "cpu", "int8")]
    assert [(w.text, w.start, w.seg_end) for w in words] == [("Hello", 1.0, False),
                                                              ("world", 1.5, True)]
    assert words[0].prob == pytest.approx(0.8)
    assert any("retrying on CPU" in m for m in logs)


def test_transcribe_reuses_the_loaded_model(monkeypatch):
    """The lyric-free second pass must not load Whisper again; a new (stub)
    WhisperModel class is never served a model cached from another one."""
    import numpy as np
    from ultrastar import core, transcribe as tr
    made = []

    class Model:
        def __init__(self, name, device, compute_type):
            made.append(device)

        def transcribe(self, y, **kw):
            return iter([]), None
    monkeypatch.setitem(sys.modules, "faster_whisper", types.SimpleNamespace(WhisperModel=Model))
    opts = core.Options(mp3="x")
    tr.transcribe(np.zeros(10), opts, lambda m: None)
    tr.transcribe_clips(np.zeros(16000 * 5), 16000, [(1.0, 2.0), (3.0, 4.0)], opts, lambda m: None)
    assert made == ["auto"]
