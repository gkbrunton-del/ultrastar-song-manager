"""score.py: curated-vs-generated metrics used by batch_evaluate.py."""
import pytest

from ultrastar import score

GOOD = """#TITLE:T
#ARTIST:A
#BPM:300
#GAP:1000
: 0 4 12 To
: 4 4 10 day
: 10 2 9  is
* 14 4 11  the
- 20
: 22 4 11 day
: 26 4 13 ~
F 32 2 0  yeah
E
"""


def chart(tmp_path, name, text):
    p = tmp_path / name
    p.write_text(text, encoding="utf-8")
    return str(p)


def shifted(text, beats=0, tones=0):
    out = []
    for ln in text.splitlines():
        if ln[:1] in ":*F" and len(ln) > 2:
            k, b, l, p, t = ln.split(" ", 4)
            ln = f"{k} {int(b) + beats} {l} {int(p) + tones} {t}"
        out.append(ln)
    return "\n".join(out) + "\n"


def test_parse_and_words(tmp_path):
    c = score.parse(chart(tmp_path, "g.txt", GOOD))
    assert not c["duet"] and not c["relative"] and c["header"]["BPM"] == "300"
    ws = score.words(c["notes"])
    assert [w["txt"] for w in ws] == ["Today", "is", "the", "day", "yeah"]
    assert ws[0]["start"] == pytest.approx(1.0) and ws[3]["pitches"] == [11, 13]
    assert score.lyric_lines(c["notes"]) == ["Today is the", "day yeah"]


def test_identical_charts_score_perfectly(tmp_path):
    c = score.parse(chart(tmp_path, "g.txt", GOOD))
    m = score.compare(c, c)
    assert m["words_found"] == 100 and m["start_within_03"] == 100
    assert m["start_median_s"] == 0 and m["coverage"] == 100 and m["precision"] == 100
    assert m["pitch_exact"] == 100 and m["agreement"] == 100


def test_octave_ignored_and_timing_offset_measured(tmp_path):
    g = score.parse(chart(tmp_path, "g.txt", GOOD))
    late = score.parse(chart(tmp_path, "x.txt", shifted(GOOD, beats=4)))    # 0.2 s late
    m = score.compare(g, late)
    assert m["start_median_s"] == pytest.approx(0.2)
    assert m["start_within_015"] == 0 and m["start_within_03"] == 100
    low = score.parse(chart(tmp_path, "y.txt", shifted(GOOD, tones=-12)))   # an octave down
    m = score.compare(g, low)
    assert m["pitch_exact"] == 100 and m["pitch_offset_median"] == 0
    up2 = score.parse(chart(tmp_path, "z.txt", shifted(GOOD, tones=2)))
    m = score.compare(g, up2)
    assert m["pitch_exact"] == 0 and m["pitch_within1"] == 0 and m["pitch_within2"] == 100


def _w(txt, t):
    return dict(txt=txt, start=t)


def test_match_words_pairs_the_nearby_repeat_of_a_chorus():
    # the curated chart sings the chorus once at 60 s; the generated chart has it
    # at 10 s (a repeat the curated chart left out) and at 60.1 s.  difflib's
    # longest-block matching took the first, a 50 s "timing error".
    chorus = ["fools", "gold", "standing", "alone"]
    ref = [_w("intro", 0)] + [_w(c, 60 + i) for i, c in enumerate(chorus)]
    gen = ([_w("intro", 0)] + [_w(c, 10 + i) for i, c in enumerate(chorus)]
           + [_w(c, 60.1 + i) for i, c in enumerate(chorus)])
    pairs = score.match_words(ref, gen)
    assert len(pairs) == 5
    assert [round(g["start"] - r["start"], 2) for r, g in pairs] == [0, .1, .1, .1, .1]


def test_match_words_keeps_more_pairs_over_closer_ones():
    ref = [_w("a", 0), _w("b", 1)]
    gen = [_w("a", 30), _w("b", 31)]                    # far off, but still the same words
    assert len(score.match_words(ref, gen)) == 2
    assert score.match_words([], gen) == [] and score.match_words(ref, []) == []


def test_worst_words(tmp_path):
    g = score.parse(chart(tmp_path, "g.txt", GOOD))
    late = GOOD.replace(": 22 4 11 day", ": 42 4 11 day").replace(": 26 4 13 ~", ": 46 4 13 ~")
    x = score.parse(chart(tmp_path, "x.txt", late))
    t, d, w = score.worst_words(g, x, 1)[0]
    assert w == "day" and d == pytest.approx(1.0)


def test_read_text_falls_back_to_cp1252(tmp_path):
    p = tmp_path / "c.txt"
    p.write_bytes(GOOD.replace("yeah", "caf\xe9").encode("cp1252"))
    assert score.words(score.parse(str(p))["notes"])[-1]["txt"] == "caf\xe9"
