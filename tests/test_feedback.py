"""feedback.py: auto-chart snapshots, note-by-note diff of manual edits,
library scan and the accuracy report."""
import json
import os
import sys

import pytest

from ultrastar import cli, core, feedback, pipeline

HEAD = "#TITLE:T\n#ARTIST:A\n#MP3:A - T.mp3\n#BPM:300\n#GAP:{gap}\n"


def chart(path, body, gap=1000):
    path.write_text(HEAD.format(gap=gap) + body.strip() + "\nE\n", encoding="utf-8")
    return str(path)


AUTO = """
: 0 4 10 Hel
: 4 4 10 lo
: 8 4 12  world
- 14
: 16 4 10 How
: 20 8 10  are
: 28 4 10  you
: 32 4 10  now
- 40
: 44 8 5 Good
: 52 4 5  bye
"""


def test_snapshot_and_archive(tmp_path):
    d = tmp_path / "A - T"
    d.mkdir()
    c = chart(d / "A - T.txt", AUTO)
    snap = feedback.save_snapshot(c, core.Options(mp3="x.mp3"), {"bpm": 300}, log=lambda m: None)
    assert snap.endswith(os.path.join(".autogen", "A - T.txt.autogen"))   # not .txt: UltraStar
    meta = json.load(open(feedback.snapshot_paths(c)[1], encoding="utf-8"))
    assert meta["sha256"] == feedback.sha256(c) and meta["settings"]["model"] == "medium"
    assert meta["chart"] == "A - T.txt" and meta["info"] == {"bpm": 300}
    assert feedback.archive_if_edited(c, lambda m: None) is None           # unchanged
    chart(d / "A - T.txt", AUTO.replace(": 8 4 12", ": 8 4 24"))
    got = feedback.archive_if_edited(c, lambda m: None)
    assert got and os.path.isfile(os.path.join(got, "auto.txt.autogen"))
    assert "24" in open(os.path.join(got, "edited.txt.edited"), encoding="utf-8").read()


def test_diff_finds_each_kind_of_edit(tmp_path):
    edit = """
: 0 4 10 Hel
: 4 4 10 lo
* 8 4 24  world
- 15
: 18 4 10 How
: 22 8 10  are
- 30
: 30 2 10  you
: 32 2 10  ~
: 34 4 10  now
- 40
: 44 8 5 Good
: 52 4 5  bye
: 56 4 5  now
"""
    a = chart(tmp_path / "auto.txt", AUTO)
    e = chart(tmp_path / "edit.txt", edit)
    d = feedback.diff_charts(a, e)
    assert d["edited"] and d["matched"] >= 9
    (p,) = d["pitch"]
    assert p["delta"] == 12 and p["octave"] and p["auto"]["text"].strip() == "world"
    assert [k["change"] for k in d["kinds"]] == [":->*"]
    starts = {t["auto"]["text"].strip(): t for t in d["timing"]}
    assert starts["How"]["pos"] == "start" and starts["How"]["start_ms"] == 100   # 2 beats
    assert starts["you"]["len_ms"] < 0                                            # shortened
    types_ = sorted(ev["type"] for ev in d["structure"])
    assert types_ == ["added", "split"]
    assert d["lines"]["added"] and d["lines"]["added"][0]["text"].strip() == "you"
    assert d["structure"][0]["at"].startswith("0:")


def test_gap_change_is_a_global_shift(tmp_path):
    a = chart(tmp_path / "auto.txt", AUTO, gap=1000)
    e = chart(tmp_path / "edit.txt", AUTO, gap=1500)
    d = feedback.diff_charts(a, e)
    assert d["header"]["GAP"] == ["1000", "1500"] and d["gap_delta_ms"] == 500
    assert d["global_shift_ms"] == 500 and all(t["resid_ms"] == 0 for t in d["timing"])


def test_repeated_chorus_is_not_paired_with_another_repeat(tmp_path):
    chorus = ": {b} 4 10 la\n: {c} 4 10  di\n: {d} 4 10  da\n- {e}\n"
    auto = "".join(chorus.format(b=b, c=b + 4, d=b + 8, e=b + 14) for b in (0, 200, 400))
    edit = "".join(chorus.format(b=b, c=b + 4, d=b + 8, e=b + 14) for b in (200, 400))
    d = feedback.diff_charts(chart(tmp_path / "a.txt", auto), chart(tmp_path / "e.txt", edit))
    assert d["matched"] == 6 and not d["timing"]                 # the later repeats match
    assert [ev["type"] for ev in d["structure"]] == ["deleted"] * 3
    assert d["structure"][0]["auto"][0]["beat"] == 0


def test_relative_and_cp1252_charts_parse(tmp_path):
    p = tmp_path / "r.txt"
    p.write_bytes("#TITLE:Caf\xe9\n#BPM:300\n#RELATIVE:yes\n: 0 4 1 a\n- 8 8\n: 0 4 1 b\nE\n"
                  .encode("cp1252"))
    c = feedback.parse_chart(str(p))
    assert c["header"]["TITLE"] == "Café" and [n["beat"] for n in c["notes"]] == [0, 8]
    assert [n["line"] for n in c["notes"]] == [0, 1]


def make_library(tmp_path):
    lib = tmp_path / "lib"
    s1 = lib / "A - T"
    s1.mkdir(parents=True)
    c = chart(s1 / "A - T.txt", AUTO)
    feedback.save_snapshot(c, core.Options(mp3="x.mp3"), log=lambda m: None)
    chart(s1 / "A - T.txt", AUTO.replace(": 8 4 12", ": 8 4 0"))          # octave fix
    s2 = lib / "B - U"                                                      # untouched
    s2.mkdir()
    feedback.save_snapshot(chart(s2 / "B - U.txt", AUTO), log=lambda m: None)
    s3 = lib / "C - V"                                                      # header only
    s3.mkdir()
    c3 = chart(s3 / "C - V.txt", AUTO)
    feedback.save_snapshot(c3, log=lambda m: None)
    chart(s3 / "C - V.txt", "#YEAR:1995\n" + AUTO)
    s4 = lib / "D - W"                                                      # reference only
    s4.mkdir()
    chart(s4 / "D - W.txt", AUTO)
    chart(s4 / "D - W Good.txt", AUTO.replace(": 44 8 5", ": 46 6 5"))
    return lib


def test_scan_library_and_report(tmp_path):
    lib = make_library(tmp_path)
    md, rep = feedback.write_report(str(lib), str(tmp_path / "fb"))
    ed, ref = rep["groups"]["edited"], rep["groups"]["reference"]
    assert [s["song"] for s in ed["songs"]] == ["A - T"]
    assert ed["summary"]["pitch"]["octave"] == 1
    assert any("Octave errors: 1" in p for p in ed["patterns"])
    assert rep["header_only_edits"] == ["C - V"]
    assert [s["song"] for s in ref["songs"]] == ["D - W"]
    assert "unknown" in ref["songs"][0]["note"]
    text = open(md, encoding="utf-8").read()
    assert "A - T @ 0:01.40" in text and "Most common error patterns" in text
    assert json.load(open(tmp_path / "fb" / "latest.json", encoding="utf-8"))["folders"] == 4
    assert len(os.listdir(tmp_path / "fb" / "reports")) == 2
    _, rep2 = feedback.write_report(str(lib), str(tmp_path / "fb"), references=False)
    assert not rep2["groups"]["reference"]["songs"]


def test_renamed_chart_still_compared(tmp_path):
    lib = make_library(tmp_path)
    os.rename(lib / "A - T" / "A - T.txt", lib / "A - T" / "Renamed.txt")
    (lib / "A - T" / "Renamed.txt").write_text(
        (lib / "A - T" / ".autogen" / "A - T.txt.autogen").read_text().replace(" 12 ", " 13 "))
    scan = feedback.scan_library(str(lib), references=False)
    (s,) = [x for x in scan["songs"] if x["song"] == "A - T"]
    assert s["pitch"][0]["delta"] == 1


def test_cli_feedback(monkeypatch, tmp_path):
    got = []
    monkeypatch.setattr(feedback, "main", lambda argv=None: got.append(argv))
    monkeypatch.setattr(cli, "generate", lambda *a, **k: pytest.fail("must not generate"))
    for argv in (["--feedback"], ["--feedback", str(tmp_path)]):
        monkeypatch.setattr(sys, "argv", ["ultrastar_song_manager.py", *argv])
        cli.main()
    assert got == [[], [str(tmp_path)]]


def test_generate_saves_snapshot_and_archives_edits(tmp_path, monkeypatch):
    """pipeline.generate keeps the chart as generated, and an edited chart
    it is about to replace."""
    import types

    import numpy as np
    mp3 = tmp_path / "A - T.mp3"
    mp3.write_bytes(b"x")
    lyr = tmp_path / "l.txt"
    lyr.write_text("a b\n", encoding="utf-8")
    monkeypatch.setitem(sys.modules, "librosa", types.SimpleNamespace(
        load=lambda *a, **k: (np.zeros(core.SR * 10), core.SR)))
    n = 1000
    monkeypatch.setattr(pipeline, "read_tags", lambda p: {})
    monkeypatch.setattr(pipeline, "estimate_bpm", lambda *a: 300.0)
    monkeypatch.setattr(pipeline, "track_pitch", lambda y, log: (
        np.arange(n) * core.HOP_S, np.full(n, 60.0), np.ones(n, bool)))
    monkeypatch.setattr(pipeline, "activity_mask", lambda *a: None)
    monkeypatch.setattr(pipeline, "transcribe", lambda *a, **k: [core.Word("a", 1, 1.2)])
    monkeypatch.setattr(pipeline, "align_lyrics", lambda *a, **k: [core.Word("a", 1, 1.4, 0),
                                                              core.Word("b", 1.5, 2, 0)])
    monkeypatch.setattr(pipeline, "build_notes", lambda words, *a, **k: [
        core.Note(w.start, w.end, 12, (" " if i else "") + w.text, 0) for i, w in enumerate(words)])
    monkeypatch.setattr(pipeline, "collect_tags", lambda *a: {})
    o = dict(mp3=str(mp3), lyrics=str(lyr), use_demucs=False, out_dir=str(tmp_path / "lib"),
             snap_key=False, golden=False, artist="A", title="T")
    txt = pipeline.generate(core.Options(**o), log=lambda m: None)
    snap, meta = feedback.snapshot_paths(txt)
    assert open(snap).read() == open(txt).read()
    info = json.load(open(meta))
    assert info["settings"]["lyrics"] == str(lyr) and info["info"]["lyrics_source"] == "file"
    with open(txt, "a") as f:
        f.write("\n")                                     # "edit" it
    pipeline.generate(core.Options(**o), log=lambda m: None)
    hist = os.path.join(os.path.dirname(snap), "history")
    assert len(os.listdir(hist)) == 1


def test_generate_drops_extra_words_that_are_backing_vocals(tmp_path, monkeypatch):
    """Whisper hears "(Go West)" backing vocals; with backing left out of the
    lyrics they must not come back as extra sung words."""
    import types

    import numpy as np
    mp3 = tmp_path / "A - T.mp3"
    mp3.write_bytes(b"x")
    lyr = tmp_path / "l.txt"
    lyr.write_text("hello there\n(Go West)\n(Go West)\nhello again\n", encoding="utf-8")
    monkeypatch.setitem(sys.modules, "librosa", types.SimpleNamespace(
        load=lambda *a, **k: (np.zeros(core.SR * 10), core.SR)))
    n = 1000
    monkeypatch.setattr(pipeline, "read_tags", lambda p: {})
    monkeypatch.setattr(pipeline, "estimate_bpm", lambda *a: 300.0)
    monkeypatch.setattr(pipeline, "track_pitch", lambda y, log: (
        np.arange(n) * core.HOP_S, np.full(n, 60.0), np.ones(n, bool)))
    monkeypatch.setattr(pipeline, "activity_mask", lambda *a: None)
    monkeypatch.setattr(pipeline, "transcribe", lambda *a, **k: [core.Word("a", 1, 1.2)])
    monkeypatch.setattr(pipeline, "align_lyrics", lambda *a, **k: [
        core.Word("hello", 1, 1.4, 0), core.Word("Go", 2, 2.3, 0.5, extra=True),
        core.Word(" West,", 2.3, 2.6, 0.5, extra=True), core.Word("yeah", 3, 3.3, 0.5, extra=True),
        core.Word("there", 4, 4.5, 0)])
    monkeypatch.setattr(pipeline, "build_notes", lambda words, *a, **k: [
        core.Note(w.start, w.end, 12, " " + w.text.strip(), 0) for w in words])
    monkeypatch.setattr(pipeline, "collect_tags", lambda *a: {})
    o = dict(mp3=str(mp3), lyrics=str(lyr), use_demucs=False, out_dir=str(tmp_path / "lib"),
             snap_key=False, golden=False, artist="A", title="T")
    txt = open(pipeline.generate(core.Options(**o), log=lambda m: None)).read()
    assert "hello" in txt and "yeah" in txt and "West" not in txt and " Go" not in txt
    txt = open(pipeline.generate(core.Options(keep_backing=True, **o), log=lambda m: None)).read()
    assert "West" in txt
