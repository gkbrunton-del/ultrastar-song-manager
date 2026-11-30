"""Line splitting, golden notes, header tags and the default output folder."""
import os
import sys

import numpy as np

from ultrastar import chart as ch, cli, core, metadata, notes as nt
from ultrastar.core import Note, Options


def line_notes(text, line, t0, pitch=10, dur=0.3, gap=0.05, gaps=None):
    out, t = [], t0
    for i, w in enumerate(text.split()):
        if gaps and i in gaps:
            t += gaps[i]
        out.append(Note(t, t + dur, pitch, (" " if i else "") + w, line))
        t += dur + gap
    return out


# ----------------------------------------------------------- tidy_lines ---
def test_long_line_split_at_pause_and_comma():
    ns = line_notes("one two three four, five six seven eight nine ten eleven twelve",
                    0, 1.0, gaps={4: 0.6})
    n = ch.tidy_lines(ns, max_words=8)
    lines = ch.group_lines(ns)
    assert n == 2 and all(len(ch._words_of(l)) <= 8 for l in lines)
    assert lines[1][0].text == "five"              # split after the comma + pause
    assert not lines[1][0].text.startswith(" ")


def test_adlib_inside_a_line_is_folded_back():
    a = line_notes("you gotta make", 0, 1.0)
    adlib = [Note(2.0, 2.2, 10, "yeah", 0.5)]
    b = line_notes("it happen", 0, 2.3)
    b[0].text = " it"
    ns = a + adlib + b
    assert ch.tidy_lines(ns) == 1
    assert adlib[0].text == " yeah" and {n.line for n in ns} == {0}


def test_short_lines_untouched_and_renumbered():
    ns = line_notes("hello there", 3, 1.0) + line_notes("how are you", 7, 3.0)
    assert ch.tidy_lines(ns) == 2
    assert [n.line for n in ns] == [0, 0, 1, 1, 1]


# ---------------------------------------------------------- mark_golden ---
def song(nlines=40, words=6):
    rng = np.random.default_rng(3)
    notes, t = [], 1.0
    for li in range(nlines):
        txt = "you're my wonderwall now" if li % 8 == 3 else \
            " ".join(f"w{li}x{k}" for k in range(words))
        ln = line_notes(txt, li, t, pitch=int(rng.integers(6, 14)))
        ln[-1].t1 += 0.6 * (li % 5 == 0)           # some held line endings
        notes += ln
        t = ln[-1].t1 + 1.0
    nt.quantize(notes, notes[0].t0, 400)
    return notes


def test_golden_budget_spread_and_phrase_final():
    notes = song()
    k = ch.mark_golden(notes, 0.07, "Wonderwall")
    lines = ch.group_lines(notes)
    gold_lines = [i for i, l in enumerate(lines) if any(n.kind == "*" for n in l)]
    total = sum(n.b1 - n.b0 for n in notes)
    gold = sum(n.b1 - n.b0 for n in notes if n.kind == "*")
    assert k == len(gold_lines) >= 3
    assert 0.04 <= gold / total <= 0.07 * 1.3 + 0.01
    assert all(b - a >= 2 for a, b in zip(gold_lines, gold_lines[1:]))   # not adjacent
    texts = [ch._norm_line(lines[i]) for i in gold_lines]
    assert len(texts) == len(set(texts))                               # chorus once
    assert "youre my wonderwall now" in texts                          # hook line
    for i in gold_lines:                                               # phrase-final run
        kinds = [n.kind for n in lines[i]]
        assert kinds[-1] == "*" and "".join(kinds).rstrip("*").find("*") == -1


def test_golden_reset_and_off():
    notes = song(10)
    for n in notes:
        n.kind = "*"
    ch.mark_golden(notes, 0.0)
    assert all(n.kind == ":" for n in notes)


# ------------------------------------------------------------- headers ---
GOOD = """#TITLE:Champagne Supernova
#ARTIST:Oasis
#EDITION:Rock Band Store 2017
#GENRE:Rock
#YEAR:1995
#MP3:Oasis - Champagne Supernova.mp3
#COVER:Oasis - Champagne Supernova.jpg
#VIDEO:Oasis - Champagne Supernova.mp4
#VIDEOGAP:-2
#START:1,5
#BPM:399,86
#GAP:35191
: 0 5 6 How
E
"""


def test_tags_carried_from_existing_chart(tmp_path):
    out = tmp_path / "Oasis - Champagne Supernova"
    out.mkdir()
    (out / "Oasis - Champagne Supernova Good.txt").write_text(GOOD, encoding="utf-8")
    (out / "Oasis - Champagne Supernova.jpg").write_bytes(b"jpg")
    (out / "other.txt").write_text(GOOD.replace("Champagne Supernova", "Wonderwall")
                                   .replace("Rock Band", "XX"), encoding="utf-8")
    mp3 = out / "Oasis - Champagne Supernova.mp3"
    mp3.write_bytes(b"")
    tags = metadata.collect_tags(str(mp3), str(out), "Oasis - Champagne Supernova",
                           str(out / "Oasis - Champagne Supernova.txt"),
                           "Oasis", "Champagne Supernova", lambda m: None)
    assert tags["EDITION"] == "Rock Band Store 2017" and tags["VIDEOGAP"] == "-2"
    assert tags["COVER"] == "Oasis - Champagne Supernova.jpg"
    assert tags["START"] == "1,5"
    assert "VIDEO" not in tags                       # the .mp4 isn't there


def test_cover_and_video_found_next_to_source_are_copied(tmp_path):
    src = tmp_path / "G" / "Oasis - Wonderwall"
    src.mkdir(parents=True)
    mp3 = src / "Oasis - Wonderwall.mp3"
    mp3.write_bytes(b"")
    (src / "folder.jpg").write_bytes(b"img")
    (src / "Oasis - Wonderwall.avi").write_bytes(b"vid")
    out = tmp_path / "out"
    out.mkdir()
    tags = metadata.collect_tags(str(mp3), str(out), "Oasis - Wonderwall",
                           str(out / "Oasis - Wonderwall.txt"), "Oasis", "Wonderwall",
                           lambda m: None)
    assert tags == {"COVER": "Oasis - Wonderwall.jpg", "VIDEO": "Oasis - Wonderwall.avi",
                    "VIDEOGAP": "0"}
    assert (out / "Oasis - Wonderwall.jpg").read_bytes() == b"img"
    assert (out / "Oasis - Wonderwall.avi").exists()


def test_write_txt_header_order(tmp_path):
    notes = [Note(1.0, 1.3, 5, "la", 0)]
    nt.quantize(notes, 1.0, 300)
    p = tmp_path / "x.txt"
    meta = {"language": "English", "genre": "Britpop", "year": "1995",
            "tags": {"VIDEO": "x.mp4", "COVER": "x.jpg", "EDITION": "SingStar",
                     "GENRE": "ignored", "VIDEOGAP": "0"}}
    ch.write_txt(str(p), Options(mp3="x.mp3", title="T", artist="A"), notes, 300, 1000,
                 "x.mp3", meta)
    keys = [ln[1:].split(":")[0] for ln in p.read_text().splitlines() if ln.startswith("#")]
    assert keys == ["TITLE", "ARTIST", "LANGUAGE", "EDITION", "GENRE", "YEAR", "MP3",
                    "COVER", "VIDEO", "VIDEOGAP", "BPM", "GAP"]
    assert "#GENRE:Britpop" in p.read_text()


# ------------------------------------------------------ default folders ---
def test_default_output_is_ultrastar_songs_next_to_script():
    repo = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))   # e.g. C:\\dev\\ultrastar_song_manager
    assert os.path.samefile(core.ROOT, repo)
    # "UltraStar Songs" in the repo folder, else beside it (C:\dev\UltraStar Songs)
    assert core._SONGS == [os.path.join(core.ROOT, "UltraStar Songs"),
                           os.path.join(os.path.dirname(core.ROOT), "UltraStar Songs")]
    assert core.DEFAULT_OUT in core._SONGS
    existing = [p for p in core._SONGS if os.path.isdir(p)]
    assert core.DEFAULT_OUT == (existing[0] if existing else core._SONGS[1])
    assert Options(mp3="x").out_dir == core.DEFAULT_OUT


def test_cli_default_out(monkeypatch):
    seen = []
    monkeypatch.setattr(cli, "generate", lambda o, log=print: seen.append(o) or "x.txt")
    monkeypatch.setattr(sys, "argv", ["um", "song.mp3", "--golden-fraction", "0.1",
                                         "--max-line-words", "6"])
    cli.main()
    assert seen[0].out_dir == core.DEFAULT_OUT
    assert seen[0].golden_fraction == 0.1 and seen[0].max_line_words == 6


# ------------------------------------------------- artist / title guessing ---
def test_guess_artist_title(tmp_path):
    d = tmp_path / "Oasis - Wonderwall"
    d.mkdir()
    f = d / "Oasis - Wonderwall.mp3"
    f.write_bytes(b"")
    assert metadata.guess_artist_title(str(f), {}) == ("Oasis", "Wonderwall")
    g = d / "track01.mp3"                                    # falls back to the folder
    g.write_bytes(b"")
    assert metadata.guess_artist_title(str(g), {}) == ("Oasis", "Wonderwall")
    tags = {"artist": "Oasis", "title": "Oasis - The masterplan"}  # tags win, cleaned
    assert metadata.guess_artist_title(str(f), tags) == ("Oasis", "The masterplan")
    h = tmp_path / "song.mp3"
    h.write_bytes(b"")
    assert metadata.guess_artist_title(str(h), {}) == ("Unknown", "song")


def _line(texts, line, t0, adlib, kind=":"):
    out = []
    for i, tx in enumerate(texts):
        out.append(Note(t0 + i, t0 + i + 0.8, 5, (" " if i else "") + tx, line,
                        kind=kind, adlib=adlib))
    return out


def test_mark_freestyle_every_word_not_in_the_lyrics():
    # only the official lyrics are scored: ad-lib lines, lone ad-libs and an
    # ad-lib inside a lyric line all become freestyle
    lyric = _line(["Strumming", "my", "pain"], 0, 0.0, False)
    rap = _line(["this", "is", "black", "clef"], 1, 10.0, True)       # Wyclef's intro
    lone = _line(["woohoo!"], 2, 20.0, True)
    sung = _line(["Killing", "me"], 3, 30.0, False)
    yeah = _line(["yeah"], 3, 32.0, True)
    notes = lyric + rap + lone + sung + yeah
    assert ch.mark_freestyle(notes) == 6
    assert all(n.kind == "F" for n in rap + lone + yeah)
    assert all(n.kind == ":" for n in lyric + sung)


def test_build_notes_marks_heard_extras_as_adlibs_but_not_filler():
    times = np.arange(0, 6, 0.01)
    midi = np.full(len(times), 60.0)
    voiced = np.ones(len(times), dtype=bool)
    from ultrastar.core import Word
    words = [Word("Hi", 0.5, 1.0, line=0), Word("yeah", 2.0, 2.5, line=0.5, extra=True),
             Word("nah", 4.0, 4.5, line=1, extra=True, fill=True)]
    notes = nt.build_notes(words, times, midi, voiced, "en", 0)
    assert [n.adlib for n in notes] == [False, True, False]


def test_golden_notes_skip_freestyle():
    notes = []
    for li in range(12):
        notes += _line(["la", "la", "la"], li, li * 4.0, li % 2 == 1)
    for k, n in enumerate(notes):
        n.b0, n.b1 = 4 * k, 4 * k + 3
    ch.mark_freestyle(notes)
    ch.mark_golden(notes, target=0.3)
    assert not any(n.kind == "*" for n in notes if n.adlib)
    assert all(n.kind == "F" for n in notes if n.adlib)


# ---- chorus -> #PREVIEWSTART / #MEDLEY tags -------------------------------
def _lines(texts, beats=100, gap=8):
    out, b = [], 0
    for t in texts:
        out.append((t, b, b + beats))
        b += beats + gap
    return out


def test_find_chorus_picks_the_block_sung_most_often():
    v = ["verse one a", "verse one b"]
    c = ["this is the chorus", "sing it loud"]
    lines = _lines(v + c + ["verse two a", "verse two b"] + c + ["bridge"] + c)
    i, k, seen = ch.find_chorus(lines, beat_s=15 / 300)
    assert (i, k, seen) == (2, 2, 3)


def test_find_chorus_none_without_repeats_and_preview_falls_back():
    lines = _lines([f"line {n}" for n in range(12)])
    assert ch.find_chorus(lines, 15 / 300) is None
    tags = ch.preview_medley(lines, 300, 1000)
    assert "MEDLEYSTARTBEAT" not in tags
    first_quarter = next(b for _, b, _ in lines if b >= lines[-1][2] / 4)
    assert float(tags["PREVIEWSTART"]) == round(1.0 + first_quarter * 0.05 - 0.5, 3)


def test_preview_medley_tags_for_the_first_chorus():
    c = ["Hook line here!", "and again, here"]
    lines = _lines(["a b c", "d e f"] + c + ["g h", "i j"] + c)
    tags = ch.preview_medley(lines, 300, 2000)
    assert tags["MEDLEYSTARTBEAT"] == str(lines[2][1])
    assert tags["MEDLEYENDBEAT"] == str(lines[3][2])
    assert float(tags["PREVIEWSTART"]) == round(2.0 + lines[2][1] * 0.05 - 0.5, 3)
    assert ch.preview_medley([], 300, 0) == {}


# ---- duets ------------------------------------------------------------------
def _duet_notes(pitches):
    """One 2-note line per entry, 1 s apart, at that pitch."""
    notes = []
    for li, p in enumerate(pitches):
        t = 1.0 + li * 2.0
        notes += [Note(t, t + 0.4, p, "la", li), Note(t + 0.5, t + 0.9, p + 1, " di", li)]
    return notes


def test_assign_singers_splits_two_voices_first_singer_is_one():
    pitches = [17, 5, 4, 17, 18, 6, 5, 16]          # high voice starts
    notes = _duet_notes(pitches)
    assert ch.assign_singers(notes) == (4, 4)
    by_line = {n.line: n.singer for n in notes}
    assert [by_line[i] for i in range(8)] == [1, 2, 2, 1, 1, 2, 2, 1]


def test_assign_singers_leaves_a_solo_singer_alone():
    assert ch.assign_singers(_duet_notes([5, 6, 7, 8, 9, 10, 9, 8])) is None   # one range
    assert ch.assign_singers(_duet_notes([5, 17, 5])) is None                  # too few lines
    assert ch.assign_singers(_duet_notes([5, 5, 5, 5, 5, 5, 5, 17])) is None   # one odd line
    assert all(n.singer == 0 for n in _duet_notes([5]))


def test_duet_chart_written_in_sections_and_read_back(tmp_path):
    from ultrastar.chartdoc import ChartDoc
    notes = _duet_notes([5, 17, 4, 18, 5, 17])
    ch.tidy_lines(notes)
    nt.quantize(notes, 1.0, 300)
    ch.assign_singers(notes)
    p = tmp_path / "d.txt"
    meta = {"tags": {"MEDLEYSTARTBEAT": "10", "MEDLEYENDBEAT": "90"}}
    ch.write_txt(str(p), Options(mp3="x.mp3", title="T", artist="A"), notes, 300, 1000,
                 "x.mp3", meta)
    text = p.read_text()
    lines = text.splitlines()
    assert "#P1:Singer 1" in lines and "#P2:Singer 2" in lines and "MEDLEY" not in text
    assert lines.index("P1") < lines.index("P2") and lines[-1] == "E"
    got = ch.load_ultrastar(str(p))
    assert len(got["lines"]) == 6
    assert [l[0] for l in got["lines"]] == sorted(l[0] for l in got["lines"])
    assert {n["singer"] for n in got["notes"]} == {1, 2}
    doc = ChartDoc(str(p))
    assert doc.duet and not doc.read_only and len(doc.song()["lines"]) == 6
    assert doc.lines_out() == lines                 # editor writes it back unchanged


def test_solo_chart_ignores_carried_singer_names(tmp_path):
    notes = [Note(1.0, 1.3, 5, "la", 0)]
    nt.quantize(notes, 1.0, 300)
    p = tmp_path / "x.txt"
    ch.write_txt(str(p), Options(mp3="x.mp3", title="T", artist="A"), notes, 300, 1000,
                 "x.mp3", {"tags": {"P1": "Elton"}})
    assert "P1" not in p.read_text()
