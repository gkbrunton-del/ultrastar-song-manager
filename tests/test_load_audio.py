"""Decoding a damaged mp3: libsndfile (mpg123) gives up at a run of zero bytes
("Illegal Audio-MPEG-Header 0x00000000 ... Giving up resync"); ffmpeg steps
over it, so the song can still be used."""
import shutil
import subprocess

import numpy as np
import pytest

pytest.importorskip("soundfile")
pytest.importorskip("librosa")
from ultrastar import audio  # noqa: E402

SR = 16000
FFMPEG = shutil.which("ffmpeg")


def make_mp3(path, seconds=20):
    subprocess.run([FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i",
                    f"sine=f=440:d={seconds}", "-ac", "2", "-ar", "44100",
                    "-b:a", "192k", str(path)], check=True)


def damage(path, at=7392, zeros=4096):
    raw = path.read_bytes()
    path.write_bytes(raw[:at] + b"\0" * zeros + raw[at:])


@pytest.mark.skipif(not FFMPEG, reason="needs ffmpeg")
def test_a_good_mp3_uses_the_normal_decoder(tmp_path):
    mp3 = tmp_path / "good.mp3"
    make_mp3(mp3)
    logs = []
    y, rescued = audio.load_audio(str(mp3), SR, logs.append, ffmpeg="no-such-ffmpeg")
    assert not rescued and not logs
    assert abs(len(y) / SR - 20) < 0.2


@pytest.mark.skipif(not FFMPEG, reason="needs ffmpeg")
def test_a_damaged_spot_is_decoded_by_ffmpeg(tmp_path):
    mp3 = tmp_path / "damaged.mp3"
    make_mp3(mp3)
    damage(mp3)
    logs = []
    y, rescued = audio.load_audio(str(mp3), SR, logs.append, ffmpeg=FFMPEG)
    assert rescued and len(y) / SR > 19
    assert np.abs(y).max() > 0.1
    assert any("ffmpeg decoded" in m for m in logs), logs
    wav = audio.clean_copy(str(mp3), str(tmp_path / "clean.wav"), ffmpeg=FFMPEG)
    import soundfile as sf
    assert wav and sf.info(wav).duration > 19


@pytest.mark.skipif(not FFMPEG, reason="needs ffmpeg")
def test_without_ffmpeg_a_damaged_mp3_comes_back_short(tmp_path, monkeypatch):
    # the pipeline's check_decode then stops the run and flags it for Repair
    mp3 = tmp_path / "damaged.mp3"
    make_mp3(mp3)
    damage(mp3)
    monkeypatch.setattr(audio, "_ffmpeg_load", lambda *a, **k: None)
    logs = []
    y, rescued = audio.load_audio(str(mp3), SR, logs.append)
    assert not rescued and len(y) / SR < 1
    assert any("ffmpeg isn't available" in m for m in logs)


def test_an_unreadable_file_gives_empty_audio(tmp_path, monkeypatch):
    bad = tmp_path / "x.mp3"
    bad.write_bytes(b"\0" * 5000)
    monkeypatch.setattr(audio, "_ffmpeg_load", lambda *a, **k: None)
    y, rescued = audio.load_audio(str(bad), SR, lambda m: None)
    assert len(y) == 0 and not rescued
