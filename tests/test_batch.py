"""batch.process_item: download -> mp3 + silent mp4 + cover -> generate."""
import os

import pytest

from ultrastar import batch, pipeline
from ultrastar.core import Options


def fake_sources(monkeypatch, calls):
    def download(url, stem, progress, ffmpeg):
        progress("Downloading 50%")
        p = stem + ".mp4"
        open(p, "wb").write(b"video")
        calls.append("download")
        return p, {"vcodec": "avc1", "thumbnail": "thumb"}

    def mp3(video, dst, artist, title, ffmpeg):
        open(dst, "wb").write(b"mp3")
        calls.append("mp3")
        return dst

    def silent(video, dst, vcodec, ffmpeg):
        assert vcodec == "avc1"
        open(dst, "wb").write(b"silent")
        calls.append("silent")
        return dst

    def auto_cover(artist, title, dst, fallback, log):
        open(dst, "wb").write(b"jpg")
        return dst, "iTunes: x"
    monkeypatch.setattr(batch.audio_extract, "find_ffmpeg", lambda: "ffmpeg")
    monkeypatch.setattr(batch.video, "download", download)
    monkeypatch.setattr(batch.audio_extract, "extract_mp3", mp3)
    monkeypatch.setattr(batch.audio_extract, "silent_video", silent)
    monkeypatch.setattr(batch.cover, "auto_cover", auto_cover)


def test_process_item_makes_song_folder_and_generates(tmp_path, monkeypatch):
    calls, logs = [], []
    fake_sources(monkeypatch, calls)
    seen = {}

    def generate(opts, log):
        seen["opts"] = opts
        return os.path.join(opts.out_dir, "Oasis - Wonderwall", "Oasis - Wonderwall.txt")
    monkeypatch.setattr(pipeline, "generate", generate)
    item = {"url": "u", "artist": "Oasis", "title": "Wonderwall", "library": str(tmp_path),
            "key": 3, "generate": True, "opts": Options(mp3="", lyrics="old.txt")}
    res = batch.process_item(item, logs.append)
    folder = tmp_path / "Oasis - Wonderwall"
    assert sorted(os.listdir(folder)) == ["Oasis - Wonderwall.jpg", "Oasis - Wonderwall.mp3",
                                          "Oasis - Wonderwall.mp4"]
    assert res.endswith("Oasis - Wonderwall.txt")
    o = seen["opts"]
    assert o.mp3 == str(folder / "Oasis - Wonderwall.mp3") and o.out_dir == str(tmp_path)
    assert o.lyrics == "" and item["opts"].lyrics == "old.txt"     # a copy was changed
    assert "@status Downloading 50%" in logs and "@status Generating UltraStar file" in logs
    assert not os.path.exists(batch.work_dir(str(tmp_path), 3))
    assert calls == ["download", "mp3", "silent"]


def test_existing_folder_is_skipped_untouched(tmp_path, monkeypatch):
    calls = []
    fake_sources(monkeypatch, calls)
    (tmp_path / "Oasis - Wonderwall").mkdir()
    (tmp_path / "Oasis - Wonderwall" / "keep.txt").write_text("mine")
    res = batch.process_item({"url": "u", "artist": "Oasis", "title": "Wonderwall",
                              "library": str(tmp_path), "generate": True, "opts": None},
                             lambda m: None)
    assert res.startswith(batch.SKIPPED) and calls == []
    assert os.listdir(tmp_path / "Oasis - Wonderwall") == ["keep.txt"]


def test_failed_download_leaves_no_folder(tmp_path, monkeypatch):
    calls = []
    fake_sources(monkeypatch, calls)

    def boom(*a, **k):
        raise RuntimeError("video unavailable")
    monkeypatch.setattr(batch.video, "download", boom)
    try:
        batch.process_item({"url": "u", "artist": "A", "title": "B", "library": str(tmp_path),
                            "key": 1}, lambda m: None)
    except RuntimeError:
        pass
    assert not (tmp_path / "A - B").exists()
    assert not os.path.exists(batch.work_dir(str(tmp_path), 1))


def test_no_generate_returns_folder(tmp_path, monkeypatch):
    fake_sources(monkeypatch, [])
    res = batch.process_item({"url": "u", "artist": "A", "title": "B", "library": str(tmp_path),
                              "generate": False}, lambda m: None)
    assert res == str(tmp_path / "A - B")


def test_year_and_genre_go_into_the_mp3_and_missing_ones_are_looked_up(monkeypatch):
    from ultrastar.sources import songinfo
    asked, wrote = [], []
    monkeypatch.setattr(songinfo, "lookup", lambda a, t, log=None: asked.append(t) or
                        {"year": "1994", "genre": "Rock", "source": "x"})
    monkeypatch.setattr(batch, "read_song", lambda folder: folder)
    monkeypatch.setattr(batch, "set_year_genre",
                        lambda e, y, g: wrote.append((e, y, g)) or {"YEAR": y})
    batch.tag_year_genre("F", "Oasis", "Wonderwall", "1995", "Britpop", lambda m: None)
    assert asked == [] and wrote == [("F", "1995", "Britpop")]
    batch.tag_year_genre("F", "Oasis", "Wonderwall", "1995", "", lambda m: None)
    assert asked == ["Wonderwall"] and wrote[-1] == ("F", "1995", "Rock")


def test_repair_replaces_damaged_music_and_missing_video_and_regenerates(tmp_path,
                                                                         monkeypatch):
    from ultrastar import library
    from ultrastar.sources import ytmatch
    calls, trashed, seen = [], [], {}
    fake_sources(monkeypatch, calls)
    folder = tmp_path / "Annie - Girlfriend"
    folder.mkdir()
    (folder / "old.mp3").write_bytes(b"damaged")
    (folder / "Annie - Girlfriend.txt").write_text(
        "#ARTIST:Annie\n#TITLE:Girlfriend\n#MP3:old.mp3\n#BPM:300\n: 0 1 1 x\nE\n")
    library.set_issue(str(folder), "damaged mp3")
    monkeypatch.setattr(ytmatch, "find", lambda a, t, length=0: {
        "best": {"url": "https://www.youtube.com/watch?v=ok", "title": "Official"}})

    def trash(p):
        trashed.append(os.path.basename(p))
        os.remove(p)
    monkeypatch.setattr(library, "send_to_trash", trash)
    monkeypatch.setattr(batch, "tag_year_genre", lambda *a, **k: {})

    def generate(opts, log):
        seen["opts"] = opts
        return os.path.join(opts.out_dir, "Annie - Girlfriend", "Annie - Girlfriend.txt")
    monkeypatch.setattr(pipeline, "generate", generate)
    item = {"repair": str(folder), "need": ["mp3", "video"], "url": "",
            "library": str(tmp_path), "key": 7, "generate": True, "opts": Options(mp3="")}
    res = batch.process_item(item, lambda m: None)
    assert calls == ["download", "mp3", "silent"] and trashed == ["old.mp3"]
    assert sorted(os.listdir(folder)) == [".backups",       # dated copies (backups.py)
                                          "Annie - Girlfriend.mp3", "Annie - Girlfriend.mp4",
                                          "Annie - Girlfriend.txt", "Annie - Girlfriend.txt.bak"]
    chart = (folder / "Annie - Girlfriend.txt").read_text()
    assert "#MP3:Annie - Girlfriend.mp3" in chart and "#VIDEO:Annie - Girlfriend.mp4" in chart
    # the worker process never writes the settings file: the GUI clears the
    # issue when it sees the repair finish (downloads_tab)
    assert library.issue_of(str(folder)) == "damaged mp3"
    o = seen["opts"]
    assert o.mp3 == str(folder / "Annie - Girlfriend.mp3") and o.out_dir == str(tmp_path)
    assert (o.artist, o.title) == ("Annie", "Girlfriend") and res.endswith(".txt")
    # the chart is replaced where it is (M1), not in a newly named folder
    assert (o.out_folder, o.chart_name) == (str(folder), "Annie - Girlfriend")
    assert not os.path.exists(batch.work_dir(str(tmp_path), 7))


def test_repair_of_the_video_only_keeps_the_chart(tmp_path, monkeypatch):
    calls = []
    fake_sources(monkeypatch, calls)
    monkeypatch.setattr(pipeline, "generate", lambda *a: pytest.fail("music unchanged"))
    folder = tmp_path / "A - B"
    folder.mkdir()
    (folder / "A - B.mp3").write_bytes(b"m")
    res = batch.process_item({"repair": str(folder), "need": ["video"], "url": "u",
                              "library": str(tmp_path), "generate": True,
                              "opts": Options(mp3="")}, lambda m: None)
    assert res == str(folder) and calls == ["download", "silent"]
    assert sorted(os.listdir(folder)) == ["A - B.mp3", "A - B.mp4"]
    from ultrastar import library, videocheck   # Find Better Video scores it later
    assert videocheck.current_source(library.read_song(str(folder)))["url"] == "u"


def test_process_item_passes_year_and_genre_on(tmp_path, monkeypatch):
    calls, seen = [], []
    fake_sources(monkeypatch, calls)
    monkeypatch.setattr(batch, "tag_year_genre",
                        lambda folder, a, t, y="", g="", log=None: seen.append((a, y, g)))
    batch.process_item({"url": "u", "artist": "Oasis", "title": "Wonderwall",
                        "year": "1995", "genre": "Britpop", "library": str(tmp_path),
                        "generate": False, "opts": None}, lambda m: None)
    assert seen == [("Oasis", "1995", "Britpop")]




# ---- does the downloaded song fit its synced lyrics? -----------------------
LRC = "[00:10.00] First line\n[00:20.00] Second line\n[03:20.00] Last line\n[03:40.00]\n"


def _fetch(main, *others):
    return lambda artist, title, length, log: dict(main, others=list(others))


def test_lyrics_fit_the_download():
    logs = []
    got = batch.check_lyrics("x.mp3", "A", "T", logs.append, length=215.0,
                             fetch=_fetch({"synced": LRC, "duration": 214}))
    assert got["ok"] is True and any("lyrics fit the download" in m for m in logs)
    assert batch.lyric_end(LRC) == 200.0                  # the empty end marker is ignored


def test_lyrics_for_a_longer_edit_are_flagged():
    logs = []
    got = batch.check_lyrics("x.mp3", "A", "T", logs.append, length=185.0,
                             fetch=_fetch({"synced": LRC, "duration": 214}))
    assert got["ok"] is False and "214 s version" in got["note"]
    assert any(m.startswith(batch.LYRICS_WARN) for m in logs)


def test_last_line_after_the_end_is_flagged_even_with_matching_duration():
    ok, why = batch.lyrics_fit({"synced": LRC, "duration": 195}, 196.0)
    assert not ok and "last synced line is at 200 s" in why
    assert batch.lyrics_fit({"synced": LRC}, 205.0) == (True, "")


def test_another_version_that_fits_is_reported_not_warned():
    logs = []
    short = "[00:05.00] First line\n[02:50.00] Last line\n"
    got = batch.check_lyrics("x.mp3", "A", "T", logs.append, length=185.0,
                             fetch=_fetch({"synced": LRC, "duration": 214},
                                          {"synced": short, "duration": 184}))
    assert got["ok"] is True and not any(m.startswith(batch.LYRICS_WARN) for m in logs)
    assert any("another one does" in m for m in logs)


def test_nothing_to_check_without_synced_lyrics_or_length():
    plain = lambda a, t, n, log: {"plain": "la la", "synced": None, "others": []}  # noqa: E731
    assert batch.check_lyrics("x.mp3", "A", "T", print, fetch=plain, length=100)["ok"] is None
    assert batch.check_lyrics("x.mp3", "A", "T", print, fetch=lambda *a: None,
                              length=100)["ok"] is None
    assert batch.check_lyrics("x.mp3", "A", "T", print, fetch=plain, length=0)["ok"] is None

    def boom(*a):
        raise OSError("offline")
    assert batch.check_lyrics("x.mp3", "A", "T", print, fetch=boom, length=100)["ok"] is None


def test_new_video_for_the_old_music_gets_its_videogap(tmp_path, monkeypatch):
    from ultrastar import library, videosync
    calls, logs, compared = [], [], []
    fake_sources(monkeypatch, calls)
    monkeypatch.setattr(library, "send_to_trash", lambda p: os.remove(p))
    folder = tmp_path / "A - B"
    folder.mkdir()
    (folder / "A - B.mp3").write_bytes(b"m")
    (folder / "A - B.mp4").write_bytes(b"old video")
    chart = folder / "A - B.txt"
    chart.write_text("#ARTIST:A\n#TITLE:B\n#MP3:A - B.mp3\n#VIDEO:A - B.mp4\n#VIDEOGAP:0\n"
                     "#BPM:300\n: 0 1 1 x\nE\n")

    def offset(music, video, ffmpeg):
        compared.append((os.path.basename(music), open(video, "rb").read()))
        return 1.75, 0.8
    monkeypatch.setattr(videosync, "video_offset", offset)
    item = {"repair": str(folder), "need": ["video"], "url": "https://youtu.be/better",
            "library": str(tmp_path), "generate": True, "opts": Options(mp3="")}
    assert batch.process_item(item, logs.append) == str(folder)
    assert compared == [("A - B.mp3", b"video")]       # the download, with its sound
    text = chart.read_text()
    assert "#VIDEOGAP:1.75" in text and "#VIDEO:A - B.mp4" in text and ": 0 1 1 x" in text
    assert (folder / "A - B.mp4").read_bytes() == b"silent"
    assert any("the music starts 1.75 s into the new video" in m for m in logs)
    # a video whose sound doesn't match: gap 0 and a warning
    monkeypatch.setattr(videosync, "video_offset", lambda m, v, f: (0.0, 0.1))
    batch.process_item(item, logs.append)
    assert "#VIDEOGAP:0\n" in chart.read_text()
    assert any("doesn't clearly match" in m for m in logs)


def test_put_in_place_never_leaves_the_song_without_the_file(tmp_path, monkeypatch):
    from ultrastar import library
    folder = tmp_path / "A - B"
    folder.mkdir()
    old, dst = folder / "old.mp3", folder / "A - B.mp3"
    old.write_bytes(b"old")
    new = tmp_path / "work.mp3"
    # the move to the folder fails: the old file is untouched
    monkeypatch.setattr(batch.shutil, "move", lambda a, b: (_ for _ in ()).throw(OSError("full")))
    with pytest.raises(OSError):
        batch.put_in_place(str(new), str(dst), [str(old)])
    assert old.read_bytes() == b"old" and not dst.exists()
    monkeypatch.undo()
    # no Recycle Bin on the drive: the old file is kept aside, never deleted
    monkeypatch.setattr(library, "send_to_trash",
                        lambda p: (_ for _ in ()).throw(library.NoRecycleBin("no bin")))
    new.write_bytes(b"new")
    logs = []
    batch.put_in_place(str(new), str(dst), [str(old)], logs.append)
    assert dst.read_bytes() == b"new" and (folder / "old.mp3.replaced").read_bytes() == b"old"
    assert any("kept as old.mp3.replaced" in m for m in logs)
    # the last step fails: the old file comes back, the new one is kept beside it
    (folder / "old.mp3.replaced").rename(old)
    dst.unlink()
    new.write_bytes(b"new")
    real = os.replace

    def replace(a, b):
        if a.endswith(".new"):
            raise PermissionError("locked")
        real(a, b)
    monkeypatch.setattr(batch.os, "replace", replace)
    with pytest.raises(PermissionError):
        batch.put_in_place(str(new), str(dst), [str(old)], logs.append)
    assert old.read_bytes() == b"old" and (folder / "A - B.mp3.new").read_bytes() == b"new"


def _age_download(monkeypatch, calls, bad):
    from ultrastar.sources import video
    real = batch.video.download

    def download(url, stem, progress, ffmpeg):
        calls.append(url)
        if url in bad:
            raise video.AgeRestricted()
        return real(url, stem, progress, ffmpeg)
    monkeypatch.setattr(batch.video, "download", download)


def _two_matches(monkeypatch):
    from ultrastar.sources import ytmatch
    cands = [{"url": "https://www.youtube.com/watch?v=age11111111", "title": "Audio",
              "score": 90, "age_restricted": False},
             {"url": "https://www.youtube.com/watch?v=ok222222222", "title": "Official Audio",
              "score": 80, "age_restricted": False},
             {"url": "https://www.youtube.com/watch?v=bad33333333", "title": "x", "score": -5,
              "age_restricted": False}]

    def find(a, t, length=0):
        cs = [dict(c, age_restricted=ytmatch.is_restricted(c)) for c in cands]
        return {"best": next(c for c in cs if not c["age_restricted"]), "candidates": cs}
    monkeypatch.setattr(ytmatch, "find", find)
    return cands


def test_repair_tries_the_next_match_when_the_picked_video_is_age_restricted(tmp_path,
                                                                            monkeypatch):
    from ultrastar.sources import ytmatch
    calls, logs = [], []
    fake_sources(monkeypatch, [])
    cands = _two_matches(monkeypatch)
    _age_download(monkeypatch, calls, {cands[0]["url"]})
    folder = tmp_path / "Nirvana - On a plain"
    folder.mkdir()
    (folder / "Nirvana - On a plain.mp3").write_bytes(b"m")
    monkeypatch.setattr(batch, "video_gap", lambda *a, **k: 0.0)
    batch.process_item({"repair": str(folder), "need": ["video"], "url": "",
                        "library": str(tmp_path)}, logs.append)
    assert calls == [cands[0]["url"], cands[1]["url"]]
    assert any("is age-restricted, trying the next match: Official Audio" in m for m in logs)
    assert ytmatch.is_restricted({"url": cands[0]["url"]})          # remembered
    from ultrastar import library, videocheck
    assert videocheck.current_source(library.read_song(str(folder)))["url"] == cands[1]["url"]


def test_a_hand_picked_age_restricted_video_is_not_swapped(tmp_path, monkeypatch):
    from ultrastar.sources import video
    calls = []
    fake_sources(monkeypatch, [])
    cands = _two_matches(monkeypatch)
    _age_download(monkeypatch, calls, {cands[0]["url"]})
    folder = tmp_path / "A - B"
    folder.mkdir()
    (folder / "A - B.mp3").write_bytes(b"m")
    with pytest.raises(video.AgeRestricted, match="Pick another one"):
        batch.process_item({"repair": str(folder), "need": ["video"], "url": cands[0]["url"],
                            "library": str(tmp_path)}, lambda m: None)
    assert calls == [cands[0]["url"]]


def test_every_match_age_restricted_says_so(tmp_path, monkeypatch):
    from ultrastar.sources import video
    calls = []
    fake_sources(monkeypatch, [])
    cands = _two_matches(monkeypatch)
    _age_download(monkeypatch, calls, {c["url"] for c in cands})
    folder = tmp_path / "A - B"
    folder.mkdir()
    (folder / "A - B.mp3").write_bytes(b"m")
    with pytest.raises(video.AgeRestricted, match="2 best YouTube match"):
        batch.process_item({"repair": str(folder), "need": ["video"], "url": "",
                            "library": str(tmp_path)}, lambda m: None)
    assert calls == [cands[0]["url"], cands[1]["url"]]   # never one scoring below 0


def test_a_music_search_pick_gives_way_to_the_next_match(tmp_path, monkeypatch):
    calls = []
    fake_sources(monkeypatch, [])
    cands = _two_matches(monkeypatch)
    _age_download(monkeypatch, calls, {cands[0]["url"]})
    monkeypatch.setattr(batch, "tag_year_genre", lambda *a, **k: {})
    monkeypatch.setattr(batch, "check_lyrics", lambda *a, **k: None)
    res = batch.process_item({"url": cands[0]["url"], "auto_video": True, "artist": "A",
                              "title": "B", "library": str(tmp_path), "generate": False,
                              "opts": None}, lambda m: None)
    assert calls == [cands[0]["url"], cands[1]["url"]] and res == str(tmp_path / "A - B")
