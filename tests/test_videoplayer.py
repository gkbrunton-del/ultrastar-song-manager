"""Watching a video in the app (videoplayer.py): the download cache.  No
network: the yt-dlp download and ffmpeg are stood in for."""
import os
import time

import pytest

from ultrastar import videoplayer
from ultrastar.sources import audio_extract, video


def test_video_id_from_links():
    assert videoplayer.video_id("https://www.youtube.com/watch?v=abc123XYZ") == "abc123XYZ"
    assert videoplayer.video_id("https://youtu.be/abc123XYZ?t=4") == "abc123XYZ"
    assert len(videoplayer.video_id("https://example.com/x")) == 16


def test_fetch_downloads_once_with_the_watch_format_and_prunes(tmp_path, monkeypatch):
    calls = []

    def download(url, stem, progress, ffmpeg, fmt):
        calls.append((url, fmt))
        progress("Downloading 50%")
        open(stem + ".mp4", "wb").write(b"v")
        return stem + ".mp4", {}

    def mp3(src, dst, artist="", title="", ffmpeg=None):
        open(dst, "wb").write(b"a")
        return dst
    monkeypatch.setattr(video, "download", download)
    monkeypatch.setattr(audio_extract, "extract_mp3", mp3)
    monkeypatch.setattr(audio_extract, "find_ffmpeg", lambda: "ffmpeg")
    folder = str(tmp_path / "watch")
    said = []
    v, a = videoplayer.fetch("https://youtu.be/vid000001", folder, said.append)
    assert os.path.basename(v) == "vid000001.mp4" and os.path.basename(a) == "vid000001.mp3"
    assert calls == [("https://youtu.be/vid000001", video.WATCH_FORMAT)]
    assert "Downloading 50%" in said
    assert videoplayer.fetch("https://youtu.be/vid000001", folder) == (v, a)
    assert len(calls) == 1                                  # from the cache
    for i in range(2, 10):
        videoplayer.fetch(f"https://youtu.be/vid00000{i}", folder)
        time.sleep(0.01)
    stems = {os.path.splitext(f)[0] for f in os.listdir(folder)}
    assert len(stems) == videoplayer.KEEP and "vid000009" in stems


def test_fetch_picture_gets_only_a_small_picture_once(tmp_path, monkeypatch):
    calls = []

    def download(url, stem, progress, ffmpeg, fmt):
        calls.append(fmt)
        progress("Downloading 40%")
        open(stem + ".mp4", "wb").write(b"v")
        return stem + ".mp4", {}
    monkeypatch.setattr(video, "download", download)
    monkeypatch.setattr(audio_extract, "find_ffmpeg", lambda: "ffmpeg")
    monkeypatch.setattr(audio_extract, "extract_mp3",
                        lambda *a, **k: pytest.fail("no sound is converted"))
    folder, said = str(tmp_path / "watch"), []
    p = videoplayer.fetch_picture("https://youtu.be/vid000001", folder, said.append)
    assert os.path.basename(p) == "vid000001.picture.mp4" and said == ["Downloading 40%"]
    assert calls == [video.PICTURE_FORMAT] and "height<=480" in video.PICTURE_FORMAT
    assert videoplayer.fetch_picture("https://youtu.be/vid000001", folder) == p
    assert len(calls) == 1                                  # from the cache
