"""Handoff section 8, items 7-8, plus the chart loader and the CLI wiring."""
import os
import subprocess

import sys

import pytest

from ultrastar import audio, chart as ch, cli, core, metadata, pipeline


# --------------------------------------------------------------- 7. title ---
@pytest.mark.parametrize("title", ["Oasis - The masterplan", "Oasis – The masterplan",
                                   "Oasis — The masterplan", "oasis - The masterplan",
                                   "OASIS-The masterplan", "The masterplan"])
def test_clean_title(title):
    assert metadata.clean_title("Oasis", title) == "The masterplan"


def test_clean_title_keeps_title_that_is_only_artist():
    assert metadata.clean_title("Oasis", "Oasis") == "Oasis"


# ------------------------------------------------------ 8. demucs fallback ---
def test_separate_vocals_gpu_failure_falls_back_to_cpu(tmp_path, monkeypatch):
    monkeypatch.setattr(audio, "_torch_cuda_status", lambda: (True, "torch test"))
    calls = []

    def fake_run(cmd, **kw):
        calls.append(cmd)
        if "cuda" in cmd:
            return subprocess.CompletedProcess(cmd, 1, "", "CUDA out of memory")
        out = tmp_path / "htdemucs" / "song"
        out.mkdir(parents=True)
        (out / "vocals.wav").write_bytes(b"RIFF")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(audio.subprocess, "run", fake_run)
    logs = []
    res = audio.separate_vocals("song.mp3", str(tmp_path), logs.append)
    assert res and res.endswith("vocals.wav")
    assert len(calls) == 2 and "cuda" in calls[0] and "cpu" in calls[1]
    assert "--segment" in calls[0]
    assert any("GPU failed" in m for m in logs)


def test_separate_vocals_reads_demucs_output_as_utf8(tmp_path, monkeypatch):
    # cp1252 can't decode some bytes in Demucs's progress output; read it as
    # UTF-8 with errors replaced so the error text still reaches the log
    monkeypatch.setattr(audio, "_torch_cuda_status", lambda: (True, "torch test"))
    calls = []

    def fake_run(cmd, **kw):
        assert kw["encoding"] == "utf-8" and kw["errors"] == "replace"
        calls.append(cmd)
        if "cuda" in cmd:
            return subprocess.CompletedProcess(cmd, 1, "", "progress � CUDA error")
        out = tmp_path / "htdemucs" / "song"
        out.mkdir(parents=True)
        (out / "vocals.wav").write_bytes(b"RIFF")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(audio.subprocess, "run", fake_run)
    logs = []
    res = audio.separate_vocals("song.mp3", str(tmp_path), logs.append)
    assert res and res.endswith("vocals.wav")
    assert len(calls) == 2 and "cuda" in calls[0] and "cpu" in calls[1]
    assert any("GPU failed" in m and "CUDA error" in m for m in logs)


def test_separate_vocals_without_cuda_goes_straight_to_cpu(tmp_path, monkeypatch):
    monkeypatch.setattr(audio, "_torch_cuda_status", lambda: (False, "torch cpu"))
    calls = []
    monkeypatch.setattr(audio.subprocess, "run", lambda cmd, **kw: calls.append(cmd)
                        or subprocess.CompletedProcess(cmd, 1, "", "boom"))
    assert audio.separate_vocals("song.mp3", str(tmp_path), lambda m: None) is None
    assert len(calls) == 1 and "cpu" in calls[0]


# ------------------------------------------------------ chart loader (preview) ---
CHART = """﻿#TITLE:The masterplan
#ARTIST:Oasis
#MP3:Oasis - The masterplan.mp3
#BPM:300,5
#GAP:1500
: 0 4 12 Dear
: 4 2 14  friend
- 8
* 10 8 16 Hey
F 20 2 0  rap
E
: 99 1 1 ignored after E
"""


def test_load_ultrastar(tmp_path):
    p = tmp_path / "chart.txt"
    p.write_text(CHART, encoding="utf-8")
    c = ch.load_ultrastar(str(p))
    assert [n["text"] for n in c["notes"]] == ["Dear", " friend", "Hey", " rap"]
    bl = 15 / 300.5                                   # BOM, comma decimal BPM
    assert c["notes"][2]["start"] == pytest.approx(1.5 + 10 * bl)
    assert c["notes"][2]["end"] == pytest.approx(1.5 + 18 * bl)
    assert c["cuts"] == [pytest.approx(1.5 + 8 * bl)]
    assert [l[2] for l in c["lines"]] == ["Dear friend", "Hey rap"]
    assert c["mp3"].endswith("Oasis - The masterplan.mp3")


def test_load_ultrastar_cp1252_and_missing_bpm(tmp_path):
    p = tmp_path / "old.txt"
    p.write_bytes("#TITLE:Caf\xe9\n#BPM:200\n#GAP:0\n: 0 2 3 caf\xe9\nE\n".encode("cp1252"))
    assert ch.load_ultrastar(str(p))["notes"][0]["text"] == "café"
    bad = tmp_path / "bad.txt"
    bad.write_text("just some lyrics\n", encoding="utf-8")
    with pytest.raises(ValueError, match="#BPM"):
        ch.load_ultrastar(str(bad))


# -------------------------------------------------------------------- CLI ---
def run_main(monkeypatch, *argv):
    monkeypatch.setattr(sys, "argv", ["ultrastar_song_manager.py", *argv])
    return cli.main()


def test_cli_flags_reach_options(monkeypatch):
    seen = []
    monkeypatch.setattr(cli, "generate", lambda o, log=print: seen.append(o) or "x.txt")
    run_main(monkeypatch, "song.mp3", "--no-synced", "--no-snap")
    run_main(monkeypatch, "song.mp3")
    assert (seen[0].use_synced, seen[0].snap_key) == (False, False)
    assert (seen[1].use_synced, seen[1].snap_key) == (True, True)


def test_cli_preview_existing_file(monkeypatch):
    got = []
    monkeypatch.setattr(cli, "show_preview", lambda c, ref=None, master=None: got.append((c, ref)))
    monkeypatch.setattr(cli, "generate", lambda *a, **k: pytest.fail("must not generate"))
    run_main(monkeypatch, "--preview", "a.txt", "--ref", "good.txt")
    assert got == [("a.txt", "good.txt")]


def test_cli_generate_then_preview(monkeypatch):
    got = []
    monkeypatch.setattr(cli, "show_preview", lambda c, ref=None, master=None: got.append((c, ref)))
    monkeypatch.setattr(cli, "generate", lambda o, log=print: "out/x.txt")
    run_main(monkeypatch, "song.mp3", "--preview")
    assert got == [("out/x.txt", None)]


def test_cli_without_mp3_or_preview_errors(monkeypatch):
    with pytest.raises(SystemExit):
        run_main(monkeypatch, "--no-snap")


# --------------------------------------------------- generate() option wiring ---
def test_no_synced_ignores_lrc_timestamps(tmp_path, monkeypatch):
    """--no-synced must drop the windows of a user .lrc before alignment."""
    lrc = tmp_path / "l.lrc"
    lrc.write_text("[00:01.00]a b\n[00:03.00]c d\n[00:05.00]e f\n[00:07.00]g h\n",
                   encoding="utf-8")
    got = {}

    class Stop(Exception):
        pass

    def fake_align(lines, asr, act, end, extras, windows, log, stats=None):
        got["windows"] = windows
        raise Stop

    import types
    import numpy as np
    fake_librosa = types.SimpleNamespace(load=lambda *a, **k: (np.zeros(core.SR * 10), core.SR))
    monkeypatch.setitem(sys.modules, "librosa", fake_librosa)
    monkeypatch.setattr(pipeline, "read_tags", lambda p: {})
    monkeypatch.setattr(pipeline, "estimate_bpm", lambda *a: 300.0)
    n = 1000
    monkeypatch.setattr(pipeline, "track_pitch", lambda y, log: (np.arange(n) * core.HOP_S,
                                                            np.full(n, 60.0), np.ones(n, bool)))
    monkeypatch.setattr(pipeline, "activity_mask", lambda *a: None)
    monkeypatch.setattr(pipeline, "transcribe", lambda *a, **k: [core.Word("a", 1, 1.2)])
    monkeypatch.setattr(pipeline, "align_lyrics", fake_align)
    for synced in (True, False):
        o = core.Options(mp3=str(tmp_path / "A - T.mp3"), lyrics=str(lrc), use_demucs=False,
                       use_synced=synced, out_dir=str(tmp_path))
        with pytest.raises(Stop):
            pipeline.generate(o, log=lambda m: None)
        assert (got["windows"] is not None) == synced


def test_cli_keep_backing(monkeypatch):
    seen = []
    monkeypatch.setattr(cli, "generate", lambda o, log=print: seen.append(o) or "x.txt")
    run_main(monkeypatch, "song.mp3", "--keep-backing")
    run_main(monkeypatch, "song.mp3")
    assert seen[0].keep_backing is True and seen[1].keep_backing is False


def test_vocals_cache_roundtrip(tmp_path):
    import os
    import numpy as np
    import soundfile as sf
    from ultrastar import pipeline
    mp3 = tmp_path / "Artist - Song.mp3"
    mp3.write_bytes(b"x" * 100)
    p1 = pipeline.vocals_cache_path(str(mp3), str(tmp_path))
    assert p1.startswith(str(tmp_path / ".cache")) and p1.endswith(".vocals.flac")
    src = tmp_path / "vocals.wav"
    sf.write(str(src), np.zeros(2205), 22050)
    pipeline.save_vocals_cache(str(src), p1, print)
    assert os.path.isfile(p1)
    mp3.write_bytes(b"y" * 200)                  # a different file: new key
    assert pipeline.vocals_cache_path(str(mp3), str(tmp_path)) != p1


def test_punctuation_only_whisper_words_are_not_kept():
    from ultrastar import align
    from ultrastar.core import Word
    asr = [Word("a", 1.0, 1.3, prob=0.9), Word("..", 2.0, 2.3, prob=0.9),
           Word("b", 3.0, 3.3, prob=0.9)]
    words = align.align_lyrics([["a", "b"]], asr, None, 10.0)
    assert [w.text for w in words] == ["a", "b"]


def test_cli_no_force_align(monkeypatch):
    seen = []
    monkeypatch.setattr(cli, "generate", lambda o, log=print: seen.append(o) or "x.txt")
    run_main(monkeypatch, "song.mp3", "--no-force-align")
    run_main(monkeypatch, "song.mp3")
    assert [o.force_align for o in seen] == [False, True]


def test_cli_no_freestyle_adlibs(monkeypatch):
    seen = []
    monkeypatch.setattr(cli, "generate", lambda o, log=print: seen.append(o) or "x.txt")
    run_main(monkeypatch, "song.mp3", "--no-freestyle-adlibs")
    run_main(monkeypatch, "song.mp3")
    assert [o.freestyle_adlibs for o in seen] == [False, True]


def test_demucs_vocals_written_count_even_if_demucs_exits_with_an_error(tmp_path, monkeypatch):
    """Demucs reached 100% on the GPU and wrote the vocals, then exited
    non-zero: that is not a failed separation (no second run on the CPU), and
    the log shows the real error, not the progress bar."""
    import subprocess
    import types

    from ultrastar import audio
    runs = []

    def fake_run(cmd, **kw):
        runs.append(cmd)
        d = tmp_path / "htdemucs" / "song"
        d.mkdir(parents=True, exist_ok=True)
        (d / "vocals.wav").write_bytes(b"RIFF....")
        bar = "100%|" + "#" * 70 + "| 324.0/324.0 [00:28<00:00, 11.39seconds/s]"
        return types.SimpleNamespace(returncode=1, stdout="",
                                     stderr=bar + "\nRuntimeError: CUDA error at exit\n" + bar)
    monkeypatch.setattr(subprocess, "run", fake_run)
    monkeypatch.setattr(audio, "_torch_cuda_status", lambda: (True, "cuda"))
    logs = []
    got = audio.separate_vocals("song.mp3", str(tmp_path), logs.append)
    assert got and got.endswith("vocals.wav") and len(runs) == 1
    note = next(m for m in logs if "exited with code 1" in m)
    assert "CUDA error at exit" in note and "seconds/s" not in note


def test_demucs_failure_log_shows_the_error_not_the_progress_bar(tmp_path, monkeypatch):
    import subprocess
    import types

    from ultrastar import audio
    bar = "100%|####| 324.0/324.0 [00:28<00:00, 11.39seconds/s]"
    monkeypatch.setattr(subprocess, "run", lambda cmd, **kw: types.SimpleNamespace(
        returncode=1, stdout="", stderr=bar + "\nOSError: no space left\n" + bar))
    monkeypatch.setattr(audio, "_torch_cuda_status", lambda: (False, "cpu only"))
    logs = []
    assert audio.separate_vocals("song.mp3", str(tmp_path), logs.append) is None
    fail = next(m for m in logs if "failed (exit code 1)" in m)
    assert fail.endswith("OSError: no space left") and "seconds/s" not in fail


def test_cli_no_relisten(monkeypatch):
    seen = []
    monkeypatch.setattr(cli, "generate", lambda o, log=print: seen.append(o) or "x.txt")
    run_main(monkeypatch, "song.mp3", "--no-relisten")
    run_main(monkeypatch, "song.mp3")
    assert [o.relisten for o in seen] == [False, True]


def test_relisten_fills_a_skipped_stretch_and_caches_it(tmp_path, monkeypatch):
    """Whisper skipped 44-60 s of singing (Sunshine on Leith): that stretch is
    transcribed again on its own; a re-run reuses the clip result."""
    import numpy as np
    from ultrastar.core import Word
    act = np.zeros(int(70 / core.HOP_S), dtype=bool)
    act[int(43 / core.HOP_S):int(62 / core.HOP_S)] = True
    asr = [Word("touched", 42.9, 43.4), Word("it", 43.4, 44.7)]
    asr += [Word(t, 44.7, 44.7) for t in "my heart was broken".split()]   # copied, not heard
    asr += [Word("Thank", 59.9, 60.5)]
    calls = []

    def clips(y, sr, regions, opts, log):
        calls.append(regions)
        return [Word("my", 47.5, 48.0), Word("tears", 48.0, 49.0)]
    monkeypatch.setattr(pipeline, "transcribe_clips", clips)
    pc = str(tmp_path / f"song.1.2.pitch{pipeline.PITCH_CACHE_VERSION}.npz")
    logs = []
    opts = core.Options(mp3="x.mp3")
    out = pipeline.relisten(asr, None, act, 70.0, opts, logs.append, pc)
    assert [w.text for w in out] == ["touched", "it", "my", "tears", "Thank"]
    assert calls == [[(44.7, 59.9)]]
    assert any("dropped 4 Whisper words" in m for m in logs)
    again = pipeline.relisten(asr, None, act, 70.0, opts, logs.append, pc)
    assert [w.text for w in again] == [w.text for w in out] and len(calls) == 1
    # nothing skipped: Whisper isn't asked again
    assert pipeline.relisten(asr[:2], None, act[:int(44 / core.HOP_S)], 44.0, opts,
                             logs.append, pc) == asr[:2]
    assert len(calls) == 1


def test_cli_pitch_step_settings(monkeypatch):
    seen = []
    monkeypatch.setattr(cli, "generate", lambda o, log=print: seen.append(o) or "x.txt")
    run_main(monkeypatch, "song.mp3", "--split-semitones", "3", "--min-step", "0.2")
    run_main(monkeypatch, "song.mp3")
    assert [(o.split_semitones, o.min_step_s) for o in seen] == [(3.0, 0.2), (2.0, 0.15)]


def test_a_library_song_is_generated_in_its_own_folder(tmp_path):
    """Generate on a song whose folder or chart has another name replaces that
    chart, not a new 'Artist - Title' folder with a second mp3 (M1)."""
    lib = tmp_path / "lib"
    folder = lib / "Beatles - Help (Remastered 2011)"
    folder.mkdir(parents=True)
    mp3 = folder / "help.mp3"
    mp3.write_bytes(b"music")
    o = core.Options(mp3=str(mp3), out_dir=str(lib), artist="Beatles", title="Help",
                     out_folder=str(folder), chart_name="Beatles - Help Good")
    assert pipeline.song_folder(o) == (str(folder), "Beatles - Help Good")
    o2 = core.Options(mp3=str(mp3), out_dir=str(lib), artist="AC/DC", title="T?")
    assert pipeline.song_folder(o2) == (str(lib / "AC_DC - T_"), "AC_DC - T_")
    # the folder's own mp3 is used where it is: nothing copied
    assert pipeline.place_mp3(str(mp3), str(folder), "Beatles - Help Good") == str(mp3)
    assert sorted(os.listdir(folder)) == ["help.mp3"]


def test_a_different_mp3_never_overwrites_the_library_copy_in_place(tmp_path, monkeypatch):
    """Generator tab with an mp3 from elsewhere for a song already in the
    library: the old mp3 goes to the bin first (M2); the same file isn't copied."""
    from ultrastar import library
    out = tmp_path / "A - B"
    out.mkdir()
    (out / "A - B.mp3").write_bytes(b"old music")
    src = tmp_path / "new.mp3"
    src.write_bytes(b"old music")
    trashed = []
    monkeypatch.setattr(library, "send_to_trash", lambda p: trashed.append(
        (os.path.basename(p), open(p, "rb").read())) or os.remove(p))
    logs = []
    assert pipeline.place_mp3(str(src), str(out), "A - B", logs.append) == str(out / "A - B.mp3")
    assert trashed == [] and logs == []                      # identical: left alone
    st = os.stat(src)
    src.write_bytes(b"new music")                            # same size...
    os.utime(src, ns=(st.st_atime_ns, st.st_mtime_ns))      # ...and time: a fast PC (CI)
    pipeline.place_mp3(str(src), str(out), "A - B", logs.append)
    assert trashed == [("A - B.mp3", b"old music")]
    assert (out / "A - B.mp3").read_bytes() == b"new music"
    assert sorted(os.listdir(out)) == ["A - B.mp3"] and "different file" in logs[0]


def test_a_stuck_demucs_is_stopped(tmp_path, monkeypatch):
    """Demucs runs with a time limit (L5): a hang gives the full mix, not a
    run that never ends."""
    monkeypatch.setattr(audio, "_torch_cuda_status", lambda: (False, "cpu only"))
    seen = {}

    def fake_run(cmd, **kw):
        seen["timeout"] = kw.get("timeout")
        raise subprocess.TimeoutExpired(cmd, kw.get("timeout"))
    monkeypatch.setattr(audio.subprocess, "run", fake_run)
    logs = []
    assert audio.separate_vocals("song.mp3", str(tmp_path), logs.append) is None
    assert seen["timeout"] == audio.DEMUCS_TIMEOUT_S["CPU"]
    assert any("still running after" in m for m in logs)
