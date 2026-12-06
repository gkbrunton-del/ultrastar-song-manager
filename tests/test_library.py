"""Song library: scanning song folders, rename, header tags, settings."""
import os

from ultrastar import library, settings, theme

CHART = ["#TITLE:Wonderwall", "#ARTIST:Oasis", "#MP3:Oasis - Wonderwall.mp3",
         "#COVER:Oasis - Wonderwall.jpg", "#YEAR:1995", "#BPM:300", "#GAP:1000",
         ": 0 8 10 To", "E"]


def make_song(root, name, files=("mp3", "jpg", "avi"), chart=CHART):
    d = root / name
    d.mkdir()
    for ext in files:
        (d / f"{name}.{ext}").write_bytes(b"x")
    if chart is not None:
        (d / f"{name}.txt").write_text("\n".join(chart) + "\n", encoding="utf-8")
    return d


def test_scan_reports_what_each_folder_has(tmp_path):
    make_song(tmp_path, "Oasis - Wonderwall")
    make_song(tmp_path, "Blur - Song 2", files=("mp3",), chart=None)
    (tmp_path / ".cache").mkdir()                       # hidden folders are ignored
    rows = library.scan(str(tmp_path))
    assert [r.name for r in rows] == ["Blur - Song 2", "Oasis - Wonderwall"]
    blur, oasis = rows
    assert (oasis.artist, oasis.title, oasis.year) == ("Oasis", "Wonderwall", "1995")
    assert oasis.chart and oasis.mp3 and oasis.cover and oasis.video
    assert oasis.missing == []
    assert (blur.artist, blur.title) == ("Blur", "Song 2")    # from the folder name
    assert blur.missing == ["cover", "video", "chart"]


def test_scan_ignores_lyrics_orig_and_background(tmp_path):
    d = make_song(tmp_path, "A - B", files=("mp3",), chart=None)
    (d / "fetched_lyrics.txt").write_text("la la\n")
    (d / "A - B.orig.txt").write_text("\n".join(CHART) + "\n")
    (d / "A - B [BG].jpg").write_bytes(b"x")
    e = library.read_song(str(d))
    assert e.chart == "" and e.cover == ""


def test_set_header_tag_adds_after_mp3_and_keeps_notes(tmp_path):
    d = make_song(tmp_path, "Oasis - Wonderwall", chart=[l for l in CHART if "COVER" not in l])
    chart = str(d / "Oasis - Wonderwall.txt")
    library.set_header_tag(chart, "COVER", "x.jpg")
    lines = open(chart, encoding="utf-8").read().splitlines()
    assert lines[3] == "#COVER:x.jpg" and lines[-2:] == [": 0 8 10 To", "E"]
    library.set_header_tag(chart, "cover", "y.jpg")
    assert open(chart, encoding="utf-8").read().count("#COVER:") == 1


def test_rename_song_renames_folder_files_and_header(tmp_path):
    d = make_song(tmp_path, "Oasis - Wonderwall")
    (d / "Oasis - Wonderwall.txt.orig").write_text("x")
    (d / "Oasis - Wonderwall [BG].jpg").write_bytes(b"x")
    (d / "fetched_lyrics.txt").write_text("x")
    new = library.rename_song(str(d), "Oasis", "Wonderwall (Remastered)")
    assert os.path.basename(new) == "Oasis - Wonderwall (Remastered)"
    assert not d.exists()
    names = sorted(os.listdir(new))
    assert "Oasis - Wonderwall (Remastered).mp3" in names
    assert "Oasis - Wonderwall (Remastered) [BG].jpg" in names
    assert "Oasis - Wonderwall (Remastered).txt.orig" in names
    assert "fetched_lyrics.txt" in names
    e = library.read_song(new)
    assert e.title == "Wonderwall (Remastered)" and e.cover and e.mp3
    hdr = open(e.chart, encoding="utf-8").read()
    assert "#MP3:Oasis - Wonderwall (Remastered).mp3" in hdr


def test_rename_refuses_existing_song(tmp_path):
    d = make_song(tmp_path, "A - B")
    make_song(tmp_path, "A - C")
    try:
        library.rename_song(str(d), "A", "C")
    except FileExistsError:
        pass
    else:
        raise AssertionError("should refuse")
    assert d.exists()


def test_cp1252_chart_keeps_its_encoding(tmp_path):
    d = tmp_path / "A - Caf\u00e9"
    d.mkdir()
    p = d / "A - Caf\u00e9.txt"
    p.write_bytes("#TITLE:Caf\u00e9\n#ARTIST:A\n#BPM:300\n: 0 1 1 \u00e9\nE\n".encode("cp1252"))
    library.set_header_tag(str(p), "YEAR", "2001")
    assert "\u00e9".encode("cp1252") in p.read_bytes()


def test_song_name_matches_pipeline_rule():
    assert library.song_name(" AC/DC ", "What?") == "AC_DC - What_"


def test_settings_round_trip(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "SETTINGS", str(tmp_path / "s.json"))
    monkeypatch.setattr(theme, "SETTINGS", str(tmp_path / "s.json"))
    assert settings.get("library") is None
    settings.put("library", "C:/songs")
    theme.save_mode("light")
    assert settings.get("library") == "C:/songs" and theme.load_mode() == "light"


def test_add_preview_medley_writes_missing_tags_only(tmp_path):
    notes = []
    for rep in range(3):                     # verse, chorus (2 lines) x3
        base = rep * 400
        notes += [f": {base} 40 5 verse{rep}", f"- {base + 45}",
                  f": {base + 50} 80 7 Chorus", ": %d 40 7  line" % (base + 130),
                  f"- {base + 175}", f": {base + 180} 120 9 Second", f"- {base + 390}"]
    chart = ["#TITLE:T", "#ARTIST:A", "#MP3:a.mp3", "#BPM:300", "#GAP:1000"] + notes[:-1] + ["E"]
    d = make_song(tmp_path, "A - T", files=("mp3",), chart=chart)
    p = str(d / "A - T.txt")
    got = library.add_preview_medley(p)
    assert got["MEDLEYSTARTBEAT"] == "50" and got["MEDLEYENDBEAT"] == "300"
    text = open(p, encoding="utf-8").read()
    assert "#PREVIEWSTART:" in text and ": 0 40 5 verse0" in text
    assert library.add_preview_medley(p) == {}          # already there: kept


def test_scan_reads_the_confidence_the_generator_left(tmp_path):
    import json

    from ultrastar import feedback
    d = make_song(tmp_path, "Oasis - Wonderwall")
    chart = str(d / "Oasis - Wonderwall.txt")
    assert library.read_song(str(d)).confidence is None        # not generated here
    _, meta_p = feedback.snapshot_paths(chart)
    os.makedirs(os.path.dirname(meta_p))
    c = {"score": 61, "level": "low", "reasons": ["pitch heard on only 70% of the notes"]}
    with open(meta_p, "w", encoding="utf-8") as f:
        json.dump({"info": {"confidence": c}}, f)
    os.utime(chart, (1, 1))                     # older than the snapshot: not edited
    e = library.read_song(str(d))
    assert e.confidence == 61 and "70% of the notes" in e.confidence_note
    assert "edited since" not in e.confidence_note


def test_rescan_reads_only_changed_folders_and_sees_every_change(tmp_path, monkeypatch):
    make_song(tmp_path, "Oasis - Wonderwall")
    make_song(tmp_path, "Blur - Song 2", files=("mp3",), chart=None)
    first = library.scan(str(tmp_path))
    reads = []
    real = library._read_song
    monkeypatch.setattr(library, "_read_song",
                        lambda folder, *a, **k: reads.append(os.path.basename(folder))
                        or real(folder, *a, **k))
    assert library.scan(str(tmp_path)) == first and reads == []    # nothing changed
    chart = tmp_path / "Oasis - Wonderwall" / "Oasis - Wonderwall.txt"
    chart.write_text("\n".join(CHART).replace("1995", "1994") + "\n", encoding="utf-8")
    (tmp_path / "Blur - Song 2" / "Blur - Song 2.jpg").write_bytes(b"x")
    again = {e.name: e for e in library.scan(str(tmp_path))}
    assert sorted(reads) == ["Blur - Song 2", "Oasis - Wonderwall"]
    assert again["Oasis - Wonderwall"].year == "1994"
    assert again["Blur - Song 2"].cover
    library.set_issue(str(tmp_path / "Blur - Song 2"), "damaged mp3")
    reads.clear()
    again = {e.name: e for e in library.scan(str(tmp_path))}
    assert reads == [] and again["Blur - Song 2"].issue == "damaged mp3"   # issues: always fresh
    again["Blur - Song 2"].title = "changed by a caller"
    assert library.scan(str(tmp_path))[0].title == "Song 2"         # callers get copies


def test_rescan_sees_a_new_confidence_snapshot(tmp_path):
    import json

    from ultrastar import feedback
    d = make_song(tmp_path, "Oasis - Wonderwall")
    chart = str(d / "Oasis - Wonderwall.txt")
    assert library.scan(str(tmp_path))[0].confidence is None
    _, meta_p = feedback.snapshot_paths(chart)
    os.makedirs(os.path.dirname(meta_p))
    with open(meta_p, "w", encoding="utf-8") as f:
        json.dump({"info": {"confidence": {"score": 61, "level": "low", "reasons": []}}}, f)
    assert library.scan(str(tmp_path))[0].confidence == 61
    with open(meta_p, "w", encoding="utf-8") as f:        # rewritten in place
        json.dump({"info": {"confidence": {"score": 75, "level": "medium", "reasons": []}}}, f)
    os.utime(meta_p, ns=(os.stat(meta_p).st_atime_ns, os.stat(meta_p).st_mtime_ns + 10**9))
    assert library.scan(str(tmp_path))[0].confidence == 75


def test_scan_cache_is_kept_on_disk_for_the_next_start(tmp_path, monkeypatch):
    for i in range(30):
        make_song(tmp_path, f"Artist {i:02d} - Song")
    seen = []
    first = library.scan(str(tmp_path), lambda i, n: seen.append((i, n)))
    assert [e.name for e in first] == sorted(e.name for e in first)        # name order
    assert seen[0] == (0, 30) and seen[-1] == (30, 30)
    assert os.path.isfile(library._scan_cache_path())
    # a new run: empty memory, the file on disk is used and nothing is opened again
    monkeypatch.setattr(library, "_cache", {})
    monkeypatch.setitem(library._disk, "loaded", False)
    reads = []
    real = library._read_song
    monkeypatch.setattr(library, "_read_song",
                        lambda folder, *a, **k: reads.append(folder) or real(folder, *a, **k))
    assert library.scan(str(tmp_path)) == first and reads == []
    (tmp_path / "Artist 05 - Song" / "Artist 05 - Song.jpg").unlink()    # changed: read again
    again = library.scan(str(tmp_path))
    assert [os.path.basename(r) for r in reads] == ["Artist 05 - Song"]
    assert not again[5].cover


def test_damaged_scan_cache_file_is_ignored(tmp_path, monkeypatch):
    make_song(tmp_path, "Oasis - Wonderwall")
    os.makedirs(os.path.dirname(library._scan_cache_path()), exist_ok=True)
    with open(library._scan_cache_path(), "w", encoding="utf-8") as f:
        f.write('{"version": 1, "songs": {"x": [1, 2]}')
    monkeypatch.setattr(library, "_cache", {})
    monkeypatch.setitem(library._disk, "loaded", False)
    assert library.scan(str(tmp_path))[0].title == "Wonderwall"


def test_quick_scan_leaves_the_mp3s_closed_and_fill_tags_finishes_it(tmp_path, monkeypatch):
    no_year = [l for l in CHART if not l.startswith("#YEAR")]
    make_song(tmp_path, "Oasis - Wonderwall", chart=no_year)             # needs the mp3 tags
    make_song(tmp_path, "Blur - Song 2", chart=no_year[:2] + ["#YEAR:1997", "#GENRE:Rock"]
              + no_year[2:])                                                # doesn't
    opened = []
    monkeypatch.setattr(library, "read_tags", lambda p: opened.append(os.path.basename(p))
                        or {"year": "1995", "genre": "Britpop"})
    quick = library.scan(str(tmp_path), tags=False)
    assert opened == []
    assert [(e.name, e.year, e.tags_pending) for e in quick] == [
        ("Blur - Song 2", "1997", False), ("Oasis - Wonderwall", "", True)]
    seen = []
    assert [e.name for e in library.fill_tags(quick, lambda i, n: seen.append((i, n)))] == \
        ["Oasis - Wonderwall"]
    assert opened == ["Oasis - Wonderwall.mp3"] and seen == [(1, 1)]
    assert (quick[1].year, quick[1].genre, quick[1].tags_pending) == ("1995", "Britpop", False)
    library._cache.clear()
    assert library.scan(str(tmp_path)) == quick                     # same as a full read
    opened.clear()
    monkeypatch.setitem(library._disk, "loaded", False)              # next start: from disk,
    again = library.scan(str(tmp_path), tags=False)                  # tags already there
    assert opened == [] and again[1].year == "1995" and not again[1].tags_pending


def test_date_added_is_when_the_song_folder_was_made(tmp_path, monkeypatch):
    import time
    d = make_song(tmp_path, "Oasis - Wonderwall")
    e = library.read_song(str(d))
    assert abs(e.added - time.time()) < 120 and e.added == library.date_added(str(d))
    assert library.date_added(str(tmp_path / "gone")) == 0.0
    # the files' own times don't count (yt-dlp dates a download by its upload day)
    os.utime(d / "Oasis - Wonderwall.mp3", (1, 1))
    assert library.date_added(str(d)) == e.added
    # a scan cache from before dates were kept fills them in without a re-read
    library.scan(str(tmp_path))
    for _sig, entry, _meta in library._cache.values():
        entry.added = 0.0
    reads = []
    real = library._read_song
    monkeypatch.setattr(library, "_read_song",
                        lambda folder, *a, **k: reads.append(folder) or real(folder, *a, **k))
    assert library.scan(str(tmp_path))[0].added == e.added and reads == []
