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


# ------------------------------------------------- keys, fix kinds, auto fixes ---
HEAD = ["#TITLE:Wonderwall", "#ARTIST:Oasis", "#MP3:Oasis - Wonderwall.mp3",
        "#PREVIEWSTART:10.0", "#BPM:300", "#GAP:1000"]


def by_key(ps):
    return {p.key: p for p in ps}


def old(path, hours=2):
    import time
    t = time.time() - hours * 3600
    os.utime(path, (t, t))


def test_every_problem_has_a_known_key_and_fix_kind(tmp_path):
    e = song(tmp_path, chart=["#TITLE:T", "#ARTIST:A", "#MP3:gone.mp3", "#COVER:gone.jpg",
                              "#BPM:abc", "#GAP:12 ms", ": 0 8 10 To", ": 4 8 10 o",
                              ": 2 0 1 x"], files=())
    ps = health.check_song(e)
    assert all(p.key in health.KEYS for p in ps)
    k = by_key(ps)
    assert set(k) >= {"nomusic", "bpm", "gap", "tag_mp3", "tag_cover", "noend", "sort",
                      "zerolen", "preview"}
    assert (k["nomusic"].kind, k["nomusic"].need) == ("repair", ("mp3",))
    assert k["bpm"].kind == ""                    # no backup, no music: mark only
    assert k["gap"].kind == "auto" and k["noend"].kind == "auto"
    assert (k["tag_mp3"].kind, k["tag_mp3"].need) == ("repair", ("mp3",))
    assert k["tag_cover"].kind == "cover" and k["tag_cover"].label == "Find Cover"


def test_overlap_fix_shortens_the_earlier_note_and_keeps_every_other_byte(tmp_path):
    lines = HEAD + [": 0 12 10 Toé", "- 11", "* 10 4 12 day", ": 20 4 5 a",
                    ": 20 2 5 b", "E"]
    raw = "\r\n".join(lines).encode("cp1252") + b"\r\n"
    e = song(tmp_path, chart=None, raw=raw)
    p = by_key(health.check_song(e))["overlap"]
    assert p.kind == "auto" and "same beat" in p.text
    assert health.fix(p, "Health fix test").startswith("shortened 1 note(s)")
    want = raw.replace(b": 0 12 10 To\xe9", b": 0 10 10 To\xe9")
    assert open(e.chart, "rb").read() == want       # only the fixed line changed
    # the same-beat pair is left, now a mark-only row
    left = by_key(health.check_song(library.read_song(e.folder)))["overlap"]
    assert left.kind == "" and "1 note(s) overlap" in left.text


def test_overlap_fix_works_per_duet_part_and_not_with_unreadable_lines(tmp_path):
    e = song(tmp_path, chart=HEAD + ["#P1:Him", "#P2:Her", "P1", ": 0 30 10 To", ": 10 4 12 day",
                                     "P2", ": 0 8 10 Oh", ": 20 4 12 yes", "E"])
    health.fix(by_key(health.check_song(e))["overlap"])
    text = open(e.chart, encoding="utf-8").read()
    assert ": 0 10 10 To" in text and ": 0 8 10 Oh" in text
    e2 = song(tmp_path, "A - B", chart=HEAD + [": 0 12 10 To", ": x 1 1 ?", ": 10 4 12 day",
                                               "E"])
    p = by_key(health.check_song(e2))["overlap"]
    assert p.kind == ""
    import pytest
    with pytest.raises(ValueError, match="can't be read"):
        health.fix(health.Problem(e2.folder, "warning", "x", "overlap", e2.chart))


def test_zero_length_and_missing_end_fixes(tmp_path):
    e = song(tmp_path, chart=HEAD + [": 0 0 10 To", ": 4 4 12 day", ": 8 0 3 a"])
    k = by_key(health.check_song(e))
    assert k["zerolen"].kind == "auto" and k["noend"].kind == "auto"
    assert health.fix(k["zerolen"]) == "gave 2 note(s) a length of 1 beat"
    assert health.fix(k["noend"]) == "added the E line after the last note"
    assert open(e.chart, encoding="utf-8").read().splitlines()[-4:] == [
        ": 0 1 10 To", ": 4 4 12 day", ": 8 1 3 a", "E"]
    assert health.check_song(library.read_song(e.folder)) == []
    same = song(tmp_path, "A - B", chart=HEAD + [": 0 0 10 a", ": 0 4 12 b", "E"])
    assert by_key(health.check_song(same))["zerolen"].kind == ""


def test_gap_with_text_gets_its_number(tmp_path):
    e = song(tmp_path, chart=HEAD[:5] + ["#GAP:1200,5 ms"] + GOOD[6:])
    p = by_key(health.check_song(e))["gap"]
    assert health.fix(p) == "#GAP set to 1200.5"
    assert "#GAP:1200.5\n" in open(e.chart, encoding="utf-8").read()
    e2 = song(tmp_path, "A - B", chart=HEAD[:5] + ["#GAP:soon"] + GOOD[6:])
    assert by_key(health.check_song(e2))["gap"].kind == ""


def test_file_tags_repointed_to_a_file_in_the_folder(tmp_path):
    e = song(tmp_path, chart=HEAD[:3] + ["#COVER:old.jpg", "#BACKGROUND:bg.jpg",
                                         "#VIDEO:old.mp4", "#AUDIO:x.mp3"] + GOOD[3:],
             files=("mp3", "jpg", "avi"))
    (tmp_path / "Oasis - Wonderwall" / "Oasis - Wonderwall [BG].png").write_bytes(b"x")
    k = by_key(health.check_song(e))
    for key in ("tag_cover", "tag_background", "tag_video", "tag_audio"):
        assert k[key].kind == "auto", key
    reason = health.run_reason()
    for key in ("tag_cover", "tag_background", "tag_video", "tag_audio"):
        health.fix(k[key], reason)
    text = open(e.chart, encoding="utf-8").read()
    assert "#COVER:Oasis - Wonderwall.jpg" in text
    assert "#BACKGROUND:Oasis - Wonderwall [BG].png" in text
    assert "#VIDEO:Oasis - Wonderwall.avi" in text and "#AUDIO:Oasis - Wonderwall.mp3" in text
    assert len(backups.list_backups(e.chart)) == 1       # one backup for the whole run
    assert health.check_song(library.read_song(e.folder)) == []


def test_file_tags_with_nothing_to_point_at(tmp_path):
    e = song(tmp_path, chart=HEAD[:2] + ["#MP3:gone.mp3", "#BACKGROUND:bg.jpg",
                                         "#VIDEO:v.mp4", "#VOCALS:v.mp3"] + GOOD[3:],
             files=("mp3", "ogg"))
    k = by_key(health.check_song(e))
    assert (k["tag_mp3"].kind, k["tag_mp3"].need) == ("repair", ("mp3",))   # two to pick from
    assert (k["tag_video"].kind, k["tag_video"].need) == ("repair", ("video",))
    assert k["tag_audio"].kind == ""
    assert health.fix(k["tag_background"]) == "removed #BACKGROUND (no such file)"
    assert "#BACKGROUND" not in open(e.chart, encoding="utf-8").read()


def test_old_leftovers_go_to_the_recycle_bin(tmp_path, monkeypatch):
    e = song(tmp_path)
    young = os.path.join(e.folder, "Oasis - Wonderwall.txt.abc.tmp")
    open(young, "w").close()
    p = by_key(health.check_song(e))["leftover"]
    assert p.kind == "" and "less than an hour old" in p.text
    old(young)
    p = by_key(health.check_song(e))["leftover"]
    assert p.kind == "auto"
    binned = []
    monkeypatch.setattr(library, "send_to_trash", binned.append)
    assert health.fix(p) == "sent 1 leftover file(s) to the Recycle Bin"
    assert binned == [young]


def test_queued_kinds(tmp_path, monkeypatch):
    e = song(tmp_path, chart=None)
    assert by_key(health.check_song(e))["nochart"].kind == "generate"
    e.issue = "damaged on disk: video"
    assert by_key(health.check_song(e))["issue"].need == ("video",)
    e.issue = "damaged mp3"
    k = by_key(health.check_song(e))
    assert k["issue"].need == ("mp3",) and k["nochart"].kind == ""   # music first
    e.issue = "damaged on disk: cover"
    assert by_key(health.check_song(e))["issue"].kind == "cover"
    nonotes = song(tmp_path, "A - B", chart=HEAD + ["E"], files=("mp3",))
    assert by_key(health.check_song(nonotes))["nonotes"].kind == "generate"
    nomusic = song(tmp_path, "C - D", chart=None, files=())
    assert by_key(health.check_song(nomusic))["nochart"].kind == ""


def test_damaged_files_are_queued(tmp_path, monkeypatch):
    e = song(tmp_path, files=("mp3", "mp4", "jpg"))
    monkeypatch.setattr(health, "looks_blank", lambda p: True)
    k = by_key(health.check_song(library.read_song(e.folder)))
    assert (k["damaged_mp3"].kind, k["damaged_mp3"].need) == ("repair", ("mp3",))
    assert (k["damaged_video"].kind, k["damaged_video"].need) == ("repair", ("video",))
    assert k["damaged_cover"].kind == "cover"


def test_bad_bpm_restores_the_newest_backup_that_has_one(tmp_path):
    e = song(tmp_path)
    good = open(e.chart, "rb").read()
    backups.make_backup(e.chart, "before Generate")
    with open(e.chart, "w", encoding="utf-8") as f:
        f.write("\n".join(HEAD[:4] + ["#BPM:x"] + GOOD[5:]) + "\n")
    backups.make_backup(e.chart, "broken one")
    with open(e.chart, "w", encoding="utf-8") as f:
        f.write("\n".join(HEAD[:4] + ["#BPM:"] + GOOD[5:]) + "\n")
    p = by_key(health.check_song(e))["bpm"]
    assert p.kind == "restore" and p.label == "Restore"
    assert health.fix(p).startswith("restored the backup")
    assert open(e.chart, "rb").read() == good
    nobak = song(tmp_path, "A - B", chart=HEAD[:4] + ["#BPM:x"] + GOOD[5:])
    assert by_key(health.check_song(nobak))["bpm"].kind == "generate"


def test_notes_past_the_end_repair_a_cut_off_mp3(tmp_path, monkeypatch):
    e = song(tmp_path, files=("mp3", "mp4"))
    monkeypatch.setattr(health, "audio_length", lambda p: 0.4)
    monkeypatch.setattr(health, "video_length", lambda p: 200.0)
    p = by_key(health.check_song(e))["pastend"]
    assert (p.kind, p.need) == ("repair", ("mp3",)) and "cut off" in p.text
    monkeypatch.setattr(health, "video_length", lambda p: 3.0)
    assert by_key(health.check_song(e))["pastend"].kind == ""


def test_unreadable_chart_restores_when_there_is_a_backup(tmp_path, monkeypatch):
    e = song(tmp_path)
    real_open = open

    def failing(path, *a, **k):
        if str(path) == e.chart and "rb" in a:
            raise PermissionError("locked")
        return real_open(path, *a, **k)
    import builtins
    monkeypatch.setattr(builtins, "open", failing)
    assert by_key(health.check_song(e))["unreadable"].kind == ""
    monkeypatch.undo()
    backups.make_backup(e.chart, "x")
    monkeypatch.setattr(builtins, "open", failing)
    assert by_key(health.check_song(e))["unreadable"].kind == "restore"


def test_mark_only_kinds_and_duplicate_detail(tmp_path):
    e = song(tmp_path, chart=HEAD + [": 0 4 1 a", ": x 4 1 b", "E"])
    e.confidence, e.confidence_note = 40, ""
    k = by_key(health.check_song(e))
    assert k["badlines"].kind == "" and k["lowconf"].kind == ""
    a = song(tmp_path, "Oasis - Wonderwall (Live)", files=("mp3", "mp4"),
             chart=[l.replace("Oasis - Wonderwall.mp3", "Oasis - Wonderwall (Live).mp3")
                    for l in GOOD])
    a.confidence = 80
    b = song(tmp_path, "Oasis - Wonderwall (Remastered)", files=("mp3",),
             chart=[l.replace("Oasis - Wonderwall.mp3", "Oasis - Wonderwall (Remastered).mp3")
                    for l in GOOD])
    dups = health.duplicates([a, b])
    assert all(p.key == "duplicate" and p.kind == "" for p in dups)
    assert dups[0].text.endswith("(video: Oasis - Wonderwall (Live); highest confidence: "
                                 "Oasis - Wonderwall (Live) 80)")


def test_undo_run_puts_back_every_chart_the_run_changed(tmp_path):
    a = song(tmp_path, chart=HEAD + [": 0 12 10 To", ": 10 4 12 day"])
    b = song(tmp_path, "A - B", chart=HEAD[:5] + ["#GAP:5 ms"] + GOOD[6:])
    before = {x.chart: open(x.chart, "rb").read() for x in (a, b)}
    backups.make_backup(a.chart, "older")          # newest copy == chart: still backed up
    reason = health.run_reason()
    for x in (a, b):
        for p in health.check_song(x):
            if p.kind == "auto":
                health.fix(p, reason)
    assert all(open(c, "rb").read() != raw for c, raw in before.items())
    done, failed = health.undo_run(reason, [a.folder, b.folder])
    assert sorted(done) == sorted(before) and failed == []
    assert all(open(c, "rb").read() == raw for c, raw in before.items())


def test_recheck_replaces_a_songs_rows_and_keeps_duplicates(tmp_path):
    e = song(tmp_path, chart=HEAD + [": 0 4 1 a"])
    rep = {e.folder: health.check_song(e) + [health.Problem(e.folder, "info", "twice",
                                                            key="duplicate")]}
    health.fix(by_key(rep[e.folder])["noend"])
    health.recheck(rep, [e.folder])
    assert [p.key for p in rep[e.folder]] == ["duplicate"]
    rep[e.folder].pop()
    health.recheck(rep, [e.folder])
    assert rep == {}
