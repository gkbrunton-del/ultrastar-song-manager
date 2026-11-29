"""Wordless singing ("nah nah nah") missing from online lyrics gets filled."""
import numpy as np

from ultrastar.core import HOP_S, Word
from ultrastar.fill import filler_words, find_wordless_singing


def frames(sec):
    return int(sec / HOP_S)


def song(n_sec=40.0):
    n = frames(n_sec)
    voiced = np.zeros(n, bool)
    act = np.zeros(n, bool)
    midi = np.full(n, np.nan)
    return voiced, act, midi


def sing(voiced, act, midi, a, b, pitch=60.0, note=0.4, rest=0.2):
    t = a
    while t + note <= b:
        s, e = frames(t), frames(t + note)
        voiced[s:e] = act[s:e] = True
        midi[s:e] = pitch
        t += note + rest


def test_fills_wordless_passage_only():
    voiced, act, midi = song()
    sing(voiced, act, midi, 2.0, 10.0)          # real words
    sing(voiced, act, midi, 20.0, 26.0)         # nah nah nah
    sing(voiced, act, midi, 32.0, 34.0)         # last lyric line
    words = [Word("w%d" % i, 2.0 + i * 0.5, 2.4 + i * 0.5, line=0) for i in range(16)]
    words += [Word("end", 32.0, 34.0, line=1)]
    regions = find_wordless_singing(words, voiced, act, midi)
    assert len(regions) == 1
    s, e = regions[0]
    assert 19.5 <= s <= 20.5 and 25.0 <= e <= 26.5
    fill = filler_words(regions, voiced, act, "nah")
    assert 8 <= len(fill) <= 14
    assert fill[0].text == "Nah" and all(w.text == "nah" for w in fill[1:])
    assert all(w.extra for w in fill)
    assert all(20.0 - 0.1 <= w.start < w.end <= 26.1 for w in fill)


def test_no_fill_without_isolated_vocals():
    voiced, act, midi = song()
    sing(voiced, act, midi, 20.0, 26.0)
    assert find_wordless_singing([], voiced, None, midi) == []


def test_short_or_out_of_range_sound_is_not_filled():
    voiced, act, midi = song()
    sing(voiced, act, midi, 2.0, 10.0, pitch=60)
    sing(voiced, act, midi, 20.0, 21.2, pitch=60)    # too short
    sing(voiced, act, midi, 30.0, 36.0, pitch=84)    # two octaves up: instrument
    words = [Word("w%d" % i, 2.0 + i * 0.5, 2.4 + i * 0.5, line=0) for i in range(16)]
    assert find_wordless_singing(words, voiced, act, midi) == []


def test_heard_vocable_beats_default():
    from ultrastar.fill import heard_vocable
    asr = [Word("Ooooh,", 20.5, 21.0), Word("ooh", 21.5, 22.0), Word("la", 22.5, 23.0),
           Word("love", 5.0, 5.5)]
    assert heard_vocable((20.0, 26.0), asr, "nah") == "ooh"
    assert heard_vocable((30.0, 36.0), asr, "nah") == "nah"     # nothing heard there
    assert heard_vocable((4.0, 6.0), asr, "nah") == "nah"       # real words don't count


def test_filler_words_per_region_text():
    voiced, act, midi = song()
    sing(voiced, act, midi, 20.0, 22.0)
    sing(voiced, act, midi, 30.0, 32.0)
    fill = filler_words([(20.0, 22.0), (30.0, 32.0)], voiced, act, "nah",
                        texts=["ooh", "la"])
    assert {w.text.lower() for w in fill if w.start < 25} == {"ooh"}
    assert {w.text.lower() for w in fill if w.start > 25} == {"la"}


def test_no_fill_after_the_last_lyric():
    voiced, act, midi = song()
    sing(voiced, act, midi, 2.0, 10.0)
    sing(voiced, act, midi, 20.0, 26.0)         # outro: after the lyrics end
    words = [Word("w%d" % i, 2.0 + i * 0.5, 2.4 + i * 0.5, line=0) for i in range(16)]
    assert find_wordless_singing(words, voiced, act, midi) == []


def test_held_nahs_split_at_level_dips():
    voiced, act, midi = song()
    a, b = frames(20.0), frames(26.0)
    voiced[a:b] = act[a:b] = True               # one unbroken 6 s "naaah-naaah-naaah"
    rms = np.full(len(voiced), 0.001)
    rms[a:b] = 0.3
    for t in (22.0, 24.0):                      # the singer re-attacks: level dips
        rms[frames(t) - 5:frames(t) + 5] = 0.05
    fill = filler_words([(20.0, 26.0)], voiced, act, "nah", rms=rms)
    assert len(fill) == 3
    assert abs(fill[1].start - 22.0) < 0.1 and abs(fill[2].start - 24.0) < 0.1
