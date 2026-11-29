#!/usr/bin/env python3
"""Overnight accuracy test: run the current generator (ultrastar.pipeline.generate,
the same code as the app) on random songs from your library and score each result
against the curated chart already in that song's folder (ultrastar.score).

    python batch_evaluate.py "G:\\Songs" --out "C:\\dev\\ultrastar_eval" --n 60

Your song library is READ-ONLY to this script:
  * the output folder must be outside the song library (checked before starting);
  * nothing is written into song folders - generated charts, logs, separated
    vocals and fetched lyrics all go under --out;
  * every song folder is fingerprinted (file names, sizes, times + SHA-256 of the
    curated .txt) before and after each run; any change stops the whole run.

It can be stopped (Ctrl+C) and restarted with the same command: finished runs are
skipped.  Each run happens in its own process with a time limit, so one bad song
cannot end the night.

Variants (--variants, comma separated):
  default   the app's settings: online lyrics (time-synced when available), key
            snapping, forced alignment, ad-lib freestyle, wordless-singing fill
  nosnap    as default, key snapping off            -> does snapping help?
  plain     as default, plain lyrics only           -> do synced lyrics help?
  curated   the curated chart's own lyrics as input -> upper bound (no lyric errors)
  noforce   as default, forced alignment off        -> does forced alignment help?
            (not in the default list)
Separated vocals and the pitch track are cached per song (in <out>/cache), so
extra variants only cost the Whisper + alignment time.  Copies of the audio,
video and cover in each generated folder are removed after scoring to save space.

Results: results.csv (one row per song and variant), summary.md (averages, paired
variant comparisons, worst songs).  Rebuild them any time with --summary.
"""
import argparse
import csv
import hashlib
import json
import os
import random
import re
import shutil
import statistics as st
import subprocess
import sys
import time
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from ultrastar import score as cu  # noqa: E402

AUDIO_EXT = (".mp3", ".ogg", ".m4a", ".flac", ".wav", ".opus", ".aac")
VARIANTS = {
    "default": dict(),
    "nosnap": dict(snap_key=False),
    "plain": dict(use_synced=False),
    "curated": dict(curated_lyrics=True),
    "noforce": dict(force_align=False),
}
MEDIA_EXT = (".mp3", ".ogg", ".m4a", ".flac", ".wav", ".mp4", ".avi", ".mkv", ".webm",
             ".jpg", ".jpeg", ".png")
HEADLINE = ["agreement", "words_found", "start_within_03", "start_abs_median_s",
            "coverage", "precision", "pitch_exact", "pitch_within1", "pitch_within2"]


# --------------------------------------------------------------------------
# safety
# --------------------------------------------------------------------------
def real(p):
    return os.path.normcase(os.path.realpath(os.path.abspath(p)))


def inside(child, parent):
    try:
        return os.path.commonpath([real(child), real(parent)]) == real(parent)
    except ValueError:              # different drives on Windows
        return False


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def fingerprint(folder, curated):
    entries = []
    for root, dirs, files in os.walk(folder):
        for fn in sorted(files):
            p = os.path.join(root, fn)
            try:
                s = os.stat(p)
                entries.append((os.path.relpath(p, folder), s.st_size, int(s.st_mtime)))
            except OSError:
                pass
    return dict(files=sorted(entries), curated_sha=sha256(curated))


def keep_awake(on=True):
    if os.name != "nt":
        return
    try:
        import ctypes
        ES_CONTINUOUS, ES_SYSTEM_REQUIRED = 0x80000000, 0x00000001
        ctypes.windll.kernel32.SetThreadExecutionState(
            ES_CONTINUOUS | (ES_SYSTEM_REQUIRED if on else 0))
    except Exception:
        pass


# --------------------------------------------------------------------------
# finding songs
# --------------------------------------------------------------------------
def candidate_dirs(root):
    for d, _dirs, files in os.walk(root):
        if any(f.lower().endswith(".txt") for f in files):
            yield d


def check_song(folder):
    """-> dict(folder, txt, audio, artist, title, language) or (None, reason)."""
    files = os.listdir(folder)
    charts = []
    for f in files:
        if f.lower().endswith(".txt"):
            p = os.path.join(folder, f)
            try:
                head = cu.read_text(p)[:4000]
            except OSError:
                continue
            if re.search(r"(?m)^#BPM:", head) and re.search(r"(?m)^#TITLE:", head):
                charts.append(p)
    if len(charts) != 1:
        return None, f"{len(charts)} charts"
    txt = charts[0]
    try:
        ref = cu.parse(txt)
    except Exception as e:
        return None, f"unreadable: {e}"
    if ref["duet"]:
        return None, "duet"
    if ref["relative"]:
        return None, "relative format"
    if len(ref["notes"]) < 40:
        return None, "too few notes"
    hdr = ref["header"]
    audio = None
    for key in ("AUDIO", "MP3"):
        if hdr.get(key):
            p = os.path.join(folder, hdr[key])
            if os.path.isfile(p):
                audio = p
                break
    if audio is None:
        found = [f for f in files if f.lower().endswith(AUDIO_EXT)]
        if len(found) == 1:
            audio = os.path.join(folder, found[0])
    if audio is None:
        return None, "no audio"
    return dict(folder=folder, txt=txt, audio=audio, artist=hdr.get("ARTIST", ""),
                title=hdr.get("TITLE", ""), language=hdr.get("LANGUAGE", "")), "ok"


def song_id(folder):
    base = re.sub(r"[^\w\- ]", "_", os.path.basename(folder.rstrip("\\/")))[:60].strip()
    return f"{base}_{hashlib.md5(real(folder).encode()).hexdigest()[:6]}"


def select_songs(root, n, seed, log):
    dirs = sorted(candidate_dirs(root))
    log(f"{len(dirs)} folders with .txt files under {root}")
    random.Random(seed).shuffle(dirs)
    chosen, skipped = [], {}
    for d in dirs:
        info, why = check_song(d)
        if info:
            info["id"] = song_id(d)
            chosen.append(info)
            if len(chosen) >= n:
                break
        else:
            skipped[why] = skipped.get(why, 0) + 1
    log(f"selected {len(chosen)} songs; skipped while looking: {skipped}")
    return chosen


# --------------------------------------------------------------------------
# one run (in a child process)
# --------------------------------------------------------------------------
LANG_CODES = {"english": "en", "german": "de", "deutsch": "de", "spanish": "es",
              "french": "fr", "italian": "it", "portuguese": "pt", "dutch": "nl",
              "polish": "pl", "swedish": "sv", "japanese": "ja", "korean": "ko"}


def worker(job_path):
    job = json.load(open(job_path, encoding="utf-8"))
    song, variant, out = job["song"], job["variant"], job["out"]
    logf = open(job["log"], "w", encoding="utf-8")

    def log(msg):
        logf.write(str(msg) + "\n")
        logf.flush()

    res = dict(id=song["id"], variant=variant, artist=song["artist"], title=song["title"],
               folder=song["folder"], status="error")
    t0 = time.time()
    try:
        before = fingerprint(song["folder"], song["txt"])
        if before["curated_sha"] != song["sha"]:
            raise RuntimeError("curated chart changed since selection - not touching it")
        ref = cu.parse(song["txt"])
        run_dir = os.path.join(out, "runs", variant, song["id"])
        if inside(run_dir, song["folder"]):
            raise RuntimeError("refusing to write inside a song folder")
        os.makedirs(run_dir, exist_ok=True)
        cfg = VARIANTS[variant]
        lyrics = ""
        if cfg.get("curated_lyrics"):
            lyrics = os.path.join(run_dir, "curated_lyrics.txt")
            with open(lyrics, "w", encoding="utf-8") as f:
                f.write("\n".join(cu.lyric_lines(ref["notes"])) + "\n")
        lang = LANG_CODES.get(song["language"].strip().lower(), job["language"])

        if os.environ.get("USMAKER_FAKE"):            # test hook: no audio processing
            gen_txt = fake_generate(song, run_dir, variant)
        else:
            gen_txt = generate_current(song, run_dir, lyrics, lang, cfg, job, out, log)

        if inside(gen_txt, song["folder"]):
            raise RuntimeError("generated file landed in the song folder")
        res.update(cu.compare(ref, cu.parse(gen_txt)))
        res["generated"] = gen_txt
        res["worst"] = [[round(t, 1), round(d, 2), w] for t, d, w in cu.worst_words(ref, cu.parse(gen_txt), 5)]
        keys = [l for l in open(job["log"], encoding="utf-8").read().splitlines() if l.startswith("Key:")]
        res["key_log"] = keys[0] if keys else ""
        res["status"] = "ok"
    except Exception as e:
        res["error"] = f"{type(e).__name__}: {e}"
        log(traceback.format_exc())
    finally:
        after = fingerprint(song["folder"], song["txt"]) if os.path.isdir(song["folder"]) else None
        res["library_unchanged"] = after is not None and after == before if "before" in locals() else None
        res["seconds"] = round(time.time() - t0, 1)
        logf.close()
        with open(job["result"], "w", encoding="utf-8") as f:
            json.dump(res, f)


def generate_current(song, run_dir, lyrics, lang, cfg, job, out, log):
    """One run of the app's own generator into run_dir -> the generated .txt.
    The song's separated vocals and pitch track are shared between variants
    through <out>/cache/<id> (hard links where possible)."""
    from ultrastar import pipeline
    from ultrastar.core import Options
    opts = Options(
        mp3=song["audio"], out_dir=run_dir, lyrics=lyrics, title=song["title"],
        artist=song["artist"], language=lang, model=job["model"],
        use_demucs=job["demucs"], snap_key=cfg.get("snap_key", True),
        use_synced=cfg.get("use_synced", True), force_align=cfg.get("force_align", True))
    shared = os.path.join(out, "cache", song["id"])
    local = os.path.join(run_dir, ".cache")
    share_files(shared, local)
    gen_txt = pipeline.generate(opts, log)
    share_files(local, shared)
    shutil.rmtree(local, ignore_errors=True)
    shutil.rmtree(os.path.join(run_dir, ".work"), ignore_errors=True)
    folder = os.path.dirname(gen_txt)
    if inside(folder, run_dir) and not inside(folder, song["folder"]):
        for fn in os.listdir(folder):
            if fn.lower().endswith(MEDIA_EXT):
                os.remove(os.path.join(folder, fn))
    return gen_txt


def share_files(src, dst):
    """Make every file in src also appear in dst (hard link, else copy)."""
    if not os.path.isdir(src):
        return
    os.makedirs(dst, exist_ok=True)
    for fn in os.listdir(src):
        s, d = os.path.join(src, fn), os.path.join(dst, fn)
        if not os.path.isfile(s) or os.path.exists(d):
            continue
        try:
            os.link(s, d)
        except OSError:
            shutil.copyfile(s, d)


def fake_generate(song, run_dir, variant):
    """Test hook: perturb the curated chart instead of running the pipeline."""
    import shutil
    dst = os.path.join(run_dir, "fake.txt")
    shutil.copyfile(song["txt"], dst)
    txt = cu.read_text(dst)
    shift = {"default": 1, "nosnap": 2}.get(variant, 0)
    lines = []
    for ln in txt.splitlines():
        if ln[:2] in (": ", "* "):
            p = ln.split(" ", 4)
            p[3] = str(int(p[3]) + 12 + (shift if int(p[1]) % 3 == 0 else 0))
            ln = " ".join(p)
        lines.append(ln)
    open(dst, "w", encoding="utf-8").write("\n".join(lines))
    return dst


# --------------------------------------------------------------------------
# orchestration
# --------------------------------------------------------------------------
def load_results(out):
    path = os.path.join(out, "results.jsonl")
    rows = []
    if os.path.exists(path):
        for ln in open(path, encoding="utf-8"):
            ln = ln.strip()
            if ln:
                try:
                    rows.append(json.loads(ln))
                except json.JSONDecodeError:
                    pass
    latest = {}
    for r in rows:                      # a retry overrides an earlier failure
        latest[(r["id"], r["variant"])] = r
    return latest


def run_all(args):
    out = os.path.abspath(args.out)
    if inside(out, args.songs) or inside(args.songs, out):
        sys.exit(f"--out must be outside the song library (got {out})")
    os.makedirs(out, exist_ok=True)
    for sub in ("logs", "jobs", "runs", "cache"):
        os.makedirs(os.path.join(out, sub), exist_ok=True)
    mainlog = open(os.path.join(out, "batch.log"), "a", encoding="utf-8")

    def log(msg):
        line = time.strftime("%H:%M:%S ") + str(msg)
        print(line, flush=True)
        mainlog.write(line + "\n")
        mainlog.flush()

    sel_path = os.path.join(out, "selection.json")
    if os.path.exists(sel_path) and not args.reselect:
        songs = json.load(open(sel_path, encoding="utf-8"))
        log(f"resuming with {len(songs)} songs from selection.json")
    else:
        songs = select_songs(args.songs, args.n, args.seed, log)
        for s in songs:
            s["sha"] = sha256(s["txt"])
        json.dump(songs, open(sel_path, "w", encoding="utf-8"), indent=1)

    variants = [v.strip() for v in args.variants.split(",") if v.strip()]
    bad = [v for v in variants if v not in VARIANTS]
    if bad:
        sys.exit(f"unknown variants {bad}; choose from {list(VARIANTS)}")
    done = load_results(out)
    todo = [(s, v) for s in songs for v in variants
            if (s["id"], v) not in done or (args.retry_failed and done[(s["id"], v)]["status"] != "ok")]
    log(f"{len(todo)} runs to do ({len(songs)} songs x {variants}), "
        f"{len(songs) * len(variants) - len(todo)} already done")
    keep_awake(True)
    t_start, finished = time.time(), 0
    try:
        for s, v in todo:
            job = dict(song=s, variant=v, out=out, model=args.model, demucs=not args.no_demucs,
                       language=args.language,
                       log=os.path.join(out, "logs", f"{s['id']}__{v}.log"),
                       result=os.path.join(out, "jobs", f"{s['id']}__{v}.result.json"))
            jp = os.path.join(out, "jobs", f"{s['id']}__{v}.json")
            json.dump(job, open(jp, "w", encoding="utf-8"))
            if os.path.exists(job["result"]):
                os.remove(job["result"])
            log(f"[{finished + 1}/{len(todo)}] {s['artist']} - {s['title']}  ({v})")
            t0 = time.time()
            try:
                subprocess.run([sys.executable, os.path.abspath(__file__), "--worker", jp],
                               timeout=args.timeout)
                res = json.load(open(job["result"], encoding="utf-8"))
            except subprocess.TimeoutExpired:
                res = dict(id=s["id"], variant=v, artist=s["artist"], title=s["title"],
                           folder=s["folder"], status="timeout", seconds=args.timeout)
            except (OSError, json.JSONDecodeError) as e:
                res = dict(id=s["id"], variant=v, artist=s["artist"], title=s["title"],
                           folder=s["folder"], status="crashed", error=str(e))
            with open(os.path.join(out, "results.jsonl"), "a", encoding="utf-8") as f:
                f.write(json.dumps(res) + "\n")
            finished += 1
            msg = f"   -> {res['status']}"
            if res["status"] == "ok":
                msg += f"  agreement {res.get('agreement')}%  words {res.get('words_found')}%  " \
                       f"timing<0.3s {res.get('start_within_03')}%"
            elif res.get("error"):
                msg += "  " + res["error"][:200]
            eta = (time.time() - t_start) / finished * (len(todo) - finished)
            log(f"{msg}   ({time.time() - t0:.0f}s, about {eta / 60:.0f} min left)")
            if res.get("library_unchanged") is False:
                log("SAFETY STOP: the song folder changed during a run. Nothing else will run. "
                    f"Check {s['folder']}")
                break
    except KeyboardInterrupt:
        log("stopped by user - run the same command again to continue")
    finally:
        keep_awake(False)
    write_summary(out, variants, log)


# --------------------------------------------------------------------------
# summary
# --------------------------------------------------------------------------
def write_summary(out, variants=None, log=print):
    res = load_results(out)
    if not res:
        log("no results yet")
        return
    rows = sorted(res.values(), key=lambda r: (r.get("artist", ""), r.get("title", ""), r["variant"]))
    variants = variants or sorted({r["variant"] for r in rows})
    cols = ["variant", "status", "artist", "title", "seconds"] + HEADLINE + [
        "ref_notes", "gen_notes", "ref_cont", "gen_cont", "start_median_s", "start_abs_p90_s",
        "first_note_offset_s", "last_note_offset_s", "pitch_offset_median", "key_log",
        "library_unchanged", "error", "folder", "generated"]
    with open(os.path.join(out, "results.csv"), "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)

    ok = {v: {r["id"]: r for r in rows if r["variant"] == v and r["status"] == "ok"} for v in variants}
    L = ["# UltraStar Song Manager batch evaluation (current pipeline)", "",
         f"{len({r['id'] for r in rows})} songs, {len(rows)} runs, "
         f"{sum(r['status'] == 'ok' for r in rows)} succeeded.", ""]
    changed = [r for r in rows if r.get("library_unchanged") is False]
    L.append("**Library safety check: " + ("FAILED for " + ", ".join(r["folder"] for r in changed)
                                           if changed else "no song folder was changed.") + "**")
    L += ["", "## Averages (mean / median over successful runs)", "",
          "| variant | runs | " + " | ".join(HEADLINE) + " |",
          "|---|---|" + "---|" * len(HEADLINE)]
    for v in variants:
        rs = list(ok[v].values())
        cells = []
        for k in HEADLINE:
            xs = [r[k] for r in rs if r.get(k) is not None]
            cells.append(f"{st.mean(xs):.1f} / {st.median(xs):.1f}" if xs else "-")
        L.append(f"| {v} | {len(rs)} | " + " | ".join(cells) + " |")
    base = "default" if "default" in variants else variants[0]
    others = [v for v in variants if v != base]
    if others:
        L += ["", f"## Paired comparison against '{base}' (same songs only)", "",
              "Positive = the variant is better. 'better/worse' counts songs that moved "
              "by more than 1 point.", "",
              "| variant | songs | metric | mean change | better | worse |", "|---|---|---|---|---|---|"]
        for v in others:
            ids = sorted(set(ok[v]) & set(ok[base]))
            for k in ("agreement", "pitch_exact", "pitch_within1", "start_within_03", "words_found"):
                d = [ok[v][i][k] - ok[base][i][k] for i in ids
                     if ok[v][i].get(k) is not None and ok[base][i].get(k) is not None]
                if d:
                    L.append(f"| {v} | {len(d)} | {k} | {st.mean(d):+.1f} | "
                             f"{sum(x > 1 for x in d)} | {sum(x < -1 for x in d)} |")
    if ok.get(base):
        L += ["", f"## Songs, worst agreement first ('{base}')", "",
              "| agreement | words | timing<0.3s | pitch+-1 | notes gen/ref | song | worst timing |",
              "|---|---|---|---|---|---|---|"]
        for r in sorted(ok[base].values(), key=lambda r: r.get("agreement") or 0):
            worst = "; ".join(f"{w[2]} {w[1]:+.1f}s@{w[0]:.0f}s" for w in r.get("worst", [])[:3])
            L.append(f"| {r.get('agreement')} | {r.get('words_found')} | {r.get('start_within_03')} | "
                     f"{r.get('pitch_within1')} | {r.get('gen_notes')}/{r.get('ref_notes')} | "
                     f"{r['artist']} - {r['title']} | {worst} |")
    fails = [r for r in rows if r["status"] != "ok"]
    if fails:
        L += ["", "## Failed runs", ""]
        L += [f"- {r['artist']} - {r['title']} ({r['variant']}): {r['status']} "
              f"{r.get('error', '')[:200]}" for r in fails]
    open(os.path.join(out, "summary.md"), "w", encoding="utf-8").write("\n".join(L) + "\n")
    log(f"wrote {os.path.join(out, 'summary.md')} and results.csv")


def main():
    if len(sys.argv) == 3 and sys.argv[1] == "--worker":
        return worker(sys.argv[2])
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("songs", nargs="?", help="root folder of your song library (read only)")
    ap.add_argument("--out", required=True, help="results folder (must be outside the library)")
    ap.add_argument("--n", type=int, default=30, help="number of random songs (default 30)")
    ap.add_argument("--seed", type=int, default=1, help="random seed (same seed = same songs)")
    ap.add_argument("--variants", default="default,nosnap,plain,curated")
    ap.add_argument("--model", default="medium", help="Whisper model (default medium)")
    ap.add_argument("--language", default="en", help="used when a chart has no #LANGUAGE")
    ap.add_argument("--no-demucs", action="store_true")
    ap.add_argument("--timeout", type=int, default=2400, help="seconds per run (default 2400)")
    ap.add_argument("--retry-failed", action="store_true", help="re-run failed/timed-out runs")
    ap.add_argument("--reselect", action="store_true", help="pick a new random set of songs")
    ap.add_argument("--summary", action="store_true", help="only rebuild summary.md / results.csv")
    args = ap.parse_args()
    if args.summary:
        return write_summary(os.path.abspath(args.out))
    if not args.songs or not os.path.isdir(args.songs):
        sys.exit("give the song library folder as the first argument")
    run_all(args)


if __name__ == "__main__":
    main()
