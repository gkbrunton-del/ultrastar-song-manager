"""Tk preview window: drawing, seeking, zoom and playback state, using a fake
pygame so no sound card is needed.  Skipped without Tk or a display."""
import sys
import types

import pytest

from ultrastar import preview

tk = pytest.importorskip("tkinter")


@pytest.fixture
def root():
    try:
        r = tk.Tk()
    except tk.TclError as e:
        pytest.skip(f"no display: {e}")
    r.withdraw()
    yield r
    try:
        r.destroy()
    except tk.TclError:
        pass


class FakeMusic:
    """pygame.mixer.music stand-in with a manual clock (ms since play)."""
    def __init__(self):
        self.ms, self.state, self.calls = 0, "stopped", []

    def load(self, path):
        self.calls.append(("load", path))

    def play(self, start=0.0):
        self.calls.append(("play", start))
        self.ms, self.state = 0, "playing"

    def pause(self):
        self.calls.append(("pause",))
        self.state = "paused"

    def unpause(self):
        self.calls.append(("unpause",))
        self.state = "playing"

    def stop(self):
        self.state = "stopped"

    def unload(self):
        self.calls.append(("unload",))

    def set_volume(self, v):
        self.volume = v

    def get_pos(self):
        return -1 if self.state == "ended" else self.ms


@pytest.fixture
def fake_pygame(monkeypatch):
    music = FakeMusic()
    pg = types.SimpleNamespace(error=RuntimeError,
                               mixer=types.SimpleNamespace(init=lambda: None, music=music,
                                                           get_init=lambda: True,
                                                           quit=lambda: None))
    monkeypatch.setitem(sys.modules, "pygame", pg)
    return music


def write(p, notes, mp3=None):
    lines = ["#TITLE:T", "#ARTIST:A", "#BPM:300", "#GAP:1000"]
    if mp3:
        lines.append(f"#MP3:{mp3}")
    p.write_text("\n".join(lines + notes + ["E"]), encoding="utf-8")
    return str(p)


NOTES = [": 0 4 10 Hel", ": 4 4 12 lo", "- 10", "* 12 8 14  world", ": 20 4 14 ~"]


def items(cv, kind):
    return [i for i in cv.find_all() if cv.type(i) == kind]


def test_display_only_when_mp3_missing(tmp_path, root):
    chart = write(tmp_path / "c.txt", NOTES, mp3="missing.mp3")
    ref = write(tmp_path / "r.txt", [": 1 4 10 Hel", ": 5 4 11 lo", ": 13 8 14  world"])
    pw = preview.PreviewWindow(root, chart, ref)
    root.update()
    assert pw.pg is None and "not found" in pw.audio_msg
    assert len(items(pw.cv, "rectangle")) == 4 + 3          # notes + reference outlines
    assert "world" in [pw.cv.itemcget(i, "text") for i in items(pw.cv, "text")]
    w0 = float(pw.cv.cget("scrollregion").split()[2])
    pw.zoom(1.4)
    assert float(pw.cv.cget("scrollregion").split()[2]) == pytest.approx(w0 * 1.4)
    pw.seek(2.0)
    assert pw.position() == 2.0
    assert pw.cv.coords(pw.cursor)[0] == pytest.approx(2.0 * pw.pps)
    pw.toggle()                                             # no audio: no crash
    assert not pw.playing
    pw.win.destroy()
    root.update()
    assert not pw.alive


def test_playback_seek_pause_and_end(tmp_path, root, fake_pygame):
    (tmp_path / "song.mp3").write_bytes(b"")
    pw = preview.PreviewWindow(root, write(tmp_path / "c.txt", NOTES, mp3="song.mp3"))
    root.update()
    m = fake_pygame
    assert pw.pg is not None
    pw.seek(1.5)                                    # seek while stopped -> paused at 1.5
    assert m.calls[-2:] == [("play", 1.5), ("pause",)] and not pw.playing
    pw.toggle()                                     # resume
    assert pw.playing and m.calls[-1] == ("unpause",)
    m.ms = 700
    assert pw.position() == pytest.approx(2.2)
    pw.seek(3.0)                                    # seek while playing keeps playing
    assert m.calls[-1] == ("play", 3.0) and pw.playing
    pw.toggle()
    assert not pw.playing and m.calls[-1] == ("pause",)
    pw.toggle()
    m.state = "ended"                               # song finished
    assert pw.position() == pytest.approx(pw.duration) and not pw.playing
    pw.toggle()                                     # Play again restarts from the top
    assert m.calls[-1] == ("play", 0.0) and pw.playing
    pw.win.destroy()
    root.update()
    assert m.calls[-1] == ("unload",)          # the mp3 isn't kept open (Rename/Delete)


def test_space_with_focused_button_toggles_once(tmp_path, root, fake_pygame):
    (tmp_path / "song.mp3").write_bytes(b"")
    pw = preview.PreviewWindow(root, write(tmp_path / "c.txt", NOTES, mp3="song.mp3"))
    root.update()
    assert str(pw.play_btn.cget("takefocus")) in ("0", "False")
    pw.toggle()
    assert pw.playing
    pw.win.destroy()
    root.update()


def test_format_without_seek_falls_back_to_start(tmp_path, root, fake_pygame):
    (tmp_path / "song.wav").write_bytes(b"")
    pw = preview.PreviewWindow(root, write(tmp_path / "c.txt", NOTES, mp3="song.wav"))
    root.update()

    def no_seek(start=0.0):
        if start:
            raise RuntimeError("Position not implemented for music type")
        fake_pygame.calls.append(("play", 0.0))
        fake_pygame.ms, fake_pygame.state = 0, "playing"
    fake_pygame.play = no_seek
    pw.seek(5.0)
    assert pw.position() == 0.0 and "can't seek" in pw.info_lbl.cget("text")
    pw.win.destroy()
    root.update()


# ---------------------------------------------- lyric lane layout (no Tk) ---
SONG = {"notes": [dict(start=0.0, text="Won"), dict(start=0.2, text="der"),
                  dict(start=0.4, text="~"), dict(start=0.6, text="wall"),
                  dict(start=1.0, text=" now"), dict(start=2.0, text="Next")],
        "cuts": [1.5]}


def chars(t):                       # fake font: 6 px per character
    return 6 * len(t)


def test_lyric_items_syllables_and_words():
    assert preview.lyric_items(SONG) == [(0.0, "Won"), (0.2, "der"), (0.6, "wall"),
                                         (1.0, "now"), (2.0, "Next")]
    assert preview.lyric_items(SONG, "words") == [(0.0, "Wonderwall"), (1.0, "now"),
                                                  (2.0, "Next")]   # new line: new word


def test_layout_stacks_instead_of_overlapping():
    items = [(0.0, "aaaa"), (0.05, "bbbb"), (0.1, "cccc"), (0.15, "dddd")]
    placed, dropped = preview.layout_lyrics(items, 100, chars, rows=3)
    assert [r for _, r, _ in placed] == [0, 1, 2] and dropped == 1
    placed, dropped = preview.layout_lyrics(items, 1000, chars, rows=3)
    assert dropped == 0 and all(r == 0 for _, r, _ in placed)


def test_fit_text_and_line_overview():
    assert preview.fit_text("hello world", 1000, chars) == "hello world"
    t = preview.fit_text("hello world", 40, chars)
    assert t.endswith("…") and chars(t) <= 40
    lines = [(0.0, 1.0, "Today is gonna be the day"), (1.0, 2.0, "That they're gonna"),
             (2.0, 3.0, "throw it back to you")]
    placed = preview.layout_lines(lines, 50, chars, rows=2)
    assert [r for _, r, _ in placed] == [0, 1, 0]
    x0, _, t0 = placed[0]
    assert x0 + chars(t0) <= placed[2][0] - 6          # ends before next label in row


def test_zooming_out_switches_from_syllables_to_words(tmp_path, root):
    notes = []
    for k in range(40):                                # syllables 0.4 s apart
        notes.append(f": {k * 8} 2 10 {'' if k % 4 == 0 else ' '}syl{k}")
        if k % 8 == 7:
            notes.append(f"- {k * 8 + 4}")
    pw = preview.PreviewWindow(root, write(tmp_path / "c.txt", notes))
    root.update()
    modes = []
    for _ in range(8):
        modes.append(pw.lyric_mode)
        assert pw.lyric_dropped == 0
        pw.zoom(0.7)
        root.update()
    assert modes[0] == "syllables" and modes[-1] in ("words", "lines")
    texts = [pw.cv.itemcget(i, "text") for i in items(pw.cv, "text")]
    assert any(t.startswith("syl") for t in texts)
    pw.win.destroy()
    root.update()
