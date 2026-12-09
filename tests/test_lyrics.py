"""Handoff section 8, items 1-3: LRC parsing and lyric alignment."""
import re

import numpy as np
import pytest

from ultrastar import align, audio, lyrics
from ultrastar.core import HOP_S, Word


# ---------------------------------------------------------- 1. LRC parsing ---
LRC = """[ar:Some Artist]
[ti:Some Title]
[length:03:20]
[offset:+0]
[00:10.00][00:50.50]Chorus line here
[00:15.20]<00:15.20>Enhanced <00:15.80>word <00:16.40>tags
[00:20.00]
[00:30:25]Colon style hundredths
[01:02]No fraction
"""


def test_parse_lrc_timestamps_headers_and_tags():
    e = lyrics.parse_lrc(LRC)
    assert [round(t, 2) for t, _ in e] == [10.0, 15.2, 20.0, 30.25, 50.5, 62.0]
    texts = {round(t, 2): x for t, x in e}
    assert texts[10.0] == texts[50.5] == "Chorus line here"   # several stamps, one line
    assert texts[15.2] == "Enhanced word tags"                # <mm:ss.xx> word tags stripped
    assert texts[20.0] == ""                                  # empty line kept as end marker
    assert not any("Artist" in x or "Title" in x for _, x in e)  # header tags ignored


def test_lrc_to_lines_windows():
    lines, wins = lyrics.lrc_to_lines(lyrics.parse_lrc(LRC))
    assert lines[0] == ["Chorus", "line", "here"]
    assert lines[1] == ["Enhanced", "word", "tags"]
    assert len(lines) == len(wins) == 5                       # end marker is not a line
    assert wins[0] == pytest.approx((10.0, 15.2))
    assert wins[1] == pytest.approx((15.2, 20.0))             # closed by the empty marker
    assert wins[3] == pytest.approx((50.5, 62.0))
    assert wins[4] == pytest.approx((62.0, 70.0))             # last line: +8 s


def test_read_lyrics_plain_and_lrc(tmp_path):
    lrc = tmp_path / "song.lrc"
    lrc.write_text(LRC, encoding="utf-8")
    lines, wins = lyrics.read_lyrics(str(lrc))
    assert wins and len(wins) == len(lines) == 5
    plain = tmp_path / "song.txt"
    plain.write_text("[Verse 1]\nhello there\n\n(Chorus)\nsecond line\n", encoding="utf-8")
    lines, wins = lyrics.read_lyrics(str(plain))
    assert wins is None and lines == [["hello", "there"], ["second", "line"]]


# --------------------------------------------- 2. alignment with activity ---
def mask(dur, *spans):
    act = np.zeros(int(dur / HOP_S) + 1, dtype=bool)
    for s, e in spans:
        act[int(s / HOP_S):int(e / HOP_S)] = True
    return act


def test_align_with_activity_mask():
    # singing 5-12 s and 13-15 s; instrumental intro before 5 s
    act = mask(20, (5, 12), (13, 15))
    lyrics = [["hello", "world", "foo"], ["bar", "baz", "qux"]]
    asr = [Word("hello", 1.0, 1.4),            # hallucinated in the intro
           Word("world", 6.0, 6.4), Word("foo", 6.5, 6.9),
           Word("yeah", 7.5, 7.8, prob=0.9),   # ad-lib, not in the lyrics
           Word("bar", 10.0, 10.4)]            # baz / qux never heard
    words = align.align_lyrics(lyrics, asr, act, 20.0)
    by = {w.text: w for w in words}
    assert 5.0 <= by["hello"].start < 6.0                 # re-placed in the singing
    assert by["yeah"].extra and by["yeah"].start == pytest.approx(7.5)
    assert by["baz"].start >= 10.4 and by["qux"].start > by["baz"].start
    for w in words:
        assert audio.active_frac(act, w.start, w.end) > 0.5, w      # nothing in silence
        assert not (w.start < 12.0 and w.end > 12.5), w          # nothing across the gap


def test_align_without_extras_drops_adlib():
    act = mask(20, (5, 12))
    asr = [Word("a", 5.0, 5.3), Word("yeah", 6.0, 6.3), Word("b", 7.0, 7.3)]
    words = align.align_lyrics([["a", "b"]], asr, act, 20.0, include_extras=False)
    assert [w.text for w in words] == ["a", "b"]


# ------------------------------------------------ 3. alignment with windows ---
LYR = [["one", "two", "three"], ["four", "five", "six"],
       ["seven", "eight", "nine"], ["ten", "eleven", "twelve"]]
WINDOWS = [(12, 17), (17, 22), (22, 27), (27, 32)]     # LRC clock 2 s late


def logged_offset(msgs):
    m = next(re.search(r"clock offset ([+-][\d.]+)s", x) for x in msgs if "clock offset" in x)
    return float(m.group(1))


def test_align_windows_detects_offset_and_drops_out_of_window_anchor():
    asr = []
    for li, ln in enumerate(LYR):
        for k, w in enumerate(ln):
            s = 40.0 if w == "eight" else 10.1 + 5 * li + 0.6 * k   # "eight" misheard
            asr.append(Word(w, s, s + 0.4))
    msgs = []
    words = align.align_lyrics(LYR, asr, None, 45.0, windows=WINDOWS, log=msgs.append)
    assert logged_offset(msgs) == pytest.approx(-1.9, abs=0.01)
    assert any("1 Whisper anchors ignored" in m for m in msgs)
    by = {w.text: w for w in words}
    assert 20.0 - 1.9 - 0.3 <= by["eight"].start <= 25.0 - 1.9 + 0.3   # inside its window
    assert by["seven"].end <= by["eight"].start + 1e-6
    assert by["eight"].end <= by["nine"].start + 1e-6


def test_window_confines_unanchored_line():
    lyrics = [["aa", "bb"], ["cc", "dd"], ["ee", "ff"]]
    windows = [(1, 4), (4, 8), (8, 12)]
    asr = [Word("aa", 1.0, 1.4), Word("bb", 1.5, 1.9),
           Word("ee", 8.0, 8.4), Word("ff", 8.5, 8.9)]   # line 2 never heard
    words = align.align_lyrics(lyrics, asr, None, 12.0, windows=windows)
    for w in words:
        if w.text in ("cc", "dd"):
            assert 4.0 - 0.3 <= w.start and w.end <= 8.0 + 0.3, w


# ------------------------------------------- intro timing / sturdier offset ---
def test_stray_first_word_in_intro_is_pulled_to_its_line():
    # Cigarettes & Alcohol: Whisper 'heard' the first word in the intro noise
    act = mask(60, (8.0, 9.5), (33.5, 45))
    lyrics = [["Is", "it", "my", "imagination"], ["Or", "have", "I", "found"]]
    asr = [Word("Is", 8.4, 8.8)]
    t = 34.2
    for w in ["it", "my", "imagination", "Or", "have", "I", "found"]:
        asr.append(Word(w, t, t + 0.4))
        t += 0.8
    msgs = []
    words = align.align_lyrics(lyrics, asr, act, 60.0, log=msgs.append)
    first = next(w for w in words if w.text == "Is")
    assert 32.5 <= first.start < 34.2, first
    assert any("far from the rest of their line" in m for m in msgs)


def test_trailing_unheard_words_stay_with_their_line():
    lyrics = [["aa", "bb", "cc"], ["dd", "ee"]]
    asr = [Word("aa", 10.0, 10.4), Word("bb", 10.5, 10.9),
           Word("dd", 30.0, 30.4), Word("ee", 30.5, 30.9)]
    words = align.align_lyrics(lyrics, asr, None, 40.0)
    cc = next(w for w in words if w.text == "cc")
    assert 10.9 <= cc.start and cc.end <= 10.9 + align._span(1) + 1e-6


def test_offset_found_when_no_line_start_is_anchored():
    # LRC 2 s late, and Whisper missed the first word of every line
    asr = [Word(w, 10.1 + 5 * li + 0.6 * k, 10.5 + 5 * li + 0.6 * k)
           for li, ln in enumerate(LYR) for k, w in enumerate(ln) if k]
    msgs = []
    words = align.align_lyrics(LYR, asr, None, 45.0, windows=WINDOWS, log=msgs.append)
    off = logged_offset(msgs)
    assert -5.7 <= off <= -1.0
    assert not any("outside their line" in m for m in msgs)   # good anchors kept
    one = next(w for w in words if w.text == "one")
    assert 9.0 <= one.start < 10.7


# ------------------------------------------------ repeats / outros / backing ---
def test_align_tokens_opcodes_cover_both_sequences():
    a = "a b c d e f".split()
    b = "a x c d y e f z".split()
    ops = align.align_tokens(a, b)
    assert ops[0][1] == 0 and ops[0][3] == 0 and ops[-1][2] == len(a) and ops[-1][4] == len(b)
    for (t1, _, i2, _, j2), (t2, i1, _, j1, _) in zip(ops, ops[1:]):
        assert (i2, j2) == (i1, j1)
    eq = [(i, j) for t, i1, i2, j1, j2 in ops if t == "equal"
          for i, j in zip(range(i1, i2), range(j1, j2))]
    assert all(a[i] == b[j] for i, j in eq) and len(eq) == 5   # a c d e f


def test_repeated_chorus_maps_to_the_right_repeat():
    # lyrics: verse, chorus, bridge, chorus.  Sung: the same, but Whisper
    # missed half of the first chorus and the singer adds a third chorus.
    chorus = "you gotta make it happen now".split()
    verse = "is it my imagination or have i found".split()
    bridge = "you could wait for a lifetime".split()
    lyrics = [verse, chorus, bridge, chorus]
    t, asr, truth = 0.0, [], {}

    def sing(words, skip=()):
        nonlocal t
        out = []
        for k, w in enumerate(words):
            if k not in skip:
                asr.append(Word(w, t, t + 0.3))
            out.append(t)
            t += 0.4
        t += 3.0
        return out

    truth["verse"] = sing(verse)
    truth["c1"] = sing(chorus, skip=(0, 1, 2))
    truth["bridge"] = sing(bridge)
    truth["c2"] = sing(chorus)
    sing(chorus)                                    # extra sung repeat
    words = [w for w in align.align_lyrics(lyrics, asr, None, t + 5) if not w.extra]
    starts = [w.start for w in words]
    n1 = len(verse)
    assert abs(starts[n1 + 3] - truth["c1"][3]) < 0.05          # 1st chorus stays 1st
    c2 = n1 + len(chorus) + len(bridge)
    assert abs(starts[c2] - truth["c2"][0]) < 0.05              # 2nd chorus is 2nd
    assert abs(starts[n1] - truth["c1"][0]) < 1.0               # unheard words nearby


def test_last_line_not_stretched_to_end_of_track():
    lyrics = [["aa", "bb"], ["cc", "dd", "ee"]]
    asr = [Word("aa", 10.0, 10.4), Word("bb", 10.5, 10.9)]   # last line never heard
    words = align.align_lyrics(lyrics, asr, None, 120.0)
    assert max(w.end for w in words) < 10.9 + 1.5 * align._span(3) + 0.01


def test_backing_vocals_stripped_by_default():
    text = "I said maybe (I said maybe)\n(Ooh ooh)\nYou're gonna be the one (that saves me)"
    assert lyrics.parse_lyrics(text) == [["I", "said", "maybe"], ["You're", "gonna", "be", "the", "one"]]
    kept = lyrics.parse_lyrics(text, keep_backing=True)
    assert kept[0] == ["I", "said", "maybe", "(I", "said", "maybe)"]
    lines, _ = lyrics.lrc_to_lines(lyrics.parse_lrc("[00:01.00]so (so)\n[00:02.00](all)\n[00:03.00]x"))
    assert lines == [["so"], ["x"]]


def test_unheard_word_never_jumps_before_its_neighbours():
    # Champagne Supernova ~3:48: "landslide" (unheard) was placed before
    # "caught beneath the" because the line's window ended before them.
    lyrics = [["someday", "you", "will", "find", "me"],
              ["caught", "beneath", "the", "landslide"],
              ["in", "a", "champagne"]]
    windows = [(224.0, 228.0), (228.1, 232.5), (233.3, 237.0)]
    asr = [Word("someday", 224.2, 224.8), Word("you", 225.0, 225.3),
           Word("will", 225.5, 225.8), Word("find", 226.0, 226.4),
           Word("me", 226.6, 227.2),
           Word("caught", 231.2, 231.6), Word("beneath", 231.9, 232.5),
           Word("the", 233.1, 233.3),
           Word("in", 233.43, 233.6), Word("a", 233.8, 234.0),
           Word("champagne", 234.2, 235.0)]
    words = align.align_lyrics(lyrics, asr, None, 240.0, windows=windows)
    assert [w.text for w in words] == [t for l in lyrics for t in l]
    for a, b in zip(words, words[1:]):
        assert b.start >= a.start, (a, b)


def test_search_page_labels_before_the_lyrics_are_dropped():
    """Some LRCLIB entries start with a results page's labels (Blur - Song 2:
    "Resumen / Letras / Videos ..."); they became notes in the intro."""
    from ultrastar.lyrics import lrc_to_lines, parse_lrc, parse_lyrics
    junk = "Resumen\n\nLetras\nVideos\nEscuchar\nOtras grabaciones\nResultados principales\n"
    assert parse_lyrics(junk + "Woo-hoo\nI got my head checked\n") == [
        ["Woo-hoo"], ["I", "got", "my", "head", "checked"]]
    lrc = "[00:09.08] Resumen\n[00:11.64] Letras\n[00:17.58] Woo-hoo\n[00:28.82] I got my head checked\n"
    lines, wins = lrc_to_lines(parse_lrc(lrc))
    assert lines[0] == ["Woo-hoo"] and wins[0][0] == 17.58
    # only at the start: a real line later on is kept, and normal lyrics are untouched
    assert parse_lyrics("Hello\nLyrics\n") == [["Hello"], ["Lyrics"]]


def test_backing_words_are_the_mostly_bracketed_ones():
    from ultrastar.lyrics import backing_key, backing_words
    lrc = ("[00:34.07] Come on, come on\n[00:36.01] (Together)\n[00:37.15] We will go our way\n"
           "[00:39.68] (Together)\n[01:06.93] (Go West)\n[01:08.74] Life is peaceful there\n"
           "[01:10.95] (Go West)\n[01:12.80] I said maybe (I said maybe)\n[01:14.81] (Go West)\n")
    assert backing_words(lrc) == {"together", "west", "go"}
    assert backing_words("I said maybe (maybe)\nmaybe\n") == set()      # mostly lead
    assert backing_key(" West,") == "west"


def test_artist_variants_try_each_act_without_the():
    assert lyrics.artist_variants("The Fugees & Lauryn Hill") == [
        "The Fugees & Lauryn Hill", "The Fugees", "Fugees", "Lauryn Hill"]
    assert lyrics.artist_variants("Oasis") == ["Oasis"]
    assert lyrics.artist_variants("Eminem feat. Rihanna") == [
        "Eminem feat. Rihanna", "Eminem", "Rihanna"]
    assert lyrics.artist_variants("AC/DC") == ["AC/DC"]


def _fake_lrclib(entries):
    """get(url) answering like LRCLIB from a list of song dicts."""
    import json, urllib.error, urllib.parse
    seen = []

    def get(url):
        seen.append(url)
        q = dict(urllib.parse.parse_qsl(url.split("?", 1)[1]))
        if "/get?" in url:
            for e in entries:
                if e["artistName"] == q["artist_name"] and e["trackName"] == q["track_name"]:
                    return e
            raise urllib.error.HTTPError(url, 404, "not found", {}, None)
        if "q" in q:
            return [e for e in entries if q["q"].lower() in e["trackName"].lower()]
        return [e for e in entries if q["artist_name"].lower() in e["artistName"].lower()
                and q["track_name"].lower() in e["trackName"].lower()]
    return get, seen


KMS = dict(artistName="Fugees", trackName="Killing Me Softly", duration=254,
           plainLyrics="Strumming my pain with his fingers", syncedLyrics=None)


def test_fetch_lyrics_finds_the_song_under_one_act_of_a_joint_name():
    get, seen = _fake_lrclib([KMS])
    logs = []
    got = lyrics.fetch_lyrics("The Fugees & Lauryn Hill", "Killing Me Softly", 253.9,
                              logs.append, get=get)
    assert got["plain"].startswith("Strumming")
    assert any("Fugees'" in m for m in logs)


def test_fetch_lyrics_part_of_a_name_needs_about_the_same_length():
    other = dict(KMS, artistName="Lauryn Hill", duration=300, plainLyrics="something else")
    get, _ = _fake_lrclib([other])
    assert lyrics.fetch_lyrics("Fugees & Lauryn Hill", "Killing Me Softly", 254,
                               lambda m: None, get=get) is None


def test_fetch_lyrics_title_only_search_keeps_the_right_artist():
    wrong = dict(KMS, artistName="Roberta Flack", plainLyrics="the original")
    right = dict(KMS, artistName="The Fugees", plainLyrics="the cover")
    get, seen = _fake_lrclib([wrong, right])
    real = get

    def strict(url):                # artist searches find nothing: only "q=" works
        return [] if "artist_name" in url and "/search?" in url else real(url)
    got = lyrics.fetch_lyrics("Fugees", "Killing Me Softly", 254, lambda m: None, get=strict)
    assert any("q=" in u for u in seen)
    assert got["plain"] == "the cover"


def test_fetch_lyrics_title_only_search_drops_other_artists():
    wrong = dict(KMS, artistName="Roberta Flack", plainLyrics="the original")
    get, _ = _fake_lrclib([wrong])
    assert lyrics.fetch_lyrics("Fugees", "Killing Me Softly", 254,
                               lambda m: None, get=get) is None


def test_fetch_lyrics_returns_other_versions_of_about_the_same_length():
    short = dict(KMS, id=1, artistName="Fugees", plainLyrics="Strumming my pain")
    full = dict(KMS, id=2, artistName="Fugees",
                trackName="Fugees - Killing Me Softly With His Song",
                plainLyrics="Strumming my pain\nI felt all flushed with fever")
    lp = dict(full, id=3, duration=298, plainLyrics="the LP version")
    get, seen = _fake_lrclib([short, full, lp])
    got = lyrics.fetch_lyrics("Fugees", "Killing Me Softly", 254, lambda m: None, get=get)
    assert got["plain"] == "Strumming my pain"
    assert [o["plain"] for o in got["others"]] == [full["plainLyrics"]]   # not the 298 s one
    assert any("q=Killing+Me+Softly+Fugees" in u for u in seen)


# ------------------------------------------- Whisper's misses (relisten) ---
def test_drop_collapsed_removes_runs_of_zero_length_words_only():
    w = [Word("My", 28.1, 29.1), Word("heart", 29.1, 29.98)]
    w += [Word(t, 29.98, 29.98) for t in "was broken my heart".split()]
    w += [Word("was", 30.2, 31.0), Word("a", 31.0, 31.02), Word("b", 31.02, 31.04),
          Word("broken", 31.04, 32.0)]
    kept, dropped = align.drop_collapsed(w)
    assert dropped == 4
    assert [x.text for x in kept] == ["My", "heart", "was", "a", "b", "broken"]  # 2 short ones stay


def test_find_asr_holes_only_where_someone_sings():
    act = np.zeros(int(60 / HOP_S), dtype=bool)
    act[int(20 / HOP_S):int(30 / HOP_S)] = True          # sung, nothing written
    asr = [Word("a", 5.0, 6.0), Word("b", 19.5, 20.0), Word("c", 31.0, 31.5),
           Word("d", 40.0, 40.5)]                         # 31.5-40: silence
    assert align.find_asr_holes(asr, act, 60.0) == [(20.0, 31.0)]
    assert align.find_asr_holes([], act, 60.0) == []


def test_splice_heard_adds_words_inside_holes_as_never_adlibs():
    asr = [Word("touched", 42.9, 43.4, prob=0.9), Word("Thank", 59.9, 60.0, prob=0.9)]
    heard = [Word("you", 45.0, 45.3, prob=0.9), Word("saved", 45.3, 45.6, prob=0.8),
             Word("ghost", 70.0, 70.5, prob=0.9),       # outside the hole: ignored
             Word("So", 50.0, 50.5, prob=0.08)]          # unsure guess: ignored
    out, n = align.splice_heard(asr, [(43.4, 59.9)], heard)
    assert n == 2
    assert [w.text for w in out] == ["touched", "you", "saved", "Thank"]
    assert [w.prob for w in out if w.text in ("you", "saved")] == [0.0, 0.0]
    # prob 0 = not kept as an ad-lib when the lyrics lack the word
    words = align.align_lyrics([["touched", "Thank"]], out, None, 80.0)
    assert [w.text for w in words if w.extra] == []


def test_a_synced_last_line_fills_its_window_when_sung_on():
    """Letter From America ends on 'Lochaber no more' held for ~10 s: with
    nothing heard after it, the words used to be squeezed into ~3 s."""
    act = np.zeros(int(40 / HOP_S), dtype=bool)
    act[int(5 / HOP_S):int(6 / HOP_S)] = True
    act[int(10 / HOP_S):int(22 / HOP_S)] = True
    asr = [Word("first", 5.0, 5.5, prob=0.9), Word("line", 5.5, 6.0, prob=0.9)]
    words = align.align_lyrics([["first", "line"], ["Lochaber", "no", "more"]], asr, act,
                               40.0, windows=[(5.0, 10.0), (10.0, 22.0)])
    last = [w for w in words if w.line == 1]
    assert last[0].start >= 9.6 and last[-1].end > 19.0
    # untimed lyrics keep the old cap (fade-outs, outro guitar)
    words = align.align_lyrics([["first", "line"], ["Lochaber", "no", "more"]], asr, act, 40.0)
    assert [w for w in words if w.line == 1][-1].end < 19.0


# ------------------------------ doubtful anchors vs synced line starts ---
DIGSY = [["What", "a", "life"], ["I'll", "pick", "you", "up", "at", "three"],
         ["We'll", "have", "lasagna"], ["I'll", "treat", "you", "like", "a", "queen"]]
DIGSY_WIN = [(10.0, 13.0), (13.0, 16.5), (16.5, 21.0), (21.0, 24.0)]


def _digsy_asr(splice_prob=0.0):
    """Digsy's Dinner verse 1: the main pass heard lines 1 and 4; the second
    listen heard "...let you walk and I'll pass you by" for lines 2-3 (its
    unsure first "I'll" left out by splice_heard), so only the late
    "I'll"/"you" match line 2."""
    asr = [Word("What", 10.0, 10.3, prob=0.9), Word("a", 10.4, 10.6, prob=0.9),
           Word("life", 10.7, 11.5, prob=0.9)]
    for w, s in [("see", 13.4), ("let", 14.5), ("walk", 15.2),
                 ("and", 15.8), ("I'll", 16.3), ("pass", 16.6), ("you", 17.0),
                 ("by", 17.5), ("the", 18.1), ("side", 18.8)]:
        asr.append(Word(w, s, s + 0.3, prob=splice_prob))
    asr += [Word(w, 21.0 + 0.5 * k, 21.4 + 0.5 * k, prob=0.9)
            for k, w in enumerate(["I'll", "treat", "you", "like", "a", "queen"])]
    return sorted(asr, key=lambda w: w.start)


def test_spliced_late_line_start_is_pinned_to_its_synced_window():
    asr = _digsy_asr()
    msgs = []
    words = align.align_lyrics(DIGSY, asr, None, 30.0, windows=DIGSY_WIN, log=msgs.append)
    first = [next(w for w in words if w.line == li and not w.extra) for li in range(4)]
    assert abs(first[1].start - 13.0) <= 0.3, first[1]       # was the late "I'll" at 16.3
    assert 16.2 <= first[2].start <= 17.5, first[2]           # "We'll" not crammed late
    assert first[3].start == pytest.approx(21.0)              # good anchors untouched
    assert any("doubtful Whisper anchors" in m for m in msgs)
    pick = next(w for w in words if w.text == "pick")
    assert pick.start < 15.0                                  # line 2 sung in its window


def test_lone_common_word_anchor_is_doubted_but_backed_ones_are_kept():
    asr = _digsy_asr(splice_prob=0.8)                         # main-pass words this time
    toks = [(li, t) for li, ln in enumerate(DIGSY) for t in ln]
    a = [align.norm(t) for _, t in toks]
    b = [align.norm(w.text) for w in asr]
    firm, src = [None] * len(toks), [None] * len(toks)
    for tag, i1, i2, j1, j2 in align.align_tokens(a, b):
        if tag == "equal":
            for k in range(i2 - i1):
                firm[i1 + k] = (asr[j1 + k].start, asr[j1 + k].end)
                src[i1 + k] = j1 + k
    weak = align.weak_anchors(toks, firm, src, asr)
    text = {k: toks[k][1] for k in weak}
    assert set(text.values()) <= {"I'll", "you"}              # line 2's lone matches
    assert all(toks[k][0] == 1 for k in weak)
    # the same lone words in the main pass are doubted too: line 2 is pinned
    words = align.align_lyrics(DIGSY, asr, None, 30.0, windows=DIGSY_WIN)
    assert abs(next(w for w in words if w.line == 1).start - 13.0) <= 0.3


def test_doubtful_anchor_past_its_window_end_is_dropped():
    # Digsy's "Then your friends will all go green / For my lasagna": the sung
    # "For" was heard as "all", which stretched "will" over 1.7 s
    lyr = [["I'll", "give", "cream"], ["Then", "your", "friends", "will", "all", "go", "green"],
           ["For", "my", "lasagna"], ["These", "could", "be"], ["But", "I", "don't"]]
    win = [(7.0, 10.0), (10.0, 13.0), (13.0, 18.0), (18.0, 22.0), (22.0, 26.0)]
    asr = [Word("I'll", 7.0, 7.3, prob=0.9), Word("give", 7.5, 7.8, prob=0.9),
           Word("cream", 8.5, 9.0, prob=0.9),
           Word("you're", 10.6, 10.9, prob=0.8), Word("friends", 11.2, 11.6, prob=0.8),
           Word("and", 11.7, 11.9, prob=0.6), Word("loved", 12.1, 12.5, prob=0.5),
           Word("I'll", 12.9, 13.0, prob=0.8), Word("all", 13.6, 13.9, prob=0.6),
           Word("my", 13.9, 14.2, prob=0.9), Word("lessons", 14.4, 15.0, prob=0.1),
           Word("These", 18.0, 18.4, prob=0.9), Word("could", 18.5, 18.9, prob=0.9),
           Word("be", 19.0, 19.4, prob=0.9), Word("But", 22.0, 22.3, prob=0.9),
           Word("I", 22.4, 22.6, prob=0.9), Word("don't", 22.7, 23.0, prob=0.9)]
    words = align.align_lyrics(lyr, asr, None, 30.0, windows=win)
    by = {w.text: w for w in words if not w.extra}
    assert by["all"].start < 13.0 and by["green"].end <= 13.3 + 1e-6
    assert by["For"].start < 13.6
    assert by["will"].end - by["will"].start < 1.0


def test_line_start_anchors_untouched_without_synced_windows():
    asr = _digsy_asr()
    msgs = []
    words = align.align_lyrics(DIGSY, asr, None, 30.0, log=msgs.append)
    assert next(w for w in words if w.line == 1).start == pytest.approx(16.3)
    assert not any("doubtful" in m for m in msgs)


def test_supported_line_start_near_the_window_is_kept():
    # the first word a second-listen word, but where the synced line starts
    lyr = [["What", "a", "life"], ["If", "you", "could", "come"]]
    win = [(10.0, 13.0), (13.0, 16.0)]
    asr = [Word("What", 10.0, 10.3, prob=0.9), Word("a", 10.4, 10.6, prob=0.9),
           Word("life", 10.7, 11.5, prob=0.9), Word("If", 13.4, 13.6, prob=0.0),
           Word("you", 13.7, 13.9, prob=0.0), Word("could", 14.0, 14.3, prob=0.0)]
    words = align.align_lyrics(lyr, asr, None, 20.0, windows=win)
    assert next(w for w in words if w.text == "If").start == pytest.approx(13.4)


def test_second_listen_line_start_a_little_off_its_window_is_kept():
    # Sunshine on Leith: LRC line starts are often 1-1.3 s off the singing even
    # after the clock offset; a right second-listen anchor there must stay
    lyr = [["What", "a", "life"], ["You", "touched", "it"]]
    win = [(10.0, 13.0), (13.0, 16.0)]
    asr = [Word("What", 10.0, 10.3, prob=0.9), Word("a", 10.4, 10.6, prob=0.9),
           Word("life", 10.7, 11.5, prob=0.9), Word("You", 14.3, 14.5, prob=0.0),
           Word("touched", 14.6, 15.0, prob=0.0), Word("it", 15.1, 15.3, prob=0.0)]
    words = align.align_lyrics(lyr, asr, None, 20.0, windows=win)
    assert next(w for w in words if w.text == "You").start == pytest.approx(14.3)


def test_align_marks_the_lyric_words_whisper_did_not_hear():
    act = mask(20, (5, 12), (13, 15))
    asr = [Word("world", 6.0, 6.4), Word("foo", 6.5, 6.9), Word("bar", 10.0, 10.4)]
    words = align.align_lyrics([["hello", "world", "foo"], ["bar", "baz"]], asr, act, 20.0)
    by = {w.text: w for w in words}
    assert by["hello"].guessed and by["baz"].guessed
    assert not by["world"].guessed and not by["bar"].guessed


def test_a_chorus_repeat_that_is_not_sung_is_left_out():
    """World in Motion: the lyrics (album edit) sing the chorus twice, the
    single once.  The unsung copy used to be squeezed into the 0.3 s between
    the chorus and the next line, pushing the lines after it out of place."""
    lyr = [["never", "gone"], ["love's", "got", "the", "world"], ["and", "I", "know"],
           ["love's", "got", "the", "world"], ["and", "I", "know"], ["we", "want", "goals"]]
    sung = ["never", "gone", "love's", "got", "the", "world", "and", "I", "know", "we", "want",
            "goals"]
    asr, t = [], 9.0
    for i, w in enumerate(sung):
        asr.append(Word(w, t, t + 0.4, prob=0.9))
        t += 0.5
    act = np.zeros(int(30 / HOP_S), dtype=bool)
    act[int(9.0 / HOP_S):int(t / HOP_S)] = True      # singing only where it's heard
    msgs, stats = [], {}
    words = align.align_lyrics(lyr, asr, act, 30.0, log=msgs.append, stats=stats)
    lyric = [w for w in words if not w.extra]
    assert [w.text for w in lyric] == sung                # the second copy is gone
    assert all(w.start == pytest.approx(a.start) for w, a in zip(lyric, asr))
    assert stats["skipped_lines"] == 2
    assert any("2 repeated lyric line(s) left out" in m for m in msgs)


def test_an_unheard_line_with_room_to_be_sung_stays():
    """Only repeats with no room are left out: a repeated line Whisper missed
    in a sung stretch with time for it is still placed there."""
    lyr = [["hey", "you"], ["hey", "you"], ["bye", "now"]]
    asr = [Word("hey", 1.0, 1.4, prob=0.9), Word("you", 1.5, 1.9, prob=0.9),
           Word("bye", 8.0, 8.4, prob=0.9), Word("now", 8.5, 8.9, prob=0.9)]
    act = np.ones(int(20 / HOP_S), dtype=bool)
    stats = {}
    words = align.align_lyrics(lyr, asr, act, 20.0, stats=stats)
    assert [w.text for w in words if not w.extra] == ["hey", "you", "hey", "you", "bye", "now"]
    assert "skipped_lines" not in stats
