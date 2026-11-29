"""compare.py: the generated-vs-validated metrics the accuracy tests rely on."""
import pytest

from ultrastar import compare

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


def shifted(text, beats=0, tones=0, gap=None):
    out = []
    for ln in text.splitlines():
        if ln[:1] in ":*F" and len(ln) > 2:
            k, b, l, p, t = ln.split(" ", 4)
            ln = f"{k} {int(b) + beats} {l} {int(p) + tones} {t}"
        elif gap is not None and ln.startswith("#GAP:"):
            ln = f"#GAP:{gap}"
        out.append(ln)
    return "\n".join(out) + "\n"


def test_words_join_syllables_and_split_at_line_breaks(tmp_path):
    notes, bpm, gap = compare.parse(chart(tmp_path, "g.txt", GOOD))
    assert (bpm, gap) == (300.0, 1.0)
    ws = compare.words(notes, bpm, gap)
    assert [w["txt"] for w in ws] == ["Today", "is", "the", "day", "yeah"]
    assert ws[0]["start"] == pytest.approx(1.0) and ws[0]["end"] == pytest.approx(1.4)
    assert ws[3]["p"] == [11, 13]                       # "~" holds the word on


def test_identical_charts_score_perfectly(tmp_path):
    g = chart(tmp_path, "g.txt", GOOD)
    m = compare.metrics(g, g)
    assert m["matched"] == m["good_words"] == 5 and m["word_recall"] == 100
    assert m["start_median"] == 0 and m["within_015"] == 100 and m["within_03"] == 100
    assert m["pitch_offset"] == 0 and m["pitch_exact"] == 100


def test_timing_and_octave_offsets_are_measured(tmp_path):
    g = chart(tmp_path, "g.txt", GOOD)
    x = chart(tmp_path, "x.txt", shifted(GOOD, beats=4, tones=-12))   # 0.2 s late
    m = compare.metrics(g, x)
    assert m["start_median"] == pytest.approx(0.2)
    assert m["within_015"] == 0 and m["within_03"] == 100
    assert m["pitch_offset"] == 12 and m["pitch_exact"] == 100        # octave removed


def test_gap_and_bpm_are_both_applied(tmp_path):
    g = chart(tmp_path, "g.txt", GOOD)
    # same times written with a different GAP: beats shifted to compensate
    x = chart(tmp_path, "x.txt", shifted(GOOD, beats=-20, gap=2000))
    assert compare.metrics(g, x)["start_median"] == pytest.approx(0.0)


def test_missing_and_extra_words(tmp_path):
    g = chart(tmp_path, "g.txt", GOOD)
    x = chart(tmp_path, "x.txt", GOOD.replace("  is", "  was").replace("F 32 2 0  yeah\n", ""))
    m = compare.metrics(g, x)
    assert m["matched"] == 3 and m["word_recall"] == pytest.approx(60)


def test_no_matching_words(tmp_path, capsys):
    g = chart(tmp_path, "g.txt", GOOD)
    x = chart(tmp_path, "x.txt", "#BPM:300\n#GAP:0\n: 0 4 1 zzz\nE\n")
    assert compare.metrics(g, x)["within_03"] is None
    compare.main(g, x)
    assert "no matching words" in capsys.readouterr().out


def test_main_report(tmp_path, capsys):
    g = chart(tmp_path, "g.txt", GOOD)
    compare.main(g, chart(tmp_path, "x.txt", shifted(GOOD, beats=4)))
    out = capsys.readouterr().out
    assert "matched words: 5 (good 5, generated 5)" in out
    assert "within 0.3s: 100%" in out and "worst timing offsets" in out


def test_comma_bpm_and_script_entry(tmp_path):
    import os
    import subprocess
    import sys
    g = chart(tmp_path, "g.txt", GOOD.replace("#BPM:300", "#BPM:300,0"))
    assert compare.parse(g)[1] == 300.0
    script = os.path.join(os.path.dirname(os.path.dirname(__file__)), "compare_ultrastar.py")
    r = subprocess.run([sys.executable, script, g, g], capture_output=True, text=True,
                       timeout=60)
    assert r.returncode == 0 and "matched words: 5" in r.stdout, r.stderr
