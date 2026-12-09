"""Chart Editor model: load, edits, undo/redo, line breaks, save + backup."""
import os

import pytest

from ultrastar.chartdoc import ChartDoc, backup_path
from ultrastar.chart import load_ultrastar

CHART = """#TITLE:T
#ARTIST:A
#MP3:song.mp3
#BPM:300
#GAP:1000
: 0 4 10 Hel
: 4 4 12 lo
- 10
* 12 8 14  world
R 20 4 14 ~
E
"""


@pytest.fixture
def doc(tmp_path):
    p = tmp_path / "c.txt"
    p.write_text(CHART, encoding="utf-8")
    return ChartDoc(str(p))


def ids(doc):
    return [n["id"] for n in doc.notes]


def test_load_matches_chart_reader(doc):
    assert [(n["kind"], n["beat"], n["length"], n["pitch"], n["text"]) for n in doc.notes] == [
        (":", 0, 4, 10, "Hel"), (":", 4, 4, 12, "lo"), ("*", 12, 8, 14, " world"),
        ("R", 20, 4, 14, "~")]
    assert [n["br"] for n in doc.notes] == [None, None, 10, None]
    ref = load_ultrastar(doc.path)
    song = doc.song()
    assert [round(n["start"], 6) for n in song["notes"]] == [round(n["start"], 6)
                                                            for n in ref["notes"]]
    assert song["cuts"] == pytest.approx(ref["cuts"])
    assert song["lines"] == ref["lines"]
    assert doc.to_sec(4) == pytest.approx(1.0 + 4 * 15 / 300)   # GAP/1000 + beat*15/BPM
    assert not doc.dirty


def test_unchanged_save_round_trips(doc, tmp_path):
    out = str(tmp_path / "out.txt")
    doc.save(out)
    assert open(out, encoding="utf-8").read() == CHART


def test_move_resize_add_delete_with_undo_redo(doc):
    a, b, c, d = ids(doc)
    assert doc.move({b}, dbeat=2, dpitch=-1)
    assert doc.by_id(b)["beat"] == 6 and doc.by_id(b)["pitch"] == 11
    assert doc.resize(c, length=3)
    assert doc.by_id(c)["length"] == 3
    new = doc.add(30, 2, 9)
    assert doc.by_id(new)["text"] == " la" and ids(doc)[-1] == new
    assert doc.delete({a})
    assert doc.dirty and a not in ids(doc)
    for _ in range(4):
        assert doc.undo()
    assert not doc.undo() and not doc.dirty
    assert doc.by_id(b)["beat"] == 4 and doc.by_id(c)["length"] == 8
    assert doc.redo() and doc.by_id(b)["beat"] == 6
    doc.move({b}, dbeat=-1)
    assert not doc.can_redo()                     # a new edit drops the redo list


def test_moving_past_a_note_keeps_beat_order(doc):
    a, b, c, d = ids(doc)
    doc.move({a}, dbeat=25)
    assert ids(doc) == [b, c, d, a]
    assert doc.notes[0]["br"] is None
    doc.move({b}, dbeat=-100)                      # clamped at beat 0
    assert doc.by_id(b)["beat"] == 0


def test_update_attributes_and_line_breaks(doc):
    a, b, c, d = ids(doc)
    assert doc.update(b, kind="F", text=" yo", pitch=3, line_break=True)
    n = doc.by_id(b)
    assert (n["kind"], n["text"], n["pitch"]) == ("F", " yo", 3)
    assert n["br"] == 4                            # break where the previous note ends
    assert len(doc.song()["lines"]) == 3
    assert not doc.update(b, kind="F")             # no change: no undo step
    assert doc.update(c, line_break=False)
    assert len(doc.song()["lines"]) == 2
    assert not doc.update(a, line_break=True)      # the first note always starts a line
    with pytest.raises(ValueError):
        doc.update(a, kind="X")
    assert doc.toggle_break(d) and doc.by_id(d)["br"] == 20
    assert doc.toggle_break(d) and doc.by_id(d)["br"] is None


def test_deleting_a_line_start_hands_the_break_on(doc):
    a, b, c, d = ids(doc)
    doc.delete({c})
    assert doc.by_id(d)["br"] == 10
    assert "- 10" in doc.lines_out()


def test_split_merge_and_kind(doc):
    a, b, c, d = ids(doc)
    m = doc.split(c)
    assert doc.by_id(c)["length"] == 4 and doc.by_id(m)["beat"] == 16
    assert doc.by_id(m)["text"] == "~" and doc.by_id(m)["kind"] == "*"
    assert doc.merge({a, b})
    assert doc.by_id(a)["length"] == 8 and doc.by_id(a)["text"] == "Hello"
    assert doc.set_kind({a, c}, "*")
    assert doc.by_id(a)["kind"] == "*"
    assert not doc.set_kind({a}, "*")


def test_break_stays_valid_after_edits(doc):
    a, b, c, d = ids(doc)
    doc.resize(c, start=8)                         # now starts before its '- 10'
    out = doc.lines_out()
    br = int(next(l for l in out if l.startswith("-")).split()[1])
    assert 4 <= br <= 8


def test_gap_shifts_everything(doc):
    t = doc.song()["notes"][0]["start"]
    assert doc.set_gap(1500)
    assert doc.song()["notes"][0]["start"] == pytest.approx(t + 0.5)
    assert "#GAP:1500" in doc.lines_out()
    doc.undo()
    assert "#GAP:1000" in doc.lines_out()


def test_save_keeps_one_backup_of_the_original(doc):
    orig = open(doc.path, encoding="utf-8").read()
    doc.update(doc.notes[0]["id"], text="Jel")
    bak = doc.save()
    assert bak == backup_path(doc.path) and open(bak, encoding="utf-8").read() == orig
    assert ": 0 4 10 Jel" in open(doc.path, encoding="utf-8").read()
    assert not doc.dirty
    doc.update(doc.notes[0]["id"], text="Kel")
    assert doc.save() is None                      # second save: backup untouched
    assert open(bak, encoding="utf-8").read() == orig
    assert not os.path.exists(doc.path + ".tmp")
    assert ChartDoc(doc.path).notes[0]["text"] == "Kel"


def test_duet_charts_are_editable_and_keep_their_sections(tmp_path):
    p = tmp_path / "d.txt"
    p.write_text("#TITLE:T\n#BPM:300\nP1\n: 0 4 1 a\n- 6\n: 8 4 1 c\nP2\n: 2 4 1 b\nE\n",
                 encoding="utf-8")
    d = ChartDoc(str(p))
    assert not d.read_only and d.duet and d.singers() == [1, 2]
    assert [(n["text"], n["singer"]) for n in d.notes] == [("a", 1), ("b", 2), ("c", 1)]
    assert d.lines_out()[2:] == ["P1", ": 0 4 1 a", "- 6", ": 8 4 1 c", "P2", ": 2 4 1 b", "E"]
    assert len(d.song()["lines"]) == 3
    assert d.set_singer([d.notes[2]["id"]], 2)
    d.save()
    assert ChartDoc(str(p)).lines_out()[2:] == ["P1", ": 0 4 1 a", "P2", ": 2 4 1 b",
                                               "- 6", ": 8 4 1 c", "E"]
    d.undo()
    assert d.notes[2]["singer"] == 1


def test_solo_chart_becomes_a_duet_when_notes_get_a_singer(tmp_path):
    p = tmp_path / "s.txt"
    p.write_text("#TITLE:T\n#BPM:300\n: 0 4 1 a\n- 6\n: 8 4 1 b\nE\n", encoding="utf-8")
    d = ChartDoc(str(p))
    assert not d.duet and d.singers() == [0]
    assert d.lines_out()[2:] == [": 0 4 1 a", "- 6", ": 8 4 1 b", "E"]
    d.set_singer([d.notes[1]["id"]], 2)
    assert d.duet and d.lines_out()[2:] == ["P1", ": 0 4 1 a", "P2", ": 8 4 1 b", "E"]


def test_p3_and_relative_charts_are_view_only(tmp_path):
    p = tmp_path / "d.txt"
    p.write_text("#TITLE:T\n#BPM:300\nP3\n: 0 4 1 a\nE\n", encoding="utf-8")
    d = ChartDoc(str(p))
    assert d.read_only
    with pytest.raises(ValueError):
        d.save()


def test_cp1252_and_missing_bpm(tmp_path):
    p = tmp_path / "w.txt"
    p.write_bytes("#TITLE:Caf\xe9\n#BPM:200,5\n: 0 2 3 caf\xe9\nE\n".encode("cp1252"))
    d = ChartDoc(str(p))
    assert d.bpm == 200.5 and d.notes[0]["text"] == "café"
    q = tmp_path / "x.txt"
    q.write_text("#TITLE:T\n: 0 1 1 a\n", encoding="utf-8")
    with pytest.raises(ValueError):
        ChartDoc(str(q))


def test_copy_paste_and_duplicate(doc):
    a, b, c, d = ids(doc)
    clip = doc.copy({b, c, d})
    assert [x["beat"] for x in clip] == [0, 8, 16] and clip[0]["br"] is None
    assert clip[1]["br"] == 6                      # the '- 10' inside the selection
    new = doc.paste(clip, 40)
    assert [doc.by_id(i)["beat"] for i in new] == [40, 48, 56]
    assert doc.by_id(new[1])["br"] == 46 and doc.by_id(new[0])["text"] == "lo"
    assert len(doc.notes) == 7
    doc.undo()
    assert len(doc.notes) == 4
    dup = doc.duplicate({a, b})                    # straight after the selection
    assert [doc.by_id(i)["beat"] for i in dup] == [8, 12]
    doc.checkpoint()
    doc.paste(clip, 100, checkpoint=False)
    doc.revert_checkpoint()
    assert len(doc.notes) == 6


def test_first_note_earlier_lowers_gap_and_keeps_other_times(doc):
    a, b, c, d = ids(doc)
    times = {i: doc.to_sec(doc.by_id(i)["beat"]) for i in (b, c, d)}
    assert doc.min_beat() == -20                       # GAP 1 s = 20 beats at BPM 300
    assert doc.resize(a, start=-6, length=10)          # 0.3 s earlier, same end
    assert doc.gap_ms == pytest.approx(700) and doc.by_id(a)["beat"] == 0
    assert doc.to_sec(doc.by_id(a)["beat"]) == pytest.approx(0.7)
    assert {i: doc.to_sec(doc.by_id(i)["beat"]) for i in (b, c, d)} == pytest.approx(times)
    assert "#GAP:700" in doc.lines_out() and "- 16" in doc.lines_out()
    doc.undo()
    assert doc.gap_ms == 1000 and doc.by_id(a)["beat"] == 0
    doc.move({a}, dbeat=-500)                          # can't go before 0 s
    assert doc.gap_ms == pytest.approx(0) and doc.to_sec(doc.by_id(a)["beat"]) == 0
    doc.undo()
    doc.update(a, beat=-3)                             # typed in the panel
    assert doc.gap_ms == pytest.approx(850)


def test_gap_to_first_note(doc):
    a = doc.notes[0]["id"]
    doc.move({a}, dbeat=2)                             # first note now at beat 2
    t = [doc.to_sec(n["beat"]) for n in doc.notes]
    assert doc.gap_to_first_note()
    assert doc.notes[0]["beat"] == 0 and doc.gap_ms == pytest.approx(1100)
    assert [doc.to_sec(n["beat"]) for n in doc.notes] == pytest.approx(t)
    assert not doc.gap_to_first_note()


def test_gap_written_without_rounding(doc):
    doc.set_gap(123456.7)
    assert "#GAP:123456.7" in doc.lines_out()


def test_replace_filler_text(tmp_path):
    p = tmp_path / "f.txt"
    p.write_text("#TITLE:T\n#BPM:300\n#GAP:0\n: 0 2 1 Nah\n: 2 2 1  nah,\n: 4 2 1 ~\n"
                 ": 6 2 1  nah!\n: 8 2 1  banana\n- 10\n: 12 2 1 na\n: 14 2 1 h\nE\n",
                 encoding="utf-8")
    d = ChartDoc(str(p))
    assert len(d.find_text(" NAH ")) == 3
    assert d.replace_text("nah", "ooh") == 3
    assert [n["text"] for n in d.notes] == ["Ooh", " ooh,", "~", " ooh!", " banana", "na", "h"]
    d.undo()                                           # one undo step
    assert d.notes[0]["text"] == "Nah"
    only = {d.notes[1]["id"]}
    assert d.replace_text("nah", "la", ids=only) == 1 and d.notes[0]["text"] == "Nah"
    assert d.replace_text("xyz", "la") == 0 and d.replace_text("nah", "  ") == 0


def test_unreadable_note_lines_make_the_chart_view_only(tmp_path):
    """Saving would leave them out (M3): the editor opens it read-only instead."""
    p = tmp_path / "c.txt"
    p.write_text("#TITLE:T\n#ARTIST:A\n#BPM:300\n: 0 4 1 a\n: four 4 1 b\n: 8 4 1 c\nE\n",
                 encoding="utf-8")
    doc = ChartDoc(str(p))
    assert doc.bad_lines == [": four 4 1 b"] and "can't be read" in doc.read_only
    with pytest.raises(ValueError):
        doc.save()
    assert ": four 4 1 b" in p.read_text(encoding="utf-8")


def test_save_drops_the_cp1252_encoding_tag(tmp_path):
    """The editor always saves UTF-8, so #ENCODING:CP1252 would make UltraStar
    show the accents wrong (M5)."""
    p = tmp_path / "c.txt"
    p.write_bytes("#TITLE:Café\n#ARTIST:A\n#ENCODING:CP1252\n#BPM:300\n: 0 4 1 é\nE\n"
                  .encode("cp1252"))
    doc = ChartDoc(str(p))
    doc.save()
    text = p.read_bytes().decode("utf-8")
    assert "#ENCODING" not in text and "#TITLE:Café" in text and "é\n" in text
    assert os.path.exists(backup_path(str(p)))


def test_words_ended_by_a_trailing_space_are_not_joined(tmp_path):
    """Oasis - Half The World Away (UltraSinger): words end with a space,
    often on a held "~ " note, instead of starting with one.  The editor,
    Song Preview and the reports showed "wouldlike", "leavethis"."""
    from ultrastar import chart, compare, fileio, player
    p = tmp_path / "A - B.txt"
    p.write_text("\n".join(["#TITLE:B", "#ARTIST:A", "#BPM:373.24", "#GAP:749",
                            ": 297 2 7 I ", ": 300 3 4 would", ": 304 2 5 ~ ",
                            ": 307 9 7 like ", "- 317", ": 327 3 1 to ", ": 333 6 8 leave",
                            ": 339 6 9 ~ ", ": 349 7 0 this ", "E"]) + "\n", encoding="utf-8")
    assert fileio.lead_word_spaces(["I ", "would", "~ ", "like "]) == ["I", " would", "~",
                                                                       " like "]
    doc = ChartDoc(str(p))
    lines = player.song_lines(doc)
    said = ["".join(t for t, _s, _f in player.lyric_parts(ln, -1)).strip() for ln in lines]
    assert said == ["I would like", "to leave this"]
    assert [n["text"] for n in chart.load_ultrastar(str(p))["notes"]][:4] == [
        "I", " would", "~", " like"]
    assert [t for *_x, t in compare.parse(str(p))[0]][4:7] == [" to", " leave", "~"]
