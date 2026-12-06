"""Library health check (health.py): what it finds and what it fixes."""
import os

from ultrastar import backups, health, library

GOOD = ["#TITLE:Wonderwall", "#ARTIST:Oasis", "#MP3:Oasis - Wonderwall.mp3",
        "#PREVIEWSTART:10.0", "#BPM:300", "#GAP:1000", ": 0 8 10 To", ": 10 4 12 day", "E"]


def song(root, name="Oasis - Wonderwall", chart=GOOD, files=("mp3",), raw=None):
    d = root / name
    d.mkdir()
    for ext in files:
        (d / f"{name}.{ext}").write_bytes(b"x")
    if raw is not None:
        (d / f"{name}.txt").write_bytes(raw)
    elif chart is not None:
        (d / f"{name}.txt").write_text("\n".join(chart) + "\n", encoding="utf-8")
    return library.read_song(str(d))


def texts(ps):
    return [(p.severity, p.text) for p in ps]


def test_healthy_song_has_no_problems(tmp_path):
    assert health.check_song(song(tmp_path)) == []


def test_missing_files_and_header_problems(tmp_path):
    e = song(tmp_path, chart=["#TITLE:T", "#ARTIST:A", "#MP3:gone.mp3", "#COVER:gone.jpg",
                              "#BPM:abc", ": 0 8 10 To", ": 4 8 10 o", ": 2 0 1 x"],
             files=())
    got = texts(health.check_song(e))
    assert ("error", "no music file") in got
    assert any(s == "error" and "#BPM" in t for s, t in got)
    assert ("error", "#MP3 names gone.mp3, which isn't there") in got
    assert ("warning", "#COVER names gone.jpg, which isn't there") in got
    assert ("warning", "no 'E' line at the end of the notes") in got
    assert any("out of order" in t for _, t in got)
    assert ("warning", "notes with no length") in got
    assert any("#PREVIEWSTART" in t for _, t in got)


def test_overlaps_and_no_notes(tmp_path):
    e = song(tmp_path, chart=GOOD[:6] + [": 0 12 10 To", ": 10 4 12 day", "E"])
    assert any("1 note(s) overlap" in t for _, t in texts(health.check_song(e)))
    e2 = song(tmp_path, "A - B", chart=GOOD[:6] + ["E"])
    assert ("error", "the UltraStar file has no notes") in texts(health.check_song(e2))


def test_no_chart_and_known_issue(tmp_path):
    e = song(tmp_path, chart=None)
    assert texts(health.check_song(e)) == [("error", "no UltraStar file")]
    e.issue = "damaged mp3"
    assert ("error", "known issue: damaged mp3") in texts(health.check_song(e))


def test_notes_past_the_end_of_the_music(tmp_path, monkeypatch):
    e = song(tmp_path)
    monkeypatch.setattr(health, "audio_length", lambda p: 0.4)
    got = texts(health.check_song(e))
    assert ("error", "notes run to 2 s but the music is only 0 s long") in got


def test_low_confidence_is_noted_until_edited(tmp_path):
    e = song(tmp_path)
    e.confidence, e.confidence_note = 50, "Confidence 50 (low)"
    assert any("low confidence (50)" in t for _, t in texts(health.check_song(e)))
    e.confidence_note += "\n(scored as generated; the chart has been edited since)"
    assert not any("confidence" in t for _, t in texts(health.check_song(e)))


def test_duplicates_and_report_order(tmp_path):
    a = song(tmp_path)
    b = song(tmp_path, "Oasis - Wonderwall (Remastered)",
             chart=[l.replace("Oasis - Wonderwall.mp3", "Oasis - Wonderwall (Remastered).mp3")
                    for l in GOOD])
    c = song(tmp_path, "Blur - Song 2", chart=None)
    rep = health.check_library([a, b, c])
    assert set(rep) == {a.folder, b.folder, c.folder}
    assert rep[a.folder][0].text.startswith("maybe in the library twice")
    assert health.summary(rep).startswith("3 song(s) with problems: 1 error(s)")
    assert health.summary({}) == "No problems found"


def test_fixes_back_up_and_repair(tmp_path):
    e = song(tmp_path, chart=None,
             raw="\n".join(["#TITLE:Caf\xe9", "#ARTIST:A", "#ENCODING:CP1252",
                            "#MP3:Oasis - Wonderwall.mp3", "#BPM:300", "#GAP:0",
                            ": 20 4 1 b", ": 0 4 1 a", "E"]).encode("cp1252"))
    ps = {p.fix: p for p in health.check_song(e) if p.fix}
    assert set(ps) == {"utf8", "sort", "preview"}
    assert health.fix(ps["utf8"]) == "rewritten as UTF-8"
    text = open(e.chart, encoding="utf-8").read()
    assert "#TITLE:Caf\xe9" in text and "#ENCODING" not in text
    assert health.fix(ps["sort"]) == "notes put in order"
    body = open(e.chart, encoding="utf-8").read()
    assert body.index(": 0 4 1 a") < body.index(": 20 4 1 b")
    assert health.fix(ps["preview"]).startswith("added #PREVIEWSTART")
    assert len(backups.list_backups(e.chart)) == 3
    assert health.check_song(library.read_song(e.folder)) == []


def test_leftover_files_noted(tmp_path):
    e = song(tmp_path)
    open(os.path.join(e.folder, "Oasis - Wonderwall.txt.tmp"), "w").close()
    assert any("leftover" in t for _, t in texts(health.check_song(e)))


def test_duet_sections_are_not_out_of_order(tmp_path):
    e = song(tmp_path, chart=GOOD[:6] + ["#P1:Him", "#P2:Her", "P1", ": 0 8 10 To", ": 10 4 12 day",
                                         "P2", ": 2 4 10 Oh", ": 20 4 12 yes", "E"])
    assert health.check_song(e) == []
    assert library.read_song(e.folder).duet


def test_blank_files_are_found_and_named(tmp_path):
    """A file of zero bytes where its data should be (an interrupted copy, a
    failing drive) is damaged: every decoder stops after its first seconds."""
    good = bytes(range(1, 256)) * 4000                     # ~1 MB, no blank blocks
    blank = b"ID3\x04" + b"\x01" * 90_000 + b"\0" * 4_000_000   # a tag, a start, then nothing
    d = tmp_path / "A - B"
    d.mkdir()
    (d / "A - B.mp3").write_bytes(blank)
    (d / "A - B.mp4").write_bytes(good)
    (d / "A - B.jpg").write_bytes(b"\xff\xd8" + b"\0" * 20_000)
    assert health.looks_blank(str(d / "A - B.mp3"))
    assert not health.looks_blank(str(d / "A - B.mp4"))
    assert health.looks_blank(str(d / "A - B.jpg"))
    assert not health.looks_blank(str(d / "gone.mp3"))
    assert not health.looks_blank(str(d / "A - B.jpg")[:-4] + ".nothing")
    e = library.read_song(str(d))
    e.issue = "damaged mp3"                       # what a stopped run remembered
    ps = health.check_song(e)
    assert [p.damaged for p in ps if p.damaged] == ["mp3", "cover"]
    assert not any("known issue" in p.text for p in ps)    # said once, by the check
    assert any("music (mp3) file is damaged" in p.text for p in ps)


def test_a_tags_padding_is_not_damage(tmp_path):
    f = tmp_path / "x.mp3"
    f.write_bytes(b"ID3\x04" + b"\0" * 10_000 + bytes(range(1, 256)) * 20_000)
    assert not health.looks_blank(str(f))


def test_unreadable_note_lines_block_the_sort_fix(tmp_path):
    """The sort fix saves through ChartDoc, which used to drop note lines it
    couldn't read (M3): with such lines it is not offered, and refuses."""
    e = song(tmp_path, chart=["#TITLE:T", "#ARTIST:A", "#MP3:Oasis - Wonderwall.mp3",
                              "#PREVIEWSTART:1", "#BPM:300", "#GAP:0",
                              ": 20 4 1 b", ": x 4 1 ???", ": 0 4 1 a", "E"])
    ps = health.check_song(e)
    assert not any(p.fix == "sort" for p in ps)
    assert any("out of order" in p.text and "unreadable" in p.text for p in ps)
    import pytest
    with pytest.raises(ValueError, match="can't be read"):
        health.fix(health.Problem(e.folder, "warning", "x", "sort", e.chart))
    assert ": x 4 1 ???" in open(e.chart, encoding="utf-8").read()


def test_utf8_fix_says_when_bytes_have_no_cp1252_meaning(tmp_path):
    """No silent change (L2): the fix keeps them and says so."""
    e = song(tmp_path, chart=None, raw=b"#TITLE:Caf\xe9\x81\n#ARTIST:A\n#MP3:Oasis - "
             b"Wonderwall.mp3\n#PREVIEWSTART:1\n#BPM:300\n#GAP:0\n: 0 4 1 a\nE\n")
    p = next(p for p in health.check_song(e) if p.fix == "utf8")
    assert "1 byte(s) with no CP1252 meaning" in health.fix(p)
    assert "#TITLE:Caf\xe9\x81" in open(e.chart, encoding="utf-8").read()


def test_a_missing_audio_file_named_by_any_file_tag_is_found(tmp_path):
    """#AUDIO/#VOCALS/#INSTRUMENTAL are checked too (D3: library.FILE_TAGS)."""
    e = song(tmp_path, chart=GOOD[:3] + ["#AUDIO:gone.mp3", "#VOCALS:v.mp3"] + GOOD[3:])
    t = texts(health.check_song(e))
    assert ("error", "#AUDIO names gone.mp3, which isn't there") in t
    assert ("warning", "#VOCALS names v.mp3, which isn't there") in t
