"""videosync: the #VIDEOGAP that lines a replacement video's sound up with the
song's music (synthetic sound, no network)."""
import numpy as np
import pytest

from ultrastar import videosync as vs

sf = pytest.importorskip("soundfile")
pytest.importorskip("librosa")


def music(seconds=60, seed=1):
    """Clicks and short tones at irregular times, like note onsets."""
    rng = np.random.default_rng(seed)
    y = np.zeros(int(seconds * vs.SR), np.float32)
    t = 0.3
    while t < seconds - 1:
        i = int(t * vs.SR)
        n = int(0.12 * vs.SR)
        y[i:i + n] += (np.sin(2 * np.pi * rng.uniform(200, 900) * np.arange(n) / vs.SR)
                       * np.exp(-np.arange(n) / 400)).astype(np.float32)
        t += rng.uniform(0.15, 0.9)
    return y


@pytest.mark.parametrize("shift", [3.37, -2.5, 0.0])
def test_offset_of_a_shifted_copy(tmp_path, shift):
    y = music()
    z = (np.concatenate([np.zeros(int(shift * vs.SR), np.float32), y]) if shift >= 0
         else y[int(-shift * vs.SR):])
    z = 0.6 * z + 0.01 * np.random.default_rng(2).standard_normal(len(z)).astype(np.float32)
    sf.write(tmp_path / "song.wav", y, vs.SR)
    sf.write(tmp_path / "video.wav", z, vs.SR)
    gap, sure = vs.video_offset(str(tmp_path / "song.wav"), str(tmp_path / "video.wav"))
    assert gap == pytest.approx(shift, abs=0.02) and sure > 0.6


def test_unrelated_sound_gives_no_gap(tmp_path):
    sf.write(tmp_path / "song.wav", music(seed=1), vs.SR)
    sf.write(tmp_path / "other.wav", music(seed=7), vs.SR)
    gap, sure = vs.video_offset(str(tmp_path / "song.wav"), str(tmp_path / "other.wav"))
    assert gap == 0.0 and sure < vs.MIN_SURE


def test_lag_sign():
    a = np.zeros(400)
    a[[50, 120, 300]] = 1
    b = np.roll(a, 30)                                  # b[n + 30] = a[n]
    assert vs.best_lag(a, b, 100)[0] == 30
