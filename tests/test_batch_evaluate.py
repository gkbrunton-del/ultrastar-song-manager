"""batch_evaluate.py: the overnight accuracy run uses the app's own pipeline and
never writes into the song library."""
import importlib.util
import json
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(ROOT, "batch_evaluate.py")

CHART = "#TITLE:Song{i}\n#ARTIST:Band\n#LANGUAGE:English\n#MP3:song.mp3\n#BPM:300\n#GAP:1000\n" + "".join(
    f": {b * 4} 3 {b % 5} w{b}\n" + ("- 0\n" if b % 6 == 5 else "") for b in range(48)) + "E\n"


def load():
    spec = importlib.util.spec_from_file_location("batch_evaluate", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def library(tmp_path, n=2):
    lib = tmp_path / "lib"
    for i in range(n):
        d = lib / f"Band - Song{i}"
        d.mkdir(parents=True)
        (d / f"Band - Song{i}.txt").write_text(CHART.format(i=i), encoding="utf-8")
        (d / "song.mp3").write_bytes(b"\0" * 64)
    return lib


def test_scores_with_the_package_not_the_old_standalone_script():
    src = open(SCRIPT, encoding="utf-8").read()
    assert "from ultrastar import score" in src
    assert "import ultrastar_maker" not in src and "import compare_ultrastar" not in src


def test_fake_run_end_to_end_leaves_library_untouched(tmp_path):
    lib, out = library(tmp_path), tmp_path / "out"
    before = sorted((p, p.stat().st_size, p.stat().st_mtime) for p in lib.rglob("*"))
    env = dict(os.environ, USMAKER_FAKE="1")
    r = subprocess.run([sys.executable, SCRIPT, str(lib), "--out", str(out), "--n", "2",
                        "--variants", "default,curated"], env=env, capture_output=True,
                       text=True, timeout=120)
    assert r.returncode == 0, r.stdout + r.stderr
    rows = [json.loads(ln) for ln in open(out / "results.jsonl", encoding="utf-8")]
    assert len(rows) == 4 and all(x["status"] == "ok" for x in rows)
    assert all(x["library_unchanged"] for x in rows)
    assert (out / "summary.md").exists() and (out / "results.csv").exists()
    assert sorted((p, p.stat().st_size, p.stat().st_mtime) for p in lib.rglob("*")) == before


def test_out_folder_inside_library_is_refused(tmp_path):
    lib = library(tmp_path, 1)
    r = subprocess.run([sys.executable, SCRIPT, str(lib), "--out", str(lib / "eval")],
                       capture_output=True, text=True, timeout=60)
    assert r.returncode != 0 and "outside the song library" in (r.stdout + r.stderr)


def test_generate_current_calls_pipeline_and_shares_cache(tmp_path, monkeypatch):
    be = load()
    from ultrastar import pipeline
    seen = {}

    def fake_generate(opts, log=print):
        seen["opts"] = opts
        cache = os.path.join(opts.out_dir, ".cache")
        os.makedirs(cache, exist_ok=True)
        if not os.path.exists(os.path.join(cache, "v.vocals.flac")):
            open(os.path.join(cache, "v.vocals.flac"), "wb").write(b"vocals")
            seen["separated"] = seen.get("separated", 0) + 1
        folder = os.path.join(opts.out_dir, "Band - Song")
        os.makedirs(folder, exist_ok=True)
        for fn in ("Band - Song.txt", "Band - Song.mp3", "Band - Song.mp4", "Band - Song [CO].jpg"):
            open(os.path.join(folder, fn), "w").write("x")
        return os.path.join(folder, "Band - Song.txt")

    monkeypatch.setattr(pipeline, "generate", fake_generate)
    song = dict(id="s1", audio=str(tmp_path / "lib" / "a.mp3"), folder=str(tmp_path / "lib"),
                title="Song", artist="Band")
    job = dict(model="small", demucs=True)
    out = tmp_path / "out"
    for variant in ("default", "noforce"):
        run_dir = out / "runs" / variant / "s1"
        run_dir.mkdir(parents=True)
        txt = be.generate_current(song, str(run_dir), "", "en", be.VARIANTS[variant],
                                  job, str(out), print)
        assert os.listdir(os.path.dirname(txt)) == ["Band - Song.txt"]   # media removed
        assert not (run_dir / ".cache").exists()
    assert seen["separated"] == 1                                    # second variant reused it
    assert (out / "cache" / "s1" / "v.vocals.flac").exists()
    o = seen["opts"]
    assert o.force_align is False and o.snap_key is True and o.model == "small"
    assert o.use_demucs is True and o.language == "en"
