"""Learning from Chart Editor edits (learn.py)."""
import json
import os

from ultrastar import feedback, learn
from ultrastar.core import Note

HEAD = ["#TITLE:T", "#ARTIST:A", "#MP3:a.mp3", "#BPM:300", "#GAP:1000"]
WORDS = "one two three four five six seven eight nine ten eleven twelve".split()


def chart(lines, start_shift=0, pitch=0, golden_every=0):
    """12 lines of 3 notes (20 beats apart, line break between); shift the
    first note of every line by start_shift beats."""
    out = list(HEAD)
    for li in range(lines):
        b = li * 80
        if li:
            out.append(f"- {b - 4}")
        for k in range(3):
            kind = "*" if golden_every and k == 2 and li % golden_every == 0 else ":"
            beat = b + k * 20 + (start_shift if k == 0 else 0)
            out.append(f"{kind} {beat} 16 {5 + k + pitch} {WORDS[(li + k) % 12]}")
    return "\n".join(out + ["E"]) + "\n"


def make_song(root, name, auto, edited, learnable=True):
    d = root / name
    (d / ".autogen").mkdir(parents=True)
    p = d / f"{name}.txt"
    p.write_text(edited, encoding="utf-8")
    snap, meta = feedback.snapshot_paths(str(p))
    open(snap, "w", encoding="utf-8").write(auto)
    info = {"confidence": {"score": 70}} if learnable else {}
    json.dump({"info": info}, open(meta, "w", encoding="utf-8"))
    return str(p)


def test_lessons_measure_line_start_moves_shift_and_octave(tmp_path):
    p = make_song(tmp_path, "A - S1", chart(12), chart(12, start_shift=2, pitch=12))
    got = learn.lessons(feedback.snapshot_paths(p)[0], p)
    assert got["octave"] == 12 and got["matched"] == 36
    assert got["start_ms"].count(100) == 12            # 2 beats at 300 BPM = 100 ms
    assert all(x == 0 for x in got["end_ms"])


def test_record_keeps_lessons_per_song_and_says_what(tmp_path):
    p = make_song(tmp_path, "A - S1", chart(12), chart(12, start_shift=2))
    txt = learn.record(p)
    assert txt.startswith("learned from your edits: 12 line start/end move(s)")
    data = learn.load(str(tmp_path))
    assert set(data["songs"]) == {"A - S1"}


def test_old_generator_and_unknown_charts_are_not_learned_from(tmp_path):
    p = make_song(tmp_path, "A - S1", chart(12), chart(12, start_shift=2), learnable=False)
    assert learn.record(p) == ""
    assert learn.record(str(tmp_path / "nothing.txt")) == ""
    assert learn.load(str(tmp_path))["songs"] == {}


def test_adjustments_need_enough_songs_and_are_shrunk_and_capped(tmp_path):
    for i in range(2):
        learn.record(make_song(tmp_path, f"A - S{i}", chart(12), chart(12, start_shift=2)))
    assert learn.adjustments(str(tmp_path))["start_ms"] == 0          # 2 songs: not yet
    learn.record(make_song(tmp_path, "A - S2", chart(12), chart(12, start_shift=2)))
    adj = learn.adjustments(str(tmp_path))
    assert adj["songs"] == 3 and adj["end_ms"] == 0
    assert adj["start_ms"] == round(100 * 36 / (36 + learn.SHRINK)) or adj["start_ms"] == 0
    # 36 line starts < MIN_NOTES (40): no bias yet; a 4th song tips it over
    learn.record(make_song(tmp_path, "A - S3", chart(12), chart(12, start_shift=2)))
    adj = learn.adjustments(str(tmp_path))
    assert adj["start_ms"] == round(100 * 48 / (48 + learn.SHRINK))
    # a song's own lessons are left out of the library-wide numbers for it
    assert learn.adjustments(str(tmp_path), "A - S3")["songs"] == 3


def test_own_song_offset_octave_and_golden_scale(tmp_path):
    p = make_song(tmp_path, "A - S1", chart(12), chart(12, pitch=-12))
    learn.record(p)
    adj = learn.adjustments(str(tmp_path), "A - S1")
    assert adj["octave"] == -12 and adj["song_shift_ms"] == 0
    for i in range(3):
        learn.record(make_song(tmp_path, f"B - G{i}", chart(12, golden_every=4),
                               chart(12, golden_every=2)))
    assert learn.adjustments(str(tmp_path))["golden_scale"] == 2.0


def test_apply_moves_line_starts_and_ends_within_their_neighbours():
    notes = [Note(1.0, 1.5, 5, "a", 0), Note(1.6, 2.0, 5, "b", 0),
             Note(2.02, 2.5, 5, "c", 1), Note(2.6, 3.0, 5, "d", 1)]
    logs = []
    gf = learn.apply(notes, dict(start_ms=-50, end_ms=80, golden_scale=1.0, song_shift_ms=0,
                                 octave=0, songs=5), 0.07, logs.append)
    assert gf == 0.07
    assert abs(notes[0].t0 - 0.95) < 1e-9
    assert abs(notes[2].t0 - 2.0) < 1e-9            # not before the previous line's end
    assert abs(notes[1].t1 - 2.0) < 1e-9            # line end held only up to the next line
    assert abs(notes[3].t1 - 3.08) < 1e-9
    assert logs and logs[0].startswith("Learned from edits: line starts -50 ms")


def test_apply_song_shift_octave_and_golden():
    notes = [Note(1.0, 1.5, 5, "a", 0)]
    gf = learn.apply(notes, dict(start_ms=0, end_ms=0, golden_scale=3.0, song_shift_ms=-200,
                                 octave=12, songs=0), 0.07)
    assert abs(notes[0].t0 - 0.8) < 1e-9 and notes[0].pitch == 17
    assert gf == 0.15                               # capped


def test_learning_file_lives_in_the_library_cache(tmp_path):
    p = make_song(tmp_path, "A - S1", chart(12), chart(12, start_shift=2))
    learn.record(p)
    assert os.path.isfile(os.path.join(str(tmp_path), ".cache", "learned.json"))
    assert learn.library_root(p) == str(tmp_path)


def test_an_applied_correction_is_not_forgotten_on_the_next_run(tmp_path):
    # the generator already applied octave +12 and line starts +50 ms; the
    # person left that chart alone: the lessons still say +12 / +50
    p = make_song(tmp_path, "A - S1", chart(12), chart(12))
    meta_p = feedback.snapshot_paths(p)[1]
    json.dump({"info": {"confidence": {"score": 70},
                        "learned": {"octave": 12, "start_ms": 50, "golden_scale": 2.0}}},
              open(meta_p, "w", encoding="utf-8"))
    assert learn.record(p).startswith("learned from your edits: 0 line")
    got = learn.load(str(tmp_path))["songs"]["A - S1"]
    assert got["octave"] == 12 and set(got["start_ms"]) == {50}
    assert learn.adjustments(str(tmp_path), "A - S1")["octave"] == 12
