"""force_align.py: wav2vec2 forced alignment of line starts (no model
download: emissions are faked; skipped without torch/torchaudio)."""
import numpy as np
import pytest

from ultrastar import force_align as fa
from ultrastar.core import SR, Word

torch = pytest.importorskip("torch")
pytest.importorskip("torchaudio")


def test_tokens_keep_letters_and_apostrophes():
    L = fa.LABELS
    assert [L[i] for i in fa.tokens("Don't,")] == ["D", "O", "N", "'", "T"]
    assert fa.tokens("...") == []


def fake_emissions(plan, n_frames):
    """log-probs where frame ranges [(f0, f1, letter)] are that letter and
    every other frame is blank."""
    em = np.full((n_frames, len(fa.LABELS)), -20.0, dtype=np.float32)
    em[:, 0] = 0.0
    for f0, f1, ch in plan:
        em[f0:f1, 0] = -20.0
        em[f0:f1, fa.LABELS.index(ch)] = 0.0
    return torch.from_numpy(em)


def test_align_line_places_words_where_their_letters_are(monkeypatch):
    # "hi yo" in a 2 s window starting at 10 s: H I at frames 50-54, Y O at 80-84
    plan = [(50, 52, "H"), (52, 54, "I"), (70, 71, "|"), (80, 82, "Y"), (82, 84, "O")]
    monkeypatch.setattr(fa, "emissions", lambda m, d, a, s, e: (fake_emissions(plan, 100), s))
    got = fa.align_line(None, "cpu", None, ["hi", "yo"], 10.0, 12.0)
    (s1, e1, p1), (s2, e2, p2) = got
    assert abs(s1 - (10 + 50 * fa.FRAME_S)) < 0.03 and abs(e1 - (10 + 54 * fa.FRAME_S)) < 0.03
    assert abs(s2 - (10 + 80 * fa.FRAME_S)) < 0.03 and p1 > 0.9 and p2 > 0.9


def test_realign_moves_only_confident_late_line_starts(monkeypatch):
    monkeypatch.setattr(fa, "available", lambda lang="en": True)
    monkeypatch.setattr(fa, "load_model", lambda device=None: (None, "cpu"))
    answers = {"And": (3.0, 3.4, 0.9),      # 1 s later, confident: moved
               "Some": (5.1, 5.5, 0.9),     # only 0.1 s later: left alone
               "Low": (9.5, 9.9, 0.2),      # not confident: left alone
               "Up": (11.0, 11.4, 0.9)}     # earlier than Whisper: left alone

    def fake_line(model, device, audio, words, s, e):
        return [answers.get(words[0])] + [None] * (len(words) - 1)
    monkeypatch.setattr(fa, "align_line", fake_line)
    words = [Word("And", 2.0, 3.6, line=0), Word("then", 3.6, 4.0, line=0),
             Word("Some", 5.0, 5.5, line=1), Word("Low", 9.0, 9.9, line=2),
             Word("Up", 11.5, 12.0, line=3), Word("yeah", 12.5, 13, line=3.5, extra=True)]
    vocals = np.zeros(SR * 14, dtype=np.float32)
    assert fa.realign(words, vocals) == 1
    assert (words[0].start, words[0].end) == (3.0, 3.6)
    assert [w.start for w in words[2:]] == [5.0, 9.0, 11.5, 12.5]


def test_realign_does_nothing_for_other_languages_or_without_the_model(monkeypatch):
    words = [Word("Hola", 1.0, 2.0, line=0)]
    assert fa.realign(words, np.zeros(SR * 3), lang="es") == 0

    def boom(device=None):
        raise OSError("no model here")
    monkeypatch.setattr(fa, "load_model", boom)
    logs = []
    assert fa.realign(words, np.zeros(SR * 3), log=logs.append) == 0
    assert "skipped" in logs[0] and words[0].start == 1.0


def test_realign_keeps_word_order_when_the_start_jumps_past_the_next_word(monkeypatch):
    # Killing Me Softly: "I heard he sang" came out as "heard I he sang"
    monkeypatch.setattr(fa, "available", lambda lang="en": True)
    monkeypatch.setattr(fa, "load_model", lambda device=None: (None, "cpu"))
    monkeypatch.setattr(fa, "align_line", lambda m, d, a, words, s, e: [
        (59.4, 59.6, 0.9), (59.7, 60.0, 0.8), None, None])
    words = [Word("I", 58.5, 59.2, line=0), Word("heard", 59.2, 59.5, line=0),
             Word("he", 59.5, 59.7, line=0), Word("sang", 60.4, 61.0, line=0)]
    assert fa.realign(words, np.zeros(SR * 62, dtype=np.float32)) == 1
    assert [w.text for w in sorted(words, key=lambda w: w.start)] == ["I", "heard", "he", "sang"]
    assert [w.start for w in words] == [59.4, 59.7, pytest.approx(59.8), 60.4]
    assert all(a.end <= b.start for a, b in zip(words, words[1:]))


def test_align_line_without_audio_in_the_window_gives_none():
    # Killing Me Softly: a lyric line spread past the end of the track
    audio = np.zeros(SR * 2, dtype=np.float32)
    assert fa.align_line(None, "cpu", audio, ["with", "his", "song"], 2.5, 3.5) is None
    assert fa.align_line(None, "cpu", audio, ["with"], 1.9, 2.4) is None   # 0.1 s left


def test_realign_survives_a_line_the_model_cannot_take(monkeypatch):
    monkeypatch.setattr(fa, "available", lambda lang="en": True)
    monkeypatch.setattr(fa, "load_model", lambda device=None: (None, "cpu"))

    def bad(*a, **k):
        raise RuntimeError("Kernel size can't be greater than actual input size")
    monkeypatch.setattr(fa, "align_line", bad)
    words = [Word("Strumming", 1.0, 2.0, line=0)]
    assert fa.realign(words, np.zeros(SR * 3, dtype=np.float32)) == 0


def test_retime_guessed_moves_only_unheard_confident_words_in_order():
    ws = [Word("I", 10.0, 10.3, line=0), Word("think", 10.3, 10.6, line=0, guessed=True),
          Word("of", 10.6, 10.8, line=0, guessed=True), Word("you", 11.5, 12.5, line=0),
          Word("now", 12.6, 13.4, line=0, guessed=True)]
    got = [(9.0, 9.2, 0.9),             # heard by Whisper: never moved
           (10.9, 11.0, 0.9),           # unheard, confident, fits before "of"? no: past it
           (11.0, 11.1, 0.9),           # unheard, confident, fits before "you"
           (11.6, 12.0, 0.9),
           (12.9, 13.0, 0.3)]           # not confident
    assert fa.retime_guessed(ws, got) == 1
    assert ws[0].start == 10.0 and ws[1].start == 10.3 and ws[4].start == 12.6
    # "of" starts where the aligner heard it and keeps its old (longer) end,
    # cut at the next word
    assert ws[2].start == 11.0 and ws[2].end == 11.1


def test_realign_logs_the_unheard_words_it_timed(monkeypatch):
    monkeypatch.setattr(fa, "available", lambda lang="en": True)
    monkeypatch.setattr(fa, "load_model", lambda device=None: (None, "cpu"))
    monkeypatch.setattr(fa, "align_line", lambda m, d, a, words, s, e: [
        (2.0, 2.3, 0.9), (2.9, 3.2, 0.9)])
    words = [Word("Hold", 2.0, 2.4, line=0), Word("on", 2.4, 2.8, line=0, guessed=True)]
    logs = []
    fa.realign(words, np.zeros(SR * 5, dtype=np.float32), log=logs.append)
    assert words[1].start == 2.9 and "1 words Whisper didn't hear" in logs[0]
