"""Handoff section 8, items 4-6: quantize/write round trip, build_notes, key."""
import numpy as np
import pytest

from ultrastar import compare as cmp
from ultrastar import chart as ch, core, notes as nt, pitch
from ultrastar.core import HOP_S, Note, Options, Word


# ---------------------------------------------------------- 4. round trip ---
def test_quantize_write_round_trip(tmp_path):
    rng = np.random.default_rng(1)
    t, notes = 3.21, []
    for i in range(40):
        d = rng.uniform(0.15, 0.8)
        notes.append(Note(t, t + d, int(rng.integers(5, 20)), f" w{i}", i // 6))
        t += d + rng.uniform(0.0, 0.4)
    bpm, gap_s = 287.5, notes[0].t0
    nt.quantize(notes, gap_s, bpm)
    path = tmp_path / "song.txt"
    ch.write_txt(str(path), Options(mp3="x.mp3", title="T", artist="A"), notes, bpm,
                 int(round(gap_s * 1000)), "A - T.mp3", {"language": "English"})
    text = path.read_text(encoding="utf-8")
    assert text.rstrip().splitlines()[-1] == "E"
    parsed, pb, pg = cmp.parse(str(path))
    assert pb == pytest.approx(bpm) and len(parsed) == len(notes)
    beat = 15.0 / bpm                                     # never 60 / BPM
    for (_, b, _, p, _), n in zip(parsed, notes):
        assert abs(pg + b * beat - n.t0) <= 2.5 * beat
        assert p == n.pitch
    assert sum(1 for ln in text.splitlines() if ln.startswith("- ")) == 6


# ---------------------------------------------------------- 5. build_notes ---
def track(dur, segs):
    """Synthetic pitch track: segs = [(start, end, fn(t) -> midi)]."""
    times = np.arange(0, dur, HOP_S)
    midi = np.full(len(times), np.nan)
    voiced = np.zeros(len(times), dtype=bool)
    for s, e, fn in segs:
        m = (times >= s) & (times < e)
        midi[m] = fn(times[m])
        voiced[m] = True
    return times, midi, voiced


def test_vibrato_stays_one_note():
    times, midi, voiced = track(4, [(1.0, 2.5, lambda t: 64 + 0.6 * np.sin(2 * np.pi * 5.5 * t))])
    notes = nt.build_notes([Word("hold", 1.0, 2.5, line=0)], times, midi, voiced, "en", 0)
    assert len(notes) == 1 and notes[0].pitch == 16


def test_real_step_becomes_melisma():
    times, midi, voiced = track(5, [(1.0, 1.75, lambda t: 64 + 0 * t),
                                    (1.75, 2.5, lambda t: 67 + 0 * t)])
    notes = nt.build_notes([Word("step", 1.0, 2.5, line=0)], times, midi, voiced, "en", 0)
    assert [n.text for n in notes] == ["step", "~"]
    assert [n.pitch for n in notes] == [16, 19]


def test_isolated_octave_glitch_is_folded():
    segs, words = [], []
    for i in range(9):
        s = 1.0 + i * 0.5
        p = 76 if i == 4 else 64
        segs.append((s, s + 0.3, lambda t, p=p: p + 0 * t))
        words.append(Word(f"la{i}", s, s + 0.3, line=0))
    times, midi, voiced = track(7, segs)
    notes = nt.build_notes(words, times, midi, voiced, "en", 0)
    assert [n.pitch for n in notes] == [16] * 9
    assert notes[4].pf == pytest.approx(16.0)             # un-rounded pitch folded too


def test_midi_64_is_tone_16():
    times, midi, voiced = track(2, [(0.5, 0.9, lambda t: 64 + 0 * t)])
    notes = nt.build_notes([Word("la", 0.5, 0.9, line=0)], times, midi, voiced, "en", 0)
    assert notes[0].pitch == 16
    assert core.PITCH_BASE == 48 and core.BEAT_NUM == 15.0


# ------------------------------------------------------------- 6. key ---
A_MAJOR = [69, 71, 73, 74, 76, 78, 80, 81]   # A B C# D E F# G# A


def frames(pitches, per=60):
    midi = np.repeat(np.array(pitches, dtype=float), per)
    return midi, np.ones(len(midi), dtype=bool)


def test_estimate_key_finds_a_major():
    midi, voiced = frames(A_MAJOR * 2)
    tonic, f1, f2 = pitch.estimate_key(midi, voiced)
    assert tonic == 9 and f1 == pytest.approx(1.0) and f1 - f2 >= 0.02


def test_estimate_key_respects_activity_and_needs_enough_singing():
    midi, voiced = frames(A_MAJOR * 2)
    act = np.zeros(len(midi), dtype=bool)
    assert pitch.estimate_key(midi, voiced, act) is None      # nobody singing
    assert pitch.estimate_key(*frames([69], per=100)) is None  # < 300 frames


def test_estimate_key_unclear_for_chromatic_singing():
    tonic, f1, f2 = pitch.estimate_key(*frames(list(range(60, 72)) * 3))
    assert f1 < 0.85                                       # generate() won't snap


def note(midi, pf=None, dur=0.3):
    return Note(0.0, dur, midi - 48, "la", 0, pf=(pf if pf is not None else midi) - 48)


def test_snap_moves_short_chromatic_note_toward_raw_pitch():
    a, b = note(72, pf=72.3), note(72, pf=71.6)   # C natural, not in A major
    assert pitch.snap_to_key([a, b], 9) == 2
    assert a.pitch == 73 - 48                     # -> C#, nearer 72.3
    assert b.pitch == 71 - 48                     # -> B,  nearer 71.6


def test_snap_keeps_long_steady_chromatic_and_in_scale_notes():
    long_c = note(72, pf=72.05, dur=0.9)
    in_scale = [note(m) for m in A_MAJOR]
    assert pitch.snap_to_key([long_c] + in_scale, 9) == 0
    assert long_c.pitch == 72 - 48
    assert [n.pitch for n in in_scale] == [m - 48 for m in A_MAJOR]


# ---------------------------------- line-first words that come in too early ---
def _track(n_sec, segs):
    """times, midi, voiced with `segs` = [(start, end, pitch)] voiced."""
    import numpy as np
    from ultrastar.core import HOP_S
    times = np.arange(int(n_sec / HOP_S)) * HOP_S
    midi = np.full(len(times), np.nan)
    voiced = np.zeros(len(times), bool)
    for a, b, p in segs:
        m = (times >= a) & (times < b)
        midi[m], voiced[m] = p, True
    return times, midi, voiced


def test_line_start_moves_to_pitch_change():
    # held "high" at 52 runs on (reverb) into where Whisper put "Some";
    # "Some" really starts at 3.2 s on 59
    times, midi, voiced = _track(6, [(0.5, 3.2, 52), (3.2, 4.0, 59)])
    p = Word("high", 0.5, 2.5, line=0)
    w = Word("Some", 2.5, 4.0, line=1)
    assert nt.refine_line_onsets([p, w], times, midi, voiced) == 1
    assert abs(w.start - 3.2) < 0.03


def test_line_start_moves_to_breath_when_same_pitch():
    times, midi, voiced = _track(6, [(0.5, 2.0, 60), (2.6, 4.0, 60)])
    p = Word("why", 0.5, 1.9, line=0)
    w = Word("Why", 1.9, 4.0, line=1)
    nt.refine_line_onsets([p, w], times, midi, voiced)
    assert abs(w.start - 2.6) < 0.03


def test_words_inside_a_line_are_left_alone():
    times, midi, voiced = _track(6, [(0.5, 3.2, 52), (3.2, 4.0, 59)])
    p = Word("high", 0.5, 2.5, line=0)
    w = Word("some", 2.5, 4.0, line=0)
    assert nt.refine_line_onsets([p, w], times, midi, voiced) == 0
    assert w.start == 2.5


def test_held_last_word_of_line_is_extended_to_the_breath():
    times, midi, voiced = _track(6, [(0.5, 2.6, 59), (3.5, 4.5, 57)])
    p = Word("slide", 0.5, 1.6, line=0)       # Whisper cut the hold short
    w = Word("In", 3.5, 4.5, line=1)
    nt.refine_line_onsets([p, w], times, midi, voiced)
    assert abs(p.end - 2.6) < 0.03 and w.start == 3.5


def test_hold_extension_stops_at_reverb_and_pitch_jumps():
    import numpy as np
    # sung hold to 2.0 s, then quiet reverb at the same pitch to 4.0 s
    times, midi, voiced = _track(8, [(0.5, 4.0, 52), (6.0, 7.0, 59)])
    rms = np.where(times < 2.0, 0.3, 0.01)
    p = Word("sky", 0.5, 1.0, line=0)
    w = Word("Wake", 6.0, 7.0, line=1)
    nt.refine_line_onsets([p, w], times, midi, voiced, rms=rms)
    assert abs(p.end - 2.0) < 0.05
    # a different voice (an octave up) straight after the hold: not extended into
    times, midi, voiced = _track(8, [(0.5, 2.0, 52), (2.0, 3.0, 64), (6.0, 7.0, 59)])
    p = Word("high", 0.5, 2.0, line=0)
    nt.refine_line_onsets([p, Word("Some", 6.0, 7.0, line=1)], times, midi, voiced)
    assert p.end == 2.0


def test_line_start_after_a_gap_skips_the_previous_notes_echo():
    # 1:38 "Wake": a 0.5 s gap after "sky", then its echo (same pitch) where
    # Whisper put "Wake"; the real "Wake" starts at 4.0 on a new pitch
    times, midi, voiced = _track(8, [(0.5, 2.0, 52), (3.0, 4.0, 52), (4.0, 5.0, 54)])
    p = Word("sky", 0.5, 2.5, line=0)
    w = Word("Wake", 3.0, 5.0, line=1)
    nt.refine_line_onsets([p, w], times, midi, voiced)
    assert abs(w.start - 4.0) < 0.03


def test_track_pitch_pieces_match_and_skip_silence():
    import numpy as np
    from ultrastar.core import SR
    t = np.arange(int(SR * 70)) / SR
    y = np.where((t > 5) & (t < 65), 0.3 * np.sin(2 * np.pi * 220 * t), 0.0)  # A3
    times, midi, voiced = pitch.track_pitch(y.astype(np.float32), lambda m: None,
                                            workers=1, chunk_s=20.0)
    on = (times > 6) & (times < 64)
    assert voiced[on].mean() > 0.95
    assert np.nanmedian(midi[on & voiced]) == pytest.approx(57, abs=0.2)
    assert not voiced[times < 4].any() and not voiced[times > 66].any()


def test_line_start_found_up_to_two_seconds_into_the_word():
    # the held note runs on 1.8 s into Whisper's "And" (hand edits of
    # Wonderwall/Go West moved such starts by 1-1.4 s); the new pitch is found
    times, midi, voiced = _track(8, [(0.5, 3.8, 52), (3.8, 5.0, 59)])
    p = Word("me", 0.5, 2.0, line=0)
    w = Word("And", 2.0, 5.0, line=1)
    assert nt.refine_line_onsets([p, w], times, midi, voiced) == 1
    assert abs(w.start - 3.8) < 0.03


def test_short_step_splits_with_new_settings_only():
    # a 0.4 s syllable that steps up a third half way: hand charts split it
    times, midi, voiced = track(3, [(1.0, 1.2, lambda t: 64 + 0 * t),
                                    (1.2, 1.4, lambda t: 67 + 0 * t)])
    w = [Word("la", 1.0, 1.4, line=0)]
    notes = nt.build_notes(w, times, midi, voiced, "en", 0)
    assert [(n.text, n.pitch) for n in notes] == [("la", 16), ("~", 19)]
    old = nt.build_notes(w, times, midi, voiced, "en", 0, melisma=nt.MELISMA_OLD)
    assert len(old) == 1


def test_shape_timing_no_longer_holds_line_ends_by_default():
    # the fixed 0.3 s hold made line-final notes run a median 0.25 s past
    # hand charts (Easy Lover); a line end now stops where it was heard
    a = Note(1.0, 1.5, 16, "one", 0)
    b = Note(2.6, 3.0, 16, "two", 1)
    nt.shape_timing([a, b], lead=0, tail=0)
    assert a.t1 == pytest.approx(1.5) and b.t1 == pytest.approx(3.0)


def test_shape_timing_leads_starts_and_holds_line_ends():
    a = Note(1.0, 1.5, 16, "one", 0)
    b = Note(1.5, 2.0, 16, " two", 0)       # last of line 0
    c = Note(2.6, 3.0, 16, "three", 1)      # last note of the song
    nt.shape_timing([a, b, c], hold=0.3, lead=0.05, tail=0)
    assert a.t0 == pytest.approx(0.95) and b.t0 == pytest.approx(1.45)
    assert a.t1 == pytest.approx(1.45)       # trimmed to make room for b
    # b held 0.3 s but stops 0.15 s before line 1 starts (2.6, before its lead)
    assert b.t1 == pytest.approx(2.3)
    assert c.t0 == pytest.approx(2.55) and c.t1 == pytest.approx(3.3)


def test_shape_timing_never_shortens_a_line_end():
    a = Note(1.0, 2.0, 16, "one", 0)
    b = Note(2.05, 2.5, 16, "two", 1)        # next line starts right away
    nt.shape_timing([a, b], lead=0.05, tail=0)
    assert a.t1 == pytest.approx(2.0)


def test_shape_timing_tail_rings_into_the_gap_but_not_into_the_next_line():
    a = Note(1.0, 1.3, 16, "one", 0)
    b = Note(1.6, 2.0, 16, " two", 0)      # line end
    c = Note(2.5, 3.0, 16, "three", 1)
    nt.shape_timing([a, b, c], hold=0, lead=0, tail=0.1)
    assert a.t1 == pytest.approx(1.4)       # 0.1 s into the 0.3 s gap
    assert b.t1 == pytest.approx(2.1)       # next line starts 0.5 s later
    assert c.t1 == pytest.approx(3.1)
    d = Note(1.0, 1.55, 16, "x", 0)
    e = Note(1.6, 2.0, 16, "y", 1)
    nt.shape_timing([d, e], hold=0, lead=0, tail=0.1)
    assert d.t1 == pytest.approx(1.55)      # keeps 0.15 s before the next line


def test_remeasure_pitch_uses_the_notes_final_span_and_keeps_its_octave():
    times, midi, voiced = track(3, [(1.0, 1.5, lambda t: 64 + 0 * t),
                                    (1.5, 2.0, lambda t: 66 + 0 * t)])
    n = Note(1.5, 2.0, 28, "la", 0)         # an octave up, stale pitch
    nt.remeasure_pitch([n], times, midi, voiced)
    assert n.pitch == 30                     # 66 - 48 = 18, kept an octave up
    m = Note(2.5, 2.6, 7, "x", 0)            # nothing sung: unchanged
    nt.remeasure_pitch([m], times, midi, voiced)
    assert m.pitch == 7


def test_hand_over_tails_gives_a_short_last_step_to_the_next_syllable():
    """Sunshine on Leith: 'bro' 2, '~' 5 (0.2 s), 'ken' 5 -> the blip is 'ken'
    starting early.  A long step, another pitch or a line break stays."""
    from ultrastar.core import Note
    from ultrastar.notes import hand_over_tails
    ns = [Note(12.0, 12.3, 2, " bro", 0), Note(12.3, 12.5, 5, "~", 0),
          Note(12.5, 13.7, 5, "ken", 0),
          Note(14.3, 14.6, 2, "My", 1), Note(14.6, 15.2, 5, "~", 1),     # too long
          Note(15.2, 16.0, 5, " heart", 1), Note(16.0, 16.2, 7, "~", 1),  # other pitch
          Note(16.2, 16.6, 9, " was", 1), Note(16.6, 16.8, 4, "~", 1),
          Note(17.0, 17.5, 4, "Next", 2)]                                # next line
    assert hand_over_tails(ns, 0.25) == 1
    assert [(n.text, n.t0, n.pitch) for n in ns][:2] == [(" bro", 12.0, 2), ("ken", 12.3, 5)]
    assert [n.text for n in ns[2:]] == ["My", "~", " heart", "~", " was", "~", "Next"]


def test_hand_over_tails_leaves_a_tail_before_the_next_word():
    """Across words the next word would start earlier than hand charts have it."""
    from ultrastar.core import Note
    from ultrastar.notes import hand_over_tails
    ns = [Note(11.5, 11.6, 5, " was", 0), Note(11.6, 11.8, 2, "~", 0),
          Note(11.8, 12.3, 2, " bro", 0)]
    assert hand_over_tails(ns, 0.25) == 0 and len(ns) == 3


def test_merge_held_steps_splits_only_big_and_long_enough_steps():
    """Default: a ~ only for a move of more than 2 semitones lasting 0.15 s+."""
    from ultrastar.core import Note
    ns = [Note(46.0, 46.3, 9, " chance", 0), Note(46.3, 46.7, 11, "~", 0),   # 2 st: joined
          Note(46.7, 47.0, 14, "~", 0),                                       # 5 st: kept
          Note(47.0, 47.1, 7, "~", 0),                                        # 0.1 s: joined
          Note(47.2, 47.5, 11, "Next", 1),
          Note(47.5, 47.9, 11, "~", 1, adlib=True)]           # ad-lib vs sung: kept
    assert nt.merge_held_steps(ns) == 2
    assert [(n.text, n.t0, n.t1, n.pitch) for n in ns[:2]] == [(" chance", 46.0, 46.7, 11),
                                                               ("~", 46.7, 47.1, 14)]
    assert len(ns) == 4


def test_merge_held_steps_settings_and_longer_part_keeps_its_pitch():
    from ultrastar.core import Note

    def song():
        return [Note(1.0, 1.1, 5, "was", 0), Note(1.1, 1.5, 9, "~", 0),     # 4 st
                Note(1.5, 1.6, 7, "~", 0)]                                  # 2 st, 0.1 s
    ns = song()
    assert nt.merge_held_steps(ns, tol=0, min_step=0) == 0 and len(ns) == 3   # all kept
    ns = song()
    assert nt.merge_held_steps(ns, tol=4, min_step=0) == 2
    assert [(n.text, n.t1, n.pitch) for n in ns] == [("was", 1.6, 9)]          # longer part's pitch


def test_syllabify_splits_words_pyphen_leaves_whole_by_vowel_groups():
    pytest.importorskip("pyphen")
    assert nt.syllabify("lasagna", "en") == ["la", "sag", "na"]
    assert nt.syllabify("very", "en") == ["ve", "ry"]
    assert nt.syllabify("city,", "en") == ["ci", "ty,"]
    assert nt.syllabify("(body)", "en") == ["(bo", "dy)"]
    assert len(nt.syllabify("lasagne", "en")) >= 2


def test_vowel_group_split_keeps_one_syllable_words_whole():
    for w in ["fire", "queen", "cream", "eyes", "they", "you're", "loved", "lives",
              "smile", "tongue", "there's", "my", "time's", "strength"]:
        assert nt.split_vowel_groups(w) == [w], w
    assert nt.split_vowel_groups("able") == ["a", "ble"]
    assert nt.split_vowel_groups("body's") == ["bo", "dy's"]
    assert nt.split_vowel_groups("lasagne") == ["la", "sagne"]


def test_syllabify_leaves_pyphen_splits_and_other_languages_alone():
    pyphen = pytest.importorskip("pyphen")
    d = pyphen.Pyphen(lang="en_US")
    for w in ["strawberries", "every", "really", "wanted"]:
        assert nt.syllabify(w, "en") == d.inserted(w).split("-"), w
    # an unknown language uses the en_US dictionary but not the English rules
    assert nt.syllabify("lasagna", "xx") == ["lasagna"]


def test_unheard_line_start_moves_past_the_rest_into_its_own_line():
    # Valerie: "busy?" held to 148.3, rest, "'Cause since" sung from 151.3;
    # Whisper missed "'Cause", so it was put at 148.06, inside the held note
    c = lambda t: 0 * t + 60  # noqa: E731
    times, midi, voiced = track(154, [(147.2, 148.3, c), (151.3, 152.4, c)])
    w = [Word("busy?", 147.2, 148.06, line=0), Word("'Cause", 148.06, 148.31, line=1, guessed=True),
         Word("since", 151.5, 151.74, line=1)]
    assert nt.move_unheard_line_starts(w, times, voiced) == 1
    assert w[1].start == pytest.approx(151.3, abs=0.02) and w[1].end <= 151.5
    assert w[0].start == 147.2 and w[2].start == 151.5


def test_unheard_line_start_left_alone_when_heard_mid_line_or_far():
    c = lambda t: 0 * t + 60  # noqa: E731
    times, midi, voiced = track(30, [(1.0, 2.0, c), (3.0, 4.0, c), (9.0, 10.0, c)])
    heard = [Word("And", 2.0, 2.2, line=0), Word("so", 3.2, 3.5, line=0)]
    mid = [Word("And", 2.0, 2.2, line=0), Word("so", 2.2, 2.5, line=0, guessed=True),
           Word("on", 3.2, 3.5, line=0)]
    far = [Word("And", 2.0, 2.2, line=0, guessed=True), Word("so", 9.2, 9.5, line=0)]
    for ws in (heard, mid, far):
        before = [w.start for w in ws]
        assert nt.move_unheard_line_starts(ws, times, voiced) == 0
        assert [w.start for w in ws] == before
