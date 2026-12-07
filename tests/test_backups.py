"""Dated backups of a chart before it is overwritten (backups.py) and the
places that make them: Chart Editor save, header changes, restore."""
import datetime as dt
import os

from ultrastar import backups, library
from ultrastar.chartdoc import ChartDoc

CHART = "#TITLE:T\n#ARTIST:A\n#MP3:a.mp3\n#BPM:300\n#GAP:1000\n: 0 4 10 Hel\n: 4 4 12 lo\nE\n"


def _chart(tmp_path, text=CHART):
    d = tmp_path / "A - T"
    d.mkdir(exist_ok=True)
    p = d / "A - T.txt"
    p.write_text(text, encoding="utf-8")
    return str(p)


def _t(sec):
    return dt.datetime(2026, 11, 29, 12, 0, sec)


def test_backup_copies_into_hidden_folder_with_bak_extension(tmp_path):
    p = _chart(tmp_path)
    b = backups.make_backup(p, "before Generate", now=_t(1))
    assert b and os.path.dirname(b) == os.path.join(os.path.dirname(p), ".backups")
    assert b.endswith(".bak")                     # UltraStar won't list it as a song
    assert open(b, encoding="utf-8").read() == CHART
    [it] = backups.list_backups(p)
    assert it["reason"] == "before Generate" and it["file"] == b
    assert "29 Nov 2026 12:00:01" in backups.describe(it)


def test_no_backup_without_file_or_when_unchanged(tmp_path):
    assert backups.make_backup(str(tmp_path / "none.txt")) is None
    p = _chart(tmp_path)
    assert backups.make_backup(p, now=_t(1))
    assert backups.make_backup(p, now=_t(2)) is None       # same as the newest copy
    open(p, "a", encoding="utf-8").write("\n")
    assert backups.make_backup(p, now=_t(3))
    assert len(backups.list_backups(p)) == 2


def test_only_the_newest_copies_are_kept(tmp_path):
    p = _chart(tmp_path)
    for i in range(5):
        open(p, "w", encoding="utf-8").write(CHART + "x" * i)
        backups.make_backup(p, f"v{i}", keep=3, now=_t(i))
    got = backups.list_backups(p)
    assert [it["reason"] for it in got] == ["v4", "v3", "v2"]
    assert len(os.listdir(backups.backup_dir(p))) == 4          # 3 copies + index


def test_restore_puts_copy_back_and_backs_up_current(tmp_path):
    p = _chart(tmp_path)
    b = backups.make_backup(p, "old", now=_t(1))
    open(p, "w", encoding="utf-8").write(CHART.replace("Hel", "Bye"))
    backups.restore(b, p)
    assert open(p, encoding="utf-8").read() == CHART
    newest = backups.list_backups(p)[0]
    assert "Bye" in open(newest["file"], encoding="utf-8").read()
    assert newest["reason"].startswith("before restoring")


def test_copies_found_without_index(tmp_path):
    p = _chart(tmp_path)
    backups.make_backup(p, now=_t(1))
    os.remove(os.path.join(backups.backup_dir(p), backups.INDEX))
    assert len(backups.list_backups(p)) == 1


def test_editor_save_makes_dated_backup(tmp_path):
    p = _chart(tmp_path)
    doc = ChartDoc(p)
    doc.move([doc.notes[0]["id"]], dbeat=1)
    doc.save()
    [it] = backups.list_backups(p)
    assert it["reason"] == "before saving in the UltraStar File Editor"
    assert open(it["file"], encoding="utf-8").read() == CHART


def test_header_change_makes_backup_but_not_when_nothing_changes(tmp_path):
    p = _chart(tmp_path)
    library.set_header_tag(p, "TITLE", "T")                 # same value: no write
    assert backups.list_backups(p) == []
    library.set_header_tag(p, "YEAR", "1999")
    [it] = backups.list_backups(p)
    assert "#YEAR" not in open(it["file"], encoding="utf-8").read()


def test_failed_backup_raises_and_nothing_is_overwritten(tmp_path, monkeypatch):
    """A backup that can't be made is no longer the same as 'unchanged':
    restore, the editor and header changes leave the chart as it is."""
    import pytest
    p = _chart(tmp_path)
    b = backups.make_backup(p, "old", now=_t(1))
    open(p, "w", encoding="utf-8").write(CHART.replace("Hel", "Bye"))

    def fail(*a, **k):
        raise OSError("no space left")
    monkeypatch.setattr(backups.shutil, "copy2", fail)
    with pytest.raises(backups.BackupFailed):
        backups.make_backup(p, "x")
    with pytest.raises(backups.BackupFailed):
        backups.restore(b, p)
    doc = ChartDoc(p)
    with pytest.raises(OSError):
        doc.save()
    assert "Bye" in open(p, encoding="utf-8").read()


def test_a_chart_changed_to_the_same_size_in_the_same_tick_is_still_backed_up(tmp_path):
    """filecmp remembered "same" by size and time: a chart rewritten with other
    bytes of the same size within one clock tick got no backup (fileio.same_bytes)."""
    from ultrastar import fileio
    p = tmp_path / "A - B.txt"
    p.write_bytes(b"#BPM:300\n: 0 1 1 a\n")
    first = backups.make_backup(str(p), "one")
    st = os.stat(p)
    assert backups.make_backup(str(p), "same") is None     # same as the newest copy
    p.write_bytes(b"#BPM:300\n: 0 1 1 b\n")                 # other bytes, same size...
    os.utime(p, ns=(st.st_atime_ns, st.st_mtime_ns))        # ...and the same time
    assert backups.make_backup(str(p), "two") is not None
    assert fileio.same_bytes(first, first) and not fileio.same_bytes(first, str(p))
    assert not fileio.same_bytes(first, str(tmp_path / "gone"))
