"""One pygame music stream shared by the player windows (sound.py): a muted
window must not silence the next one, and closing one must not take the
music away from another."""
import types
import wave

import pytest

from ultrastar import sound


class FakeStream:
    """pygame.mixer + music with one loaded file, a volume and a clock."""

    def __init__(self):
        self.loaded, self.volume, self.inited, self.ms = None, 1.0, False, -1
        self.log = []

    def init(self):
        self.inited = True

    def get_init(self):
        return self.inited

    def quit(self):
        self.inited = False
        self.log.append("quit")

    def load(self, path):
        assert self.inited
        self.loaded = path
        self.log.append(("load", path))

    def set_volume(self, v):
        self.volume = v

    def play(self, start=0.0):
        if self.loaded is None:
            raise RuntimeError("music not loaded")
        self.ms = 0
        self.log.append(("play", self.loaded, start))

    def pause(self):
        self.log.append("pause")

    def unpause(self):
        self.log.append("unpause")

    def stop(self):
        self.ms = -1

    def unload(self):
        self.loaded = None

    def get_pos(self):
        return self.ms


@pytest.fixture
def fake():
    s = FakeStream()
    s.music = s
    sound.Music.owner = None
    yield types.SimpleNamespace(mixer=s, error=RuntimeError), s
    sound.Music.owner = None


def test_a_muted_window_does_not_silence_the_next(fake):
    pg, s = fake
    watch = sound.open_music("watch.mp3", pg)
    watch.mixer.music.set_volume(0)                     # Watch: Mute
    watch.mixer.music.unload()
    preview = sound.open_music("song.mp3", pg)
    preview.mixer.music.play(start=0.0)
    assert s.volume == 1.0 and s.loaded == "song.mp3"


def test_closing_one_window_leaves_the_other_its_music(fake):
    pg, s = fake
    editor = sound.open_music("song.mp3", pg)
    preview = sound.open_music("other.mp3", pg)          # takes the stream
    preview.mixer.music.play(start=0.0)
    preview.mixer.music.unload()                         # closed
    assert "quit" in s.log                               # next player: current device
    editor.mixer.music.play(start=5.0)                   # used to be "music not loaded"
    assert s.log[-1] == ("play", "song.mp3", 5.0)


def test_a_paused_window_resumes_where_it_was_after_another_played(fake):
    pg, s = fake
    a = sound.open_music("a.mp3", pg).mixer.music
    a.play(start=10.0)
    s.ms = 3000
    a.pause()
    b = sound.open_music("b.mp3", pg).mixer.music
    b.play()
    assert a.get_pos() == 3000                           # its clock stays where it paused
    a.unpause()                                          # takes the stream back
    assert s.log[-1] == ("play", "a.mp3", 13.0)
    s.ms = 500
    assert a.get_pos() == 3500                           # still counted from its own play
    assert b.get_pos() == -1                             # b lost the stream: "ended"
    b.unload()                                           # not b's any more: a keeps it
    assert s.loaded == "a.mp3"


def test_a_window_keeps_its_own_volume(fake):
    pg, s = fake
    a = sound.open_music("a.mp3", pg).mixer.music
    a.set_volume(0.3)
    b = sound.open_music("b.mp3", pg).mixer.music
    assert s.volume == 1.0
    a.play()
    assert s.volume == 0.3 and a.get_volume() == 0.3


def test_with_the_real_pygame(tmp_path, monkeypatch):
    """The two faults, on pygame itself (no sound device needed)."""
    monkeypatch.setenv("SDL_AUDIODRIVER", "dummy")
    pygame = pytest.importorskip("pygame")
    np = pytest.importorskip("numpy")
    path = str(tmp_path / "a.wav")
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(44100)
        w.writeframes((np.sin(np.arange(44100 * 2) / 10) * 8000).astype("int16").tobytes())
    sound.Music.owner = None
    try:
        editor = sound.open_music(path, pygame).mixer.music
        watch = sound.open_music(path, pygame).mixer.music
        watch.set_volume(0.0)
        watch.play()
        watch.unload()
        editor.play(start=0.5)
        assert pygame.mixer.music.get_volume() == pytest.approx(1.0, abs=0.01)
        assert pygame.mixer.music.get_busy()
        editor.unload()
    finally:
        sound.Music.owner = None
        pygame.mixer.quit()
