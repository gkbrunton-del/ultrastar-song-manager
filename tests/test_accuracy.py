"""Accuracy regression on real songs: generate() from the cached Demucs vocals
in "UltraStar Songs/.cache" against the hand-made reference chart in the song
folder ("<Name>.txt.orig", "<Name>.orig.txt" or "<Name> Good.txt"), scored
with compare.metrics and checked against tests/baselines/accuracy.json.

    python run_tests.py full                 # or: python -m pytest -m accuracy
    python -m pytest -m accuracy --update-baselines   # accept the new numbers

A song is used when its folder has the MP3, a reference chart, the lyrics the
app fetched (fetched_lyrics.lrc/.txt, so the run stays offline) and the
cached vocals from an earlier app run.  Whisper's words are cached next to
the vocals the first time (<song>...asr-<model>.json, needs faster-whisper,
about a minute per song on the GPU); after that a run takes seconds and
measures only our own code: alignment, notes, pitch, lines, quantizing.
A metric may drop at most TOLERANCE points below its baseline."""
import dataclasses
import glob
import importlib.util
import json
import os
import shutil

import pytest

from ultrastar import compare, core, pipeline
from ultrastar.core import Word

pytestmark = pytest.mark.accuracy

BASELINE = os.path.join(os.path.dirname(__file__), "baselines", "accuracy.json")
LAST_RUN = os.path.join(os.path.dirname(__file__), "baselines", "accuracy_last_run.json")
TOLERANCE = 3.0                    # percentage points
METRICS = ("word_recall", "within_015", "within_03", "pitch_exact", "pitch_within1")


def reference_chart(folder, name):
    for fn in (f"{name}.txt.orig", f"{name}.orig.txt", f"{name} Good.txt"):
        p = os.path.join(folder, fn)
        if os.path.isfile(p):
            return p
    return None


def songs():
    out = []
    root = core.DEFAULT_OUT
    for folder in sorted(glob.glob(os.path.join(root, "*"))):
        name = os.path.basename(folder)
        mp3 = os.path.join(folder, name + ".mp3")
        if name.startswith(".") or not os.path.isfile(mp3):
            continue
        ref = reference_chart(folder, name)
        lyr = next((p for p in (os.path.join(folder, "fetched_lyrics.lrc"),
                                os.path.join(folder, "fetched_lyrics.txt"))
                    if os.path.isfile(p)), None)
        vocals = pipeline.vocals_cache_path(mp3, root)
        why = ("no reference chart (.txt.orig / Good.txt)" if not ref else
               "no fetched_lyrics.lrc/.txt" if not lyr else
               "no cached Demucs vocals (generate the song once in the app)"
               if not os.path.isfile(vocals) else "")
        out.append(pytest.param(dict(name=name, mp3=mp3, ref=ref, lyrics=lyr, vocals=vocals),
                                id=name, marks=[pytest.mark.skip(reason=why)] if why else []))
    return out or [pytest.param(None, id="no-library",
                                marks=pytest.mark.skip(reason="no song library here"))]


def cached_transcribe(cache_path):
    """pipeline.transcribe, remembered in a JSON file next to the vocals."""
    real = pipeline.transcribe

    def run(vocals, opts, log, prompt=None):
        if os.path.isfile(cache_path):
            with open(cache_path, encoding="utf-8") as f:
                return [Word(**w) for w in json.load(f)]
        pytest.importorskip("faster_whisper")
        words = real(vocals, opts, log, prompt)
        with open(cache_path + ".part", "w", encoding="utf-8") as f:
            json.dump([dataclasses.asdict(w) for w in words], f)
        os.replace(cache_path + ".part", cache_path)
        return words
    return run


def cached_clips(cache_path):
    """pipeline.transcribe_clips (the second, lyric-free listen to wordless
    passages), remembered per set of passages in a JSON file."""
    real = pipeline.transcribe_clips

    def run(vocals, sr, regions, opts, log):
        key = ";".join(f"{a:.2f}-{b:.2f}" for a, b in regions)
        cache = load_json(cache_path)
        if key not in cache:
            if importlib.util.find_spec("faster_whisper") is None:
                return []
            cache[key] = [dataclasses.asdict(w)
                          for w in real(vocals, sr, regions, opts, log)]
            save_json(cache_path, cache)
        return [Word(**w) for w in cache[key]]
    return run


def place(src, dst):
    """Hard link (instant, no extra space) or copy, keeping the mtime."""
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    try:
        os.link(src, dst)
    except OSError:
        shutil.copy2(src, dst)


def load_json(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save_json(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(data, f, indent=1, sort_keys=True)
        f.write("\n")


@pytest.mark.parametrize("song", songs())
def test_accuracy_against_reference_chart(song, tmp_path, monkeypatch, update_baselines):
    pytest.importorskip("librosa")
    opts = core.Options(mp3=song["mp3"])            # the app's defaults
    # same cache key as the real song: name, size and mtime of the MP3
    src = tmp_path / "src" / os.path.basename(song["mp3"])
    out = tmp_path / "out"
    place(song["mp3"], str(src))
    stem = song["vocals"][:-len(".vocals.flac")]
    own_stem = pipeline.vocals_cache_path(str(src), str(out))[:-len(".vocals.flac")]
    place(song["vocals"], own_stem + ".vocals.flac")
    pitch = stem + f".pitch{pipeline.PITCH_CACHE_VERSION}.npz"
    if os.path.isfile(pitch):
        place(pitch, own_stem + f".pitch{pipeline.PITCH_CACHE_VERSION}.npz")
    monkeypatch.setattr(pipeline, "transcribe",
                        cached_transcribe(f"{stem}.asr-{opts.model}.json"))
    monkeypatch.setattr(pipeline, "transcribe_clips",
                        cached_clips(f"{stem}.clips-{opts.model}.json"))
    monkeypatch.setattr(pipeline, "fetch_lyrics",
                        lambda *a, **k: pytest.fail("accuracy runs stay offline"))
    artist, title = song["name"].split(" - ", 1)
    opts = dataclasses.replace(opts, mp3=str(src), out_dir=str(out), lyrics=song["lyrics"],
                               fetch_lyrics=False, artist=artist, title=title)
    logs = []
    txt = pipeline.generate(opts, log=logs.append)

    m = compare.metrics(song["ref"], txt)
    got = {k: round(m[k], 1) for k in METRICS if m[k] is not None}
    got["start_median"] = round(m["start_median"] or 0.0, 3)
    last = load_json(LAST_RUN)
    last[song["name"]] = got
    save_json(LAST_RUN, last)
    keep = os.path.join(os.path.dirname(LAST_RUN), "accuracy_charts")
    os.makedirs(keep, exist_ok=True)
    shutil.copyfile(txt, os.path.join(keep, song["name"] + ".txt"))   # to diff by eye

    base = load_json(BASELINE)
    if update_baselines or song["name"] not in base:
        base[song["name"]] = got
        save_json(BASELINE, base)
        if not update_baselines:
            pytest.skip(f"baseline recorded: {got}")
        return
    want = base[song["name"]]
    worse = [f"{k} {want[k]:.1f} -> {got.get(k, 0):.1f}" for k in METRICS
             if k in want and got.get(k, 0) < want[k] - TOLERANCE]
    assert not worse, (f"{song['name']} got less accurate: " + "; ".join(worse) +
                       ". If this is an intended trade-off, re-run with "
                       "--update-baselines and say why in the commit.")
    assert abs(got["start_median"]) < 0.25, f"timing drifted: {got['start_median']:+.2f}s"
