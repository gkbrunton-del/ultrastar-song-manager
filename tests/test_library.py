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
    (tmp_path / "Playlists").mkdir()                    # so is UltraStar's playlists folder
    (tmp_path / "Playlists" / "Rock.upl").write_text("#Name: Rock\n", encoding="utf-8")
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


def test_rename_keeps_every_chart_tag_backup_and_snapshot_consistent(tmp_path):
    """Every chart in the folder gets the new Artist/Title and file names
    (#AUDIO/#VOCALS too), backups and the generation snapshot follow the
    chart, the MP3's own tags change and a known issue follows the folder."""
    import json

    import pytest

    from ultrastar import backups, feedback
    name = "Oasis - Wonderwall"
    d = make_song(tmp_path, name, chart=CHART + [])
    chart = d / f"{name}.txt"
    backups.make_backup(str(chart), "before Generate")
    chart.write_text("\n".join(CHART[:3] + [
        f"#AUDIO:{name}.mp3", f"#VOCALS:{name} [VOC].mp3", "#VIDEO:clip.avi"] + CHART[3:]) + "\n",
        encoding="utf-8")
    (d / f"{name} Good.txt").write_text("\n".join(CHART) + "\n", encoding="utf-8")
    (d / f"{name}.txt.orig").write_text("\n".join(CHART) + "\n", encoding="utf-8")
    (d / "fetched_lyrics.txt").write_text("Today is gonna be the day\n", encoding="utf-8")
    snap, meta = feedback.snapshot_paths(str(chart))
    os.makedirs(os.path.dirname(snap))
    open(snap, "w").write("x")
    json.dump({"chart": f"{name}.txt"}, open(meta, "w"))
    library.set_issue(str(d), "damaged mp3")
    mutagen = pytest.importorskip("mutagen")
    # a taggable mp3: 20 silent MPEG-1 Layer III frames (128 kbit/s, 44.1 kHz)
    (d / f"{name}.mp3").write_bytes((b"\xff\xfb\x90\x64" + b"\0" * 413) * 20)

    problems = []
    new = library.rename_song(str(d), "Oasis", "Wonderwall (Live)", problems)
    nn = "Oasis - Wonderwall (Live)"
    for fn in (f"{nn}.txt", f"{nn} Good.txt", f"{nn}.txt.orig"):
        text = open(os.path.join(new, fn), encoding="utf-8").read()
        assert "#TITLE:Wonderwall (Live)" in text and "#ARTIST:Oasis" in text, fn
        assert f"#MP3:{nn}.mp3" in text and f"#COVER:{nn}.jpg" in text, fn
    text = open(os.path.join(new, f"{nn}.txt"), encoding="utf-8").read()
    assert f"#AUDIO:{nn}.mp3" in text and f"#VOCALS:{nn} [VOC].mp3" in text
    assert "#VIDEO:clip.avi" in text                    # not named after the song: kept
    assert open(os.path.join(new, "fetched_lyrics.txt")).read().startswith("Today")
    assert not any(fn.startswith(name) and not fn.startswith(nn) for fn in os.listdir(new))
    # Backups... still lists the chart's copies, the rename's own one first
    made = backups.list_backups(os.path.join(new, f"{nn}.txt"))
    assert [b["reason"] for b in made] == ["before Rename", "before Generate"]
    snap2, meta2 = feedback.snapshot_paths(os.path.join(new, f"{nn}.txt"))
    assert os.path.isfile(snap2) and json.load(open(meta2))["chart"] == f"{nn}.txt"
    tags = mutagen.File(os.path.join(new, f"{nn}.mp3"), easy=True)
    assert (tags["artist"], tags["title"]) == (["Oasis"], ["Wonderwall (Live)"])
    assert library.issue_of(new) == "damaged mp3" and library.issue_of(str(d)) == ""
    assert problems == []


def test_rename_goes_on_when_the_mp3_cannot_be_tagged(tmp_path):
    d = make_song(tmp_path, "A - B")                    # its "mp3" is 1 byte
    problems = []
    new = library.rename_song(str(d), "A", "C", problems)
    assert os.path.isfile(os.path.join(new, "A - C.mp3"))
    # tags are written after the rename (H4: files first), so the new name
    assert len(problems) == 1 and "A - C.mp3" in problems[0]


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


# ---- data safety (desk check v1.1.0: H1, H3, H4, M4) ----------------------
def _snapshot(folder):
    """{relative path: bytes} of every file under folder."""
    out = {}
    for dp, _dn, fns in os.walk(folder):
        for fn in fns:
            p = os.path.join(dp, fn)
            out[os.path.relpath(p, folder)] = open(p, "rb").read()
    return out


def test_rename_that_fails_half_way_puts_everything_back(tmp_path, monkeypatch):
    """The folder can't be renamed (Explorer has it open): the files already
    renamed get their old names back and no chart was rewritten."""
    from ultrastar import backups
    d = make_song(tmp_path, "Oasis - Wonderwall")
    backups.make_backup(str(d / "Oasis - Wonderwall.txt"), "before Generate")
    (d / "Oasis - Wonderwall.txt").write_text("\n".join(CHART + ["#x"]) + "\n")
    before = _snapshot(d)
    real = os.rename

    def rename(a, b):
        if os.path.normcase(os.path.normpath(a)) == os.path.normcase(str(d)):
            raise PermissionError(32, "in use")
        real(a, b)
    monkeypatch.setattr(os, "rename", rename)
    with __import__("pytest").raises(OSError, match="left as it was"):
        library.rename_song(str(d), "Oasis", "Champagne Supernova")
    assert _snapshot(d) == before
    assert not (tmp_path / "Oasis - Champagne Supernova").exists()


def test_rename_whose_chart_write_fails_undoes_the_renames(tmp_path, monkeypatch):
    d = make_song(tmp_path, "A - B")
    before = _snapshot(d)

    def boom(path, data, retries=10):
        raise OSError("disk gone")
    monkeypatch.setattr(library, "atomic_write", boom)
    with __import__("pytest").raises(OSError, match="left as it was"):
        library.rename_song(str(d), "A", "C")
    assert d.exists() and not (tmp_path / "A - C").exists()
    snap = _snapshot(d)
    assert {k: v for k, v in snap.items() if not k.startswith(".backups")} == before


def test_rename_checks_first_and_changes_nothing_when_a_file_is_in_use(tmp_path,
                                                                      monkeypatch):
    d = make_song(tmp_path, "A - B")
    before = _snapshot(d)

    def locked(p):
        if p.endswith(".mp3"):
            raise PermissionError("A - B.mp3 is in use")
    monkeypatch.setattr(library, "check_writable", locked)
    with __import__("pytest").raises(PermissionError):
        library.rename_song(str(d), "A", "C")
    assert _snapshot(d) == before


def test_header_change_is_not_written_when_the_backup_fails(tmp_path, monkeypatch):
    from ultrastar import backups
    d = make_song(tmp_path, "A - B")
    chart = d / "A - B.txt"
    before = chart.read_bytes()

    def fail(*a, **k):
        raise OSError("no space")
    monkeypatch.setattr(backups.shutil, "copy2", fail)
    with __import__("pytest").raises(backups.BackupFailed):
        library.set_header_tag(str(chart), "YEAR", "2001")
    assert chart.read_bytes() == before


def test_header_change_is_written_in_one_step(tmp_path, monkeypatch):
    """A write that dies part-way leaves the old chart, not a cut-off one."""
    from ultrastar import fileio
    d = make_song(tmp_path, "A - B")
    chart = d / "A - B.txt"
    before = chart.read_bytes()

    def dies(src, dst):
        raise OSError("drive gone")
    monkeypatch.setattr(fileio.os, "replace", dies)
    with __import__("pytest").raises(OSError):
        library.set_header_tag(str(chart), "YEAR", "2001")
    assert chart.read_bytes() == before
    assert [f for f in os.listdir(d) if f.endswith(".tmp")] == []


def test_no_recycle_bin_means_nothing_is_deleted(tmp_path, monkeypatch):
    import pytest
    if os.name != "nt":
        pytest.skip("Windows Recycle Bin")
    f = tmp_path / "keep.txt"
    f.write_text("x")
    monkeypatch.setattr(library, "has_recycle_bin", lambda p: False)
    with pytest.raises(library.NoRecycleBin):
        library.send_to_trash(str(f))
    assert f.exists()
    # Windows is asked to warn before deleting anything the bin can't take
    assert library.TRASH_FLAGS & library.FOF_WANTNUKEWARNING
    assert isinstance(library.has_recycle_bin(str(tmp_path)), bool)


def test_settings_survive_a_broken_or_locked_file(tmp_path, monkeypatch):
    p = tmp_path / "s.json"
    monkeypatch.setattr(settings, "SETTINGS", str(p))
    monkeypatch.setattr(theme, "SETTINGS", str(p))
    settings.put("library", "C:/songs")
    settings.put("issues", {"x": "damaged mp3"})
    theme.save_mode("light")
    # the file can't be read for now (another process has it): no write at all
    real_open = open

    def locked(path, *a, **k):
        if os.path.normcase(str(path)) == os.path.normcase(str(p)):
            raise PermissionError(13, "locked")
        return real_open(path, *a, **k)
    monkeypatch.setattr("builtins.open", locked)
    assert settings.put("lastfm_key", "k") is False
    monkeypatch.setattr("builtins.open", real_open)
    assert settings.get("library") == "C:/songs" and settings.get("lastfm_key") is None
    # a broken file (half written by an old version) is kept aside, never wiped
    p.write_text('{"library": "C:/so')
    assert settings.put("lastfm_key", "k") is True
    assert (tmp_path / "s.json.broken").read_text().startswith('{"library"')
    assert settings.get("library") == "C:/songs" and settings.get("lastfm_key") == "k"
    assert settings.get("issues") == {"x": "damaged mp3"} and theme.load_mode() == "light"
    assert [f for f in os.listdir(tmp_path) if f.endswith(".tmp")] == []


# ---- desk check v1.1.0: L1, L2, D3 -------------------------------------------
def test_mp3_tags_are_written_through_a_copy(tmp_path, monkeypatch):
    """A tag write that fails part-way leaves the mp3 as it was (L1)."""
    import pytest
    mutagen = pytest.importorskip("mutagen")
    p = tmp_path / "A - B.mp3"
    data = (b"\xff\xfb\x90\x64" + b"\0" * 413) * 20
    p.write_bytes(data)

    def dies(f):
        f["artist"] = "X"
        raise OSError("drive gone")
    with pytest.raises(OSError):
        library.save_tags(str(p), dies)
    assert p.read_bytes() == data and os.listdir(tmp_path) == ["A - B.mp3"]
    library._tag_audio(str(p), "Oasis", "Wonderwall")
    tags = mutagen.File(str(p), easy=True)
    assert (tags["artist"], tags["title"]) == (["Oasis"], ["Wonderwall"])
    assert os.listdir(tmp_path) == ["A - B.mp3"]


def test_cp1252_bytes_with_no_meaning_survive_a_header_change(tmp_path):
    """0x81/0x8D/0x8F/0x90/0x9D used to become '?' when the header was
    rewritten (L2): now the chart comes back byte for byte."""
    p = tmp_path / "c.txt"
    raw = b"#TITLE:Caf\xe9 \x81\x9d\n#ARTIST:A\n#BPM:300\n: 0 1 1 \x8f\xe9\nE\n"
    p.write_bytes(raw)
    library.set_header_tag(str(p), "YEAR", "2001")
    assert p.read_bytes() == raw.replace(b"#BPM:300\n", b"#BPM:300\n#YEAR:2001\n")


def test_video_sizes_are_measured_after_the_scan_and_kept(tmp_path, monkeypatch):
    from ultrastar.sources import audio_extract
    make_song(tmp_path, "Oasis - Wonderwall")                       # has a video (.avi)
    make_song(tmp_path, "Blur - Song 2", files=("mp3",))
    probed = []
    monkeypatch.setattr(audio_extract, "probe_video",
                        lambda p: probed.append(os.path.basename(p)) or (720, 200.0))
    es = library.scan(str(tmp_path), tags=False)
    assert probed == [] and [(e.res, e.res_pending) for e in es] == [(0, False), (0, True)]
    seen = []
    assert [e.name for e in library.fill_res(es, lambda i, n: seen.append((i, n)))] == \
        ["Oasis - Wonderwall"]
    assert probed == ["Oasis - Wonderwall.avi"] and seen == [(1, 1)]
    assert (es[1].res, es[1].res_pending) == (720, False)
    monkeypatch.setitem(library._disk, "loaded", False)              # next start: from disk
    library._cache.clear()
    again = library.scan(str(tmp_path), tags=False)
    assert again[1].res == 720 and not again[1].res_pending and len(probed) == 1


def test_a_scan_cache_from_before_video_sizes_measures_them(tmp_path, monkeypatch):
    import json
    make_song(tmp_path, "Oasis - Wonderwall")
    library.scan(str(tmp_path), tags=False)
    path = library._scan_cache_path()
    data = json.load(open(path, encoding="utf-8"))
    for v in data["songs"].values():                # as an older version wrote it
        del v[2]["res"], v[2]["res_pending"]
    json.dump(data, open(path, "w", encoding="utf-8"))
    library._cache.clear()
    monkeypatch.setitem(library._disk, "loaded", False)
    e = library.scan(str(tmp_path), tags=False)[0]
    assert e.res_pending and e.res == 0
