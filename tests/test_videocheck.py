"""Better video check (videocheck.py): which YouTube video counts as better.
Search, video sizes and lengths are faked: no network, no ffmpeg."""
import threading

from ultrastar import library, videocheck
from ultrastar.sources import audio_extract, webcache, ytmatch

OFFICIAL = {"url": "https://www.youtube.com/watch?v=off", "title": "Oasis - Wonderwall "
            "(Official Video)", "channel": "Oasis", "duration": 258}
LYRICS = {"url": "https://www.youtube.com/watch?v=lyr", "title": "Oasis Wonderwall lyrics",
          "channel": "someone", "duration": 258}
LIVE = {"url": "https://www.youtube.com/watch?v=live", "title": "Oasis - Wonderwall live "
        "at Knebworth", "channel": "Oasis", "duration": 300}


def entry(tmp_path, name="Oasis - Wonderwall", video=True):
    d = tmp_path / name
    d.mkdir()
    (d / f"{name}.mp3").write_bytes(b"x")
    if video:
        (d / f"{name}.mp4").write_bytes(b"x")
    return library.read_song(str(d))


def run(e, cands, heights, height=360, monkeypatch=None, length=258.0):
    if monkeypatch:
        monkeypatch.setattr(videocheck, "music_length", lambda e: length)
    asked = []
    r = videocheck.check_song(
        e, find=lambda a, t, length=0: {"candidates": list(cands)},
        height_of=lambda url: asked.append(url) or heights[url],
        probe=lambda p: (height, 258.0))
    return r, asked


def test_a_sharper_official_video_is_better(tmp_path, monkeypatch):
    e = entry(tmp_path)
    r, asked = run(e, [LYRICS, OFFICIAL, LIVE], {OFFICIAL["url"]: 2160}, monkeypatch=monkeypatch)
    assert r.better["url"] == OFFICIAL["url"]
    assert r.better["height"] == 1080            # what a download gets at most
    assert r.height == 360 and r.score is None   # nothing known about the current one
    assert asked == [OFFICIAL["url"]]            # best first, stops at the first hit


def test_no_better_when_the_picture_is_not_sharper_or_already_1080p(tmp_path, monkeypatch):
    e = entry(tmp_path)
    r, _ = run(e, [OFFICIAL], {OFFICIAL["url"]: 360}, monkeypatch=monkeypatch)
    assert r.better is None and r.note == "no better video found"
    r, asked = run(e, [OFFICIAL], {OFFICIAL["url"]: 1080}, height=1080,
                   monkeypatch=monkeypatch)
    assert r.better is None and r.note == "already 1080p" and asked == []


def test_unknown_current_video_needs_a_high_score_and_the_right_length(tmp_path, monkeypatch):
    e = entry(tmp_path)
    heights = {c["url"]: 1080 for c in (OFFICIAL, LYRICS, LIVE)}
    r, _ = run(e, [LYRICS, LIVE], heights, monkeypatch=monkeypatch)
    assert r.better is None                       # neither scores "High"
    r, _ = run(e, [OFFICIAL], heights, monkeypatch=monkeypatch, length=200.0)
    assert r.better is None                       # 58 s longer than the music


def test_a_remembered_source_sets_the_bar_and_is_never_suggested(tmp_path, monkeypatch):
    e = entry(tmp_path)
    videocheck.remember_source(e.folder, LYRICS["url"], {
        "title": LYRICS["title"], "uploader": "someone", "duration": 258, "height": 360})
    src = videocheck.current_source(e)
    assert src["url"] == LYRICS["url"] and src["how"] == "remembered download"
    heights = {LYRICS["url"]: 1080, OFFICIAL["url"]: 720}
    r, _ = run(e, [LYRICS, OFFICIAL], heights, monkeypatch=monkeypatch)
    assert r.score == ytmatch.score(LYRICS, e.artist, e.title, 258.0)[0]
    assert r.better["url"] == OFFICIAL["url"]     # the same upload is skipped
    # the current one is the official video: a lyrics upload scores lower
    videocheck.remember_source(e.folder, OFFICIAL["url"], OFFICIAL)
    r, _ = run(e, [OFFICIAL, LYRICS], heights, monkeypatch=monkeypatch)
    assert r.better is None


def test_a_video_picked_in_music_search_stands_in(tmp_path):
    e = entry(tmp_path)
    assert videocheck.current_source(e) is None
    ytmatch.choose(e.artist, e.title, OFFICIAL)
    assert videocheck.current_source(e)["how"] == "picked in Music Search"


def test_songs_without_a_video_are_left_to_repair(tmp_path):
    e = entry(tmp_path, video=False)
    r = videocheck.check_song(e, find=lambda *a, **k: 1 / 0)
    assert r.better is None and "Repair" in r.note


def test_check_songs_reports_each_stops_and_survives_errors(tmp_path):
    es = [entry(tmp_path, n) for n in ("A - One", "B - Two", "C - Three")]
    stop, seen = threading.Event(), []

    def check(e):
        if e.name == "A - One":
            raise RuntimeError("HTTP Error 429: Too Many Requests\nmore")
        stop.set()
        return videocheck.Result(e, note="no better video found")
    got = videocheck.check_songs(es, seen.append, stop, check=check)
    assert [r.entry.name for r in got] == ["A - One", "B - Two"] and seen == got
    assert got[0].note == "failed: HTTP Error 429: Too Many Requests"


def test_candidate_heights_are_cached(monkeypatch):
    from ultrastar.sources import video
    calls = []
    monkeypatch.setattr(video, "max_height", lambda url: calls.append(url) or 720)
    assert videocheck.candidate_height("u1") == 720 == videocheck.candidate_height("u1")
    assert calls == ["u1"] and webcache.get("ytheight", "u1") == 720


def test_ffmpeg_info_gives_height_and_length():
    text = ("Input #0, mov,mp4,m4a,3gp,3g2,mj2, from 'x.mp4':\n  Duration: 00:04:18.52, start: "
            "0.000000, bitrate: 1200 kb/s\n  Stream #0:0[0x1](und): Video: h264 (High) "
            "(avc1 / 0x31637661), yuv420p(tv, bt709), 1280x720 [SAR 1:1 DAR 16:9], 25 fps\n")
    assert audio_extract.parse_ffmpeg_info(text) == (720, 258.52)
    assert audio_extract.parse_ffmpeg_info("nothing") == (None, None)


def test_age_restricted_candidates_are_never_suggested(tmp_path, monkeypatch):
    from ultrastar.sources import video
    e = entry(tmp_path)
    marked = dict(OFFICIAL, age_restricted=True)
    r, asked = run(e, [marked], {OFFICIAL["url"]: 1080}, monkeypatch=monkeypatch)
    assert r.better is None and asked == []

    def height_of(url):
        raise video.AgeRestricted()
    monkeypatch.setattr(videocheck, "music_length", lambda e: 258.0)
    r = videocheck.check_song(e, find=lambda a, t, length=0: {"candidates": [dict(OFFICIAL)]},
                              height_of=height_of, probe=lambda p: (360, 258.0))
    assert r.better is None and ytmatch.is_restricted(OFFICIAL)     # remembered


def test_result_carries_the_video_and_music_lengths(tmp_path, monkeypatch):
    e = entry(tmp_path)
    r, _ = run(e, [OFFICIAL], {OFFICIAL["url"]: 1080}, monkeypatch=monkeypatch, length=257.0)
    assert (r.video_len, r.music_len) == (258.0, 257.0)


def test_a_bot_check_stops_the_better_video_search(tmp_path):
    from ultrastar.sources import video
    es = [entry(tmp_path, n) for n in ("A - One", "B - Two", "C - Three")]
    asked = []

    def check(e):
        asked.append(e.name)
        raise video.BotCheck()
    got = videocheck.check_songs(es, check=check)
    assert asked == ["A - One"] and got[0].note.startswith("failed: YouTube wants this PC")
