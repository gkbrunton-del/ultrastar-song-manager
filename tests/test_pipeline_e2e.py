"""generate() end to end on a synthetic song: real alignment, notes, key
snapping, line tidying, quantizing, golden notes, header tags and chart
writing; only the expensive/learned parts are stood in for (Whisper words,
pYIN pitch track, Demucs).  Everything here is deterministic numpy, so the
written chart is compared line by line with tests/baselines/ (refresh it
on purpose with  python -m pytest --update-baselines  and read the diff)."""
import os
import re
import shutil

import numpy as np
import pytest

from ultrastar import compare, core, pipeline
from ultrastar.chart import load_ultrastar
from ultrastar.chartdoc import ChartDoc
from ultrastar.core import HOP_S, SR, Word

sf = pytest.importorskip("soundfile")
pytest.importorskip("librosa")
pytest.importorskip("pyphen")

BASELINES = os.path.join(os.path.dirname(__file__), "baselines")
NAME = "Test Artist - Synthetic Song"
DUR = 22.0

# (start s, end s, midi, word or None for wordless singing); A major-ish melody
PLAN = [
    (2.0, 2.4, 57, "Hello"), (2.5, 2.9, 59, "there"), (3.0, 3.8, 61, "my"),
    (3.9, 4.9, 64, "friend"),
    (6.0, 6.4, 64, "We"), (6.5, 6.9, 62, "sing"), (7.0, 7.4, 61, "a"),
    (7.5, 8.9, 57, "song"),
    (10.0, 10.4, 57, "Under"), (10.5, 10.9, 59, "the"), (11.0, 11.4, 61, "summer"),
    (11.5, 12.9, 64, "sky"),
    (14.0, 14.5, 62, None), (14.7, 15.2, 61, None), (15.4, 16.0, 59, None),
    (16.2, 17.0, 57, None),
    (18.0, 18.4, 61, "Hello"), (18.5, 18.9, 62, "my"), (19.0, 20.4, 64, "friend"),
]
LYRICS = "Hello there my friend\nWe sing a song\nUnder the summer sky\nHello my friend\n"


def hz(m):
    return 440.0 * 2 ** ((m - 69) / 12)


def synth_audio():
    t = np.arange(int(DUR * SR)) / SR
    y = np.random.default_rng(0).normal(0, 1e-4, len(t))
    for s, e, m, _ in PLAN:
        sel = (t >= s) & (t < e)
        y[sel] += 0.3 * np.sin(2 * np.pi * hz(m) * t[sel])
    return y.astype(np.float32)


def synth_pitch():
    times = np.arange(int(DUR / HOP_S)) * HOP_S
    midi = np.full(len(times), np.nan)
    voiced = np.zeros(len(times), bool)
    for s, e, m, _ in PLAN:
        sel = (times >= s) & (times < e)
        midi[sel], voiced[sel] = m + 0.1 * np.sin(times[sel] * 30), True   # slight vibrato
    return times, midi, voiced


def asr_words():
    """What Whisper 'heard': the sung words, slightly off and one misheard."""
    out = []
    for s, e, _, w in PLAN:
        if w:
            out.append(Word(" " + ("summa" if w == "summer" else w), s + 0.03, e - 0.02,
                            prob=0.9))
    return out


@pytest.fixture
def song(tmp_path, monkeypatch):
    src = tmp_path / "src"
    src.mkdir()
    mp3 = src / f"{NAME}.mp3"           # WAV data; librosa reads it by content
    sf.write(str(mp3), synth_audio(), SR, format="WAV")
    lyr = src / "lyrics.txt"
    lyr.write_text(LYRICS, encoding="utf-8")
    calls = {"pitch": 0, "asr": 0, "demucs": 0}

    def fake_pitch(y, log):
        calls["pitch"] += 1
        return synth_pitch()

    def fake_asr(vocals, opts, log, prompt=None):
        calls["asr"] += 1
        return asr_words()

    monkeypatch.setattr(pipeline, "track_pitch", fake_pitch)
    monkeypatch.setattr(pipeline, "transcribe", fake_asr)
    # the second, lyric-free listen to wordless parts would load the real Whisper
    # model (minutes on a CPU, a 1.5 GB download on a fresh PC): it hears nothing
    # in these synthetic tones, so "nah" fills them, as with the real model
    monkeypatch.setattr(pipeline, "transcribe_clips", lambda *a, **k: [])
    monkeypatch.setattr(pipeline, "fetch_lyrics",
                        lambda *a, **k: pytest.fail("must stay offline"))
    out = tmp_path / "out"
    opts = dict(mp3=str(mp3), out_dir=str(out), lyrics=str(lyr), bpm=300.0,
                use_demucs=False, fetch_lyrics=False)
    return dict(src=src, mp3=mp3, out=out, opts=opts, calls=calls, lyr=lyr)


def run(song, **kw):
    logs = []
    o = core.Options(**{**song["opts"], **kw})
    txt = pipeline.generate(o, log=logs.append)
    return txt, logs


def sung_words(chart):
    return compare.words(*compare.parse(chart))


def test_generate_writes_a_complete_chart(song):
    txt, logs = run(song)
    folder = song["out"] / NAME
    assert txt == str(folder / f"{NAME}.txt")
    assert (folder / f"{NAME}.mp3").read_bytes() == song["mp3"].read_bytes()
    lines = open(txt, encoding="utf-8").read().splitlines()
    hdr = {l[1:].split(":", 1)[0]: l.split(":", 1)[1] for l in lines if l.startswith("#")}
    assert hdr["ARTIST"] == "Test Artist" and hdr["TITLE"] == "Synthetic Song"
    assert hdr["MP3"] == f"{NAME}.mp3" and hdr["LANGUAGE"] == "English"
    assert hdr["BPM"].replace(",", ".").startswith("300")
    assert abs(int(hdr["GAP"]) - 2000) <= 60          # first sung note at 2.0 s
    assert lines[-1] == "E"
    # the lyrics, in order, every word placed once
    assert [w["txt"] for w in sung_words(txt)] == LYRICS.split()
    # four lyric lines -> three line breaks
    assert sum(l.startswith("- ") for l in lines) == 3
    # pitches: tone = MIDI - 48 (PITCH_BASE), one per sung word here
    want = [m - 48 for _, _, m, w in PLAN if w]
    assert [round(float(np.median(w["p"]))) for w in sung_words(txt)] == want
    assert any("Golden notes on" in m for m in logs)
    assert not any("WARNING" in m for m in logs)
    assert not os.listdir(song["out"] / ".work"), "scratch folder left behind"


def test_timing_and_pitch_match_the_sung_melody(song, tmp_path):
    """compare.metrics against a 'hand-made' chart written straight from PLAN."""
    txt, _ = run(song)
    good = tmp_path / "good.txt"
    bpm, gap = 300.0, 2.0
    rows = ["#TITLE:Synthetic Song", "#ARTIST:Test Artist", f"#BPM:{bpm:g}",
            f"#GAP:{gap * 1000:.0f}"]
    breaks = {"We", "Under"}
    first = True
    for s, e, m, w in PLAN:
        if w:
            b0 = round((s - gap) * bpm / 15)
            b1 = round((e - gap) * bpm / 15)
            if w in breaks or (w == "Hello" and not first):
                rows.append(f"- {b0 - 2}")
            elif not first:
                w = " " + w
            rows.append(f": {b0} {b1 - b0} {m - 48} {w}")
            first = False
    good.write_text("\n".join(rows + ["E"]) + "\n", encoding="utf-8")
    m = compare.metrics(str(good), txt)
    assert m["word_recall"] == 100.0
    assert m["within_015"] == 100.0, m["rows"]
    assert m["pitch_offset"] == 0 and m["pitch_exact"] == 100.0


def test_chart_matches_baseline(song, update_baselines):
    txt, _ = run(song)
    got = open(txt, encoding="utf-8").read()
    path = os.path.join(BASELINES, "pipeline_synthetic.txt")
    if update_baselines or not os.path.exists(path):
        os.makedirs(BASELINES, exist_ok=True)
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            f.write(got)
        if not update_baselines:
            pytest.skip("baseline created; re-run to compare")
        return
    want = open(path, encoding="utf-8").read()
    assert got.splitlines() == want.splitlines(), (
        "generate() output changed. If that is intended, re-run with "
        "--update-baselines and check the diff of tests/baselines/pipeline_synthetic.txt")


def test_written_chart_round_trips_through_the_editor(song, tmp_path):
    txt, _ = run(song)
    doc = ChartDoc(txt)
    copy = tmp_path / "copy.txt"
    doc.save(str(copy))
    assert copy.read_text(encoding="utf-8").splitlines() == \
        open(txt, encoding="utf-8").read().splitlines()


def test_demucs_vocals_and_pitch_are_cached_and_wordless_singing_filled(song, monkeypatch):
    def fake_demucs(mp3, tmp, log):
        song["calls"]["demucs"] += 1
        p = os.path.join(tmp, "vocals.wav")
        shutil.copyfile(mp3, p)
        return p

    monkeypatch.setattr(pipeline, "separate_vocals", fake_demucs)
    txt, logs = run(song, use_demucs=True)
    cache = pipeline.vocals_cache_path(str(song["mp3"]), str(song["out"]))
    assert os.path.isfile(cache)
    assert os.path.isfile(cache[:-len(".vocals.flac")] +
                          f".pitch{pipeline.PITCH_CACHE_VERSION}.npz")
    texts = [w["txt"] for w in sung_words(txt)]
    assert "nah" in texts, logs                       # the 14-17 s wordless part
    assert texts.count("nah") >= 3
    # second run: nothing recomputed
    run(song, use_demucs=True)
    assert song["calls"]["demucs"] == 1 and song["calls"]["pitch"] == 1
    assert song["calls"]["asr"] == 1                  # Whisper's words kept too
    run(song, use_demucs=True, model="small")         # another model: heard again
    assert song["calls"]["asr"] == 2
    # --fill-text "" turns filling off
    txt3, _ = run(song, use_demucs=True, fill_text="")
    assert "nah" not in [w["txt"] for w in sung_words(txt3)]


def test_failed_demucs_falls_back_to_the_mix_with_a_warning(song, monkeypatch):
    monkeypatch.setattr(pipeline, "separate_vocals", lambda *a: None)
    txt, logs = run(song, use_demucs=True)
    assert any("vocal isolation failed" in m for m in logs)
    assert "nah" not in [w["txt"] for w in sung_words(txt)]   # no fill without isolation


def test_fetched_synced_lyrics_are_used_and_kept(song, monkeypatch):
    lrc = ("[00:01.80]Hello there my friend\n[00:05.80]We sing a song\n"
           "[00:09.80]Under the summer sky\n[00:17.80]Hello my friend\n[00:21.00]\n")
    monkeypatch.setattr(pipeline, "fetch_lyrics", lambda a, t, d, log: {
        "plain": LYRICS, "synced": lrc})
    txt, logs = run(song, lyrics="", fetch_lyrics=True)
    assert any("time-synced lyrics" in m for m in logs)
    folder = song["out"] / NAME
    assert (folder / "fetched_lyrics.lrc").read_text(encoding="utf-8") == lrc
    assert (folder / "fetched_lyrics.txt").read_text(encoding="utf-8") == LYRICS
    assert [w["txt"] for w in sung_words(txt)] == LYRICS.split()


def test_fetched_plain_lyrics_when_no_synced(song, monkeypatch):
    monkeypatch.setattr(pipeline, "fetch_lyrics", lambda a, t, d, log: {
        "plain": LYRICS, "synced": None})
    txt, _ = run(song, lyrics="", fetch_lyrics=True)
    assert [w["txt"] for w in sung_words(txt)] == LYRICS.split()
    assert not (song["out"] / NAME / "fetched_lyrics.lrc").exists()


def test_no_lyrics_uses_whisper_words(song):
    txt, _ = run(song, lyrics="", fetch_lyrics=False)
    texts = [w["txt"] for w in sung_words(txt)]
    assert "summa" in texts and len(texts) == len(asr_words())


def test_nothing_heard_is_an_error_and_cleans_up(song, monkeypatch):
    monkeypatch.setattr(pipeline, "transcribe", lambda *a, **k: [])
    with pytest.raises(RuntimeError, match="No speech"):
        run(song)
    assert not os.listdir(song["out"] / ".work")
    assert not (song["out"] / NAME).exists()


def test_rerun_into_the_song_folder_keeps_hand_added_tags(song):
    txt, _ = run(song)
    with open(txt, encoding="utf-8") as f:
        body = f.read()
    with open(txt, "w", encoding="utf-8") as f:
        f.write("#EDITION:Test Pack\n#CREATOR:Gordon\n" + body)
    # run again from the copy inside the song folder (as the Inventory does)
    txt2, _ = run(song, mp3=str(song["out"] / NAME / f"{NAME}.mp3"))
    assert txt2 == txt
    hdr = open(txt2, encoding="utf-8").read()
    assert "#EDITION:Test Pack" in hdr and "#CREATOR:Gordon" in hdr


def test_pick_lyrics_keeps_the_version_that_fits_what_whisper_heard():
    from ultrastar import core, pipeline
    from ultrastar.core import Word
    heard = "strumming my pain with his fingers i felt all flushed with fever".split()
    asr = [Word(t, i * 0.5, i * 0.5 + 0.4) for i, t in enumerate(heard)]
    edit = {"plain": "Strumming my pain with his fingers", "synced": None, "name": "edit"}
    full = {"plain": "Strumming my pain with his fingers\nI felt all flushed with fever",
            "synced": None, "name": "full"}
    opts = core.Options(mp3="x.mp3")
    logs = []
    assert pipeline.pick_lyrics([edit, full], asr, opts, logs.append) is full
    assert "picked another LRCLIB version" in logs[0]
    assert pipeline.pick_lyrics([full, edit], asr, opts) is full       # first wins ties


def test_damaged_mp3_that_decodes_short_is_flagged(monkeypatch):
    logs = []
    monkeypatch.setattr(pipeline, "header_duration", lambda p: 210.0)
    assert pipeline.warn_short_decode("x.mp3", 29.0, logs.append)
    assert "only 29 s" in logs[0] and "damaged" in logs[0]
    logs.clear()
    assert not pipeline.warn_short_decode("x.mp3", 209.5, logs.append)
    monkeypatch.setattr(pipeline, "header_duration", lambda p: None)
    assert not pipeline.warn_short_decode("x.mp3", 1.0, logs.append) and not logs


def test_damaged_mp3_stops_the_run_before_demucs(song, monkeypatch):
    # "only 0 s of this mp3's 187 s could be decoded" used to go on to Demucs
    # and a 0 BPM tempo and never finish
    monkeypatch.setattr(pipeline, "header_duration", lambda p: 187.0)
    monkeypatch.setattr(pipeline, "separate_vocals",
                        lambda *a: pytest.fail("must stop before Demucs"))
    with pytest.raises(pipeline.DamagedAudioError, match="damaged"):
        run(song, use_demucs=True)
    assert song["calls"]["pitch"] == 0 and song["calls"]["asr"] == 0


def test_almost_no_audio_stops_even_without_a_header_length(monkeypatch):
    monkeypatch.setattr(pipeline, "header_duration", lambda p: None)
    with pytest.raises(pipeline.DamagedAudioError, match="0.0 s"):
        pipeline.check_decode("x.mp3", 0.0, lambda m: None)
    pipeline.check_decode("x.mp3", 30.0, lambda m: None)       # fine


def test_synced_lyrics_for_another_edit_fall_back_to_whisper_timing(song, monkeypatch):
    # an LRC timed for a shorter edit (no wordless bridge, tighter gaps): its
    # last lines' windows sit seconds before where they are sung here
    lrc = ("[00:01.80]Hello there my friend\n[00:05.80]We sing a song\n"
           "[00:08.50]Under the summer sky\n[00:10.50]Hello my friend\n[00:12.50]\n")
    monkeypatch.setattr(pipeline, "fetch_lyrics", lambda a, t, d, log: {
        "plain": LYRICS, "synced": lrc})
    txt, logs = run(song, lyrics="", fetch_lyrics=True)
    assert any("synced timing doesn't fit" in m for m in logs), logs
    words = sung_words(txt)
    assert [w["txt"] for w in words] == LYRICS.split()
    last = [w for w in words if w["txt"] == "Hello"][-1]
    assert abs(last["start"] - 18.0) < 0.3        # where it is sung, not at 10.5 s


def test_synced_misfit_threshold():
    assert pipeline.synced_misfit(68, 239)          # White Wedding, 28%
    assert not pipeline.synced_misfit(30, 376)      # Linkin Park, 8%
    assert not pipeline.synced_misfit(0, 0)


def test_confidence_score_is_logged_and_kept_in_the_snapshot(song):
    import json
    txt, logs = run(song)
    line = next(m for m in logs if m.startswith("Confidence: "))
    meta = json.load(open(os.path.join(os.path.dirname(txt), ".autogen",
                                       f"{NAME}.autogen.json"), encoding="utf-8"))
    c = meta["info"]["confidence"]
    assert 0 <= c["score"] <= 100 and line.startswith(f"Confidence: {c['score']} ")
    assert c["features"]["heard"] > 0.9          # every lyric word but one was heard
    # no vocal isolation in this test: that is named as a reason
    assert any("vocal isolation" in r for r in c["reasons"])


def test_rerun_backs_up_the_old_chart_and_keeps_a_previewstart(song):
    from ultrastar import backups
    txt, _ = run(song)
    body = re.sub(r"#PREVIEWSTART:[0-9.]+", "#PREVIEWSTART:3.000",
                  open(txt, encoding="utf-8").read())
    open(txt, "w", encoding="utf-8").write(body)
    _, logs = run(song, mp3=str(song["out"] / NAME / f"{NAME}.mp3"))
    assert "#PREVIEWSTART:3.000" in open(txt, encoding="utf-8").read()
    [b] = backups.list_backups(txt)
    assert b["reason"] == "before Generate" and any("backed up" in m for m in logs)


def _raise_octave(txt):
    out = []
    for ln in open(txt, encoding="utf-8").read().splitlines():
        p = ln.split(" ", 4)
        if len(p) >= 4 and p[0] in (":", "*", "F"):
            p[3] = str(int(p[3]) + 12)
            ln = " ".join(p)
        out.append(ln)
    open(txt, "w", encoding="utf-8").write("\n".join(out) + "\n")


def test_regenerating_an_edited_song_keeps_what_the_edit_taught(song):
    txt, _ = run(song)
    first = [w["p"] for w in sung_words(txt)]
    _raise_octave(txt)                                  # the person moved it up an octave
    _, logs = run(song, mp3=str(song["out"] / NAME / f"{NAME}.mp3"))
    assert any("learned from your edits" in m for m in logs)
    assert any(m.startswith("Learned from edits:") and "octave +12" in m for m in logs)
    again = [w["p"] for w in sung_words(txt)]
    assert [round(float(np.median(a))) + 12 for a in first] == \
        [round(float(np.median(b))) for b in again]
    _, logs = run(song, mp3=str(song["out"] / NAME / f"{NAME}.mp3"), learn_edits=False)
    assert not any(m.startswith("Learned from edits:") for m in logs)


def test_learned_octave_survives_a_rerun_without_new_edits(song):
    txt, _ = run(song)
    _raise_octave(txt)
    run(song, mp3=str(song["out"] / NAME / f"{NAME}.mp3"))       # applies +12
    _, logs = run(song, mp3=str(song["out"] / NAME / f"{NAME}.mp3"))   # no new edits
    assert any(m.startswith("Learned from edits:") and "octave +12" in m for m in logs)


def test_duet_option_stays_solo_when_one_voice(song):
    txt, logs = run(song, duet=True)
    assert any(m.startswith("Duet: the voices don't separate") for m in logs)
    assert "\nP1\n" not in open(txt, encoding="utf-8").read()


def test_year_genre_looked_up_during_the_run_and_logged_at_the_same_step(song, monkeypatch):
    """The online year/genre lookup starts with the run (it waits on the network)
    and its answer and log lines arrive where they always did."""
    import threading

    from ultrastar.sources import songinfo
    started = threading.Event()
    release = threading.Event()

    def slow_lookup(artist, title, log=lambda m: None):
        started.set()
        release.wait(5)
        log("  (note: looked up)")
        return {"year": "1999", "genre": "Pop", "source": "test"}
    monkeypatch.setattr(songinfo, "lookup", slow_lookup)
    real_pitch = pipeline.track_pitch

    def pitch_waits_for_lookup(y, log):
        assert started.wait(5), "the lookup should already be running"
        release.set()
        return real_pitch(y, log)
    monkeypatch.setattr(pipeline, "track_pitch", pitch_waits_for_lookup)
    txt, logs = run(song)
    text = open(txt, encoding="utf-8").read()
    assert "#YEAR:1999" in text and "#GENRE:Pop" in text
    i = logs.index("  (note: looked up)")
    assert logs[i + 1].startswith("  year 1999, genre Pop (test)")
    assert any("Golden notes" in m for m in logs[:i])          # same place as before


def test_year_genre_lookup_failure_is_only_a_note(song, monkeypatch):
    from ultrastar.sources import songinfo

    def broken(artist, title, log=lambda m: None):
        raise OSError("offline")
    monkeypatch.setattr(songinfo, "lookup", broken)
    txt, logs = run(song)
    assert "  (year/genre lookup skipped: offline)" in logs
    assert os.path.isfile(txt)
