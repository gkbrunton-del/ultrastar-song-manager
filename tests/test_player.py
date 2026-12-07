"""Song Preview: media lookup, line timing, bar layout, lyric colouring, and a
Tk smoke test (skipped without a display)."""
import pytest

from ultrastar import player
from ultrastar.chartdoc import ChartDoc

CHART = ["#TITLE:T", "#ARTIST:A", "#MP3:missing.mp3", "#BPM:300", "#GAP:1000",
         ": 0 4 10 Hel", ": 4 4 12 lo", "- 10", "* 12 8 14  world", ": 20 4 14 ~", "E"]


def chart(tmp_path, extra=()):
    p = tmp_path / "A - T.txt"
    p.write_text("\n".join(CHART[:5] + list(extra) + CHART[5:]) + "\n", encoding="utf-8")
    return str(p)


def test_find_media_prefers_tag_then_own_name(tmp_path):
    c = chart(tmp_path)
    assert player.find_media(c, "", player.VIDEO_EXTS) is None
    (tmp_path / "other.MP4").write_bytes(b"")
    assert player.find_media(c, "", player.VIDEO_EXTS).endswith("other.MP4")
    (tmp_path / "A - T.avi").write_bytes(b"")
    assert player.find_media(c, "", player.VIDEO_EXTS).endswith("A - T.avi")
    (tmp_path / "clip.mpg").write_bytes(b"")
    assert player.find_media(c, "clip.mpg", player.VIDEO_EXTS).endswith("clip.mpg")
    assert player.find_media(c, "gone.mpg", player.VIDEO_EXTS).endswith("A - T.avi")


def test_lines_and_timing(tmp_path):
    doc = ChartDoc(chart(tmp_path))
    lines = player.song_lines(doc)
    assert [[n["text"] for n in ln] for ln in lines] == [["Hel", "lo"], [" world", "~"]]
    assert lines[0][0]["start"] == pytest.approx(1.0)          # GAP 1000 ms
    assert lines[1][0]["start"] == pytest.approx(1.0 + 12 * 15 / 300)
    assert player.line_at(lines, 0.0) == 0
    assert player.line_at(lines, lines[0][-1]["end"] + 0.5) == 1   # gap: next line
    assert player.line_at(lines, 999) == 1
    n = lines[0][0]
    assert player.sung_fraction(n, n["start"] - 1) == 0
    assert player.sung_fraction(n, (n["start"] + n["end"]) / 2) == pytest.approx(0.5)
    assert player.sung_fraction(n, n["end"] + 1) == 1
    assert player.video_time(10.0, 2.5) == 12.5


def test_layout_bars_time_left_to_right_pitch_up():
    line = [dict(start=0.0, end=1.0, pitch=10), dict(start=1.0, end=3.0, pitch=14),
            dict(start=3.0, end=4.0, pitch=8)]
    bars = player.layout_bars(line, 100, 900, 200, 400)
    assert bars[0][0] == pytest.approx(100) and bars[-1][2] <= 900
    assert bars[0][2] <= bars[1][0] + 1e-6                     # in time order
    ys = [(b[1] + b[3]) / 2 for b in bars]
    assert ys[1] < ys[0] < ys[2]                               # higher pitch = higher up
    assert all(200 <= b[1] and b[3] <= 400 for b in bars)


def test_lyric_parts_states():
    line = [dict(start=0, end=1, text="Hel"), dict(start=1, end=2, text="lo"),
            dict(start=2, end=3, text="~"), dict(start=3, end=4, text=" world")]
    assert player.lyric_parts(line, 1.5) == [("Hel", "done", False), ("lo", "now", False),
                                             (" world", "todo", False)]


def test_lyric_parts_mark_freestyle_notes():
    line = [dict(start=0, end=1, text="Hey", kind=":"), dict(start=1, end=2, text=" yeah", kind="F"),
            dict(start=2, end=3, text=" rap", kind="R")]
    assert [free for _t, _s, free in player.lyric_parts(line, 0)] == [False, True, False]


tk = pytest.importorskip("tkinter")


def test_window_runs_without_audio_or_video(tmp_path):
    try:
        root = tk.Tk()
    except tk.TclError as e:
        pytest.skip(f"no display: {e}")
    root.withdraw()
    try:
        w = player.SongPreview(root, chart(tmp_path))
        root.update()
        assert w.pg is None and any("silent" in m for m in w.messages)
        w.toggle()
        assert w.playing
        w.seek(1.1)
        w.draw(1.1)
        texts = [w.cv.itemcget(i, "text") for i in w.cv.find_withtag("ov")
                 if w.cv.type(i) == "text"]
        assert "Hel" in texts and "world" in texts          # current + next line
        assert "0:01" in texts                              # time so far, left of the bar
        assert any(t.startswith("-") for t in texts)        # time left, on the right
        assert len([i for i in w.cv.find_withtag("ov") if w.cv.type(i) == "polygon"]) >= 2
        w.close()
        root.update()
        assert not w.alive
    finally:
        root.destroy()


def test_paused_preview_is_not_redrawn_every_tick(tmp_path):
    try:
        root = tk.Tk()
    except tk.TclError as e:
        pytest.skip(f"no display: {e}")
    root.withdraw()
    try:
        w = player.SongPreview(root, chart(tmp_path))
        root.update()
        drawn = []
        real = w.draw
        w.draw = lambda t: drawn.append(t) or real(t)
        w.playing = False                    # paused at 0
        w.tick()
        w.tick()
        assert len(drawn) <= 1               # the same picture: drawn at most once
        n = len(drawn)
        w.seek(1.1)                          # something changed: drawn again
        w.tick()
        assert len(drawn) == n + 1 and drawn[-1] == pytest.approx(1.1)
        w.tick()
        assert len(drawn) == n + 1
        w.close()
    finally:
        root.destroy()


def test_closing_the_preview_lets_go_of_the_mp3(tmp_path):
    """SDL keeps the mp3 open until unloaded: Rename/Delete/Repair would fail."""
    import types
    try:
        root = tk.Tk()
    except tk.TclError as e:
        pytest.skip(f"no display: {e}")
    root.withdraw()
    try:
        w = player.SongPreview(root, chart(tmp_path))
        root.update()
        calls = []
        music = types.SimpleNamespace(stop=lambda: calls.append("stop"),
                                      unload=lambda: calls.append("unload"))
        w.pg = types.SimpleNamespace(mixer=types.SimpleNamespace(music=music))
        w.close()
        root.update()
        assert calls == ["stop", "unload"]
    finally:
        root.destroy()


def test_video_frames_are_decoded_off_the_tk_thread():
    """A slow drive must not hold up the 30 ms tick: at() answers at once with
    the newest frame decoded so far (F8)."""
    import threading
    import time
    gate = threading.Event()

    class SlowSource:
        fps, length, pos = 25.0, 10.0, -1.0

        def __init__(self, path):
            self.closed = False

        def at(self, t):
            gate.wait(5)
            self.pos = t
            return f"frame@{t}"

        def close(self):
            self.closed = True
    r = player.VideoReader("x.mp4", source=SlowSource)
    t0 = time.monotonic()
    assert r.at(1.0) is None and time.monotonic() - t0 < 0.5
    assert r.at(-1) is None and r.at(99) is None             # before / long after the video
    gate.set()
    for _ in range(100):
        if r.frame is not None:
            break
        time.sleep(0.02)
    assert r.at(1.04) == "frame@1.0" and r.pos == 1.0
    r.close()
    r._thread.join(2)
    assert r.src.closed


def test_watching_a_candidate_shows_the_song_over_its_picture(tmp_path, monkeypatch):
    """Replace Video / Better Video(s) > Watch: the candidate's picture under
    the song's notes, the offset nudged with [ ]; an age-restricted video
    says so, any other failure falls back to the old Watch window."""
    import types

    from ultrastar import videoplayer
    from ultrastar.sources import video
    try:
        root = tk.Tk()
    except tk.TclError as e:
        pytest.skip(f"no display: {e}")
    root.withdraw()
    try:
        made, said, fell = [], [], []
        monkeypatch.setattr(player, "VideoReader", lambda path: types.SimpleNamespace(
            path=path, at=lambda t: None, pos=-1, close=lambda: None))
        monkeypatch.setattr(videoplayer, "fetch_picture",
                            lambda url, progress: progress("Downloading 50%") or "pic.mp4")
        real = player.SongPreview
        monkeypatch.setattr(player, "SongPreview",
                            lambda *a, **k: made.append(real(*a, **k)) or made[-1])
        app = types.SimpleNamespace(root=root, run_bg=lambda fn, done, failed=None,
                                    progress=None: done(fn(progress)))
        player.watch_with_chart(app, "https://youtu.be/x", chart(tmp_path, ["#VIDEOGAP:3"]),
                                "candidate", said.append, lambda: fell.append(1))
        w = made[0]
        assert w.video.path == "pic.mp4" and w.trying and w.videogap == 0.0
        assert "with  candidate" in w.win.title()
        assert said == ["Fetching the video...", "Downloading 50%", ""]
        w.nudge(0.1)
        w.nudge(1.0)
        assert w.videogap == 1.1 and "+1.1 s" in w.video_note()
        w.close()

        def age(fn, done, failed=None, progress=None):
            failed(video.AgeRestricted())
        app.run_bg = age
        player.watch_with_chart(app, "u", chart(tmp_path), report=said.append,
                                fallback=lambda: fell.append(1))
        assert said[-1] == video.AGE_RESTRICTED and fell == []
        app.run_bg = lambda fn, done, failed=None, progress=None: failed(OSError("x"))
        player.watch_with_chart(app, "u", chart(tmp_path), report=said.append,
                                fallback=lambda: fell.append(1))
        assert fell == [1]
        root.update()
    finally:
        root.destroy()
