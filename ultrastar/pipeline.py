"""The full MP3 -> UltraStar chart pipeline (generate).

  1. (optional) isolate vocals with Demucs                    audio.py
  2. detect tempo (UltraStar BPM = 4 x musical BPM)          audio.py
  3. track pitch (pYIN) + vocal-activity mask                 pitch.py, audio.py
  4. lyrics: user file / LRCLIB synced / plain                lyrics.py
  5. words + timestamps with Whisper, aligned to the lyrics   transcribe.py, align.py
  6. syllables -> pitched notes, key snapping                 notes.py, pitch.py
  7. line tidying, quantizing, golden notes, header tags      chart.py, metadata.py
  8. write <out>/<Artist - Title>/<Artist - Title>.txt (+ mp3), and a copy of
     it as generated in <song>/.autogen/ for the accuracy report     feedback.py
"""
import os
import re
import shutil
import tempfile

import numpy as np

from .align import (active_frac, align_lyrics, assign_lines, drop_collapsed, find_asr_holes,
                    splice_heard)
from .audio import (activity_mask, clean_copy, estimate_bpm, frame_rms, load_audio,
                    separate_vocals)
from .chart import mark_freestyle, mark_golden, tidy_lines, write_txt
from .core import LANGS, SR
from .fill import (choose_vocable, filler_words, find_wordless_singing, fold_filler_pitches,
                   lyric_vocables)
from .gpu import DLL_DIRS
from .library import put_in_place, song_name
from .lyrics import (backing_key, backing_words, fetch_lyrics, lrc_to_lines, parse_lrc,
                     parse_lyrics, read_lyrics)
from .metadata import clean_title, collect_tags, guess_artist_title, read_tags
from .notes import MELISMA_OLD, build_notes, merge_held_steps, quantize, shape_timing
from .pitch import KEY_NAMES, estimate_key, snap_to_key, track_pitch
from .transcribe import transcribe, transcribe_clips


PITCH_CACHE_VERSION = 1        # bump when track_pitch changes its output
ASR_CACHE_VERSION = 1          # bump when transcribe changes its output


def vocals_cache_path(mp3, out_dir):
    """Demucs takes minutes, so its vocal track is kept in <out>/.cache, keyed
    by the song's name, size and date: re-runs of the same file skip it."""
    st = os.stat(mp3)
    stem = re.sub(r"[^\w\- ]", "_", os.path.splitext(os.path.basename(mp3))[0])
    return os.path.join(out_dir, ".cache", f"{stem}.{st.st_size}.{int(st.st_mtime)}.vocals.flac")


def save_vocals_cache(src, dst, log):
    try:
        import soundfile as sf
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        y, sr = sf.read(src)
        sf.write(dst + ".part", y, sr, format="FLAC")
        os.replace(dst + ".part", dst)
    except Exception as e:                       # a cache is optional
        log(f"  (couldn't keep the separated vocals for next time: {e})")


def asr_cache_path(pitch_cache, opts, prompt):
    """Whisper's words for these vocals, model, language and lyric prompt."""
    import hashlib
    key = hashlib.sha1(f"{opts.model}|{opts.language}|{prompt or ''}".encode("utf-8"))
    base = pitch_cache[:-len(f".pitch{PITCH_CACHE_VERSION}.npz")]
    return f"{base}.asr{ASR_CACHE_VERSION}-{key.hexdigest()[:12]}.json"


def cached_transcribe(vocals, opts, log, prompt, pitch_cache):
    """transcribe(), kept next to the cached vocals: a re-run of the same song
    with the same model, language and lyrics (to try other note or line
    settings) skips Whisper, the slowest step after Demucs.  Only with
    isolated vocals (pitch_cache set), like the pitch cache."""
    import json
    from dataclasses import asdict

    from .core import Word
    path = asr_cache_path(pitch_cache, opts, prompt) if pitch_cache else None
    if path and os.path.isfile(path):
        try:
            with open(path, encoding="utf-8") as f:
                words = [Word(**w) for w in json.load(f)]
            log(f"Using Whisper's words from an earlier run ({len(words)} words)")
            return words
        except (OSError, ValueError, TypeError):
            pass
    words = transcribe(vocals, opts, log, prompt)
    if path and words:
        try:
            with open(path + ".part", "w", encoding="utf-8") as f:
                json.dump([asdict(w) for w in words], f)
            os.replace(path + ".part", path)
        except OSError:
            pass
    return words


def relisten(asr, vocals, act, audio_end, opts, log, pitch_cache=None):
    """Whisper's misses, mended before the lyrics are aligned: drop runs of
    zero-length words (a line copied from the prompt, not heard) and
    transcribe again, on their own, the sung stretches it wrote nothing for
    (repeated lines, or a whole 30 s window, skipped).  Unheard lyrics were
    only guessed into place there, which made a chart drift mid-song and come
    right again later.  Whisper had such holes in 28 of 44 evaluation songs.
    Whole pipeline on 43 curated charts: word starts within 0.3 s 78.3% ->
    79.8%, within 1 s 90.4% -> 91.8%, pitch agreement 73.5 -> 74.3; Sunshine
    on Leith vs the hand-edited chart: within 0.3 s 77% -> 82% (44-60 s was
    1-2 s off).  The clip results are kept next to the cached vocals
    (pitch_cache set)."""
    import json
    from dataclasses import asdict

    from .core import Word
    asr, dropped = drop_collapsed(asr)
    if dropped:
        log(f"  dropped {dropped} Whisper words with no length (copied, not heard)")
    holes = find_asr_holes(asr, act, audio_end)
    if not holes:
        return asr
    log(f"Listening again to {len(holes)} sung stretch(es) Whisper skipped: " +
        ", ".join(f"{s:.0f}-{e:.0f}s" for s, e in holes))
    key = f"{opts.model}|{opts.language}|" + ";".join(f"{s:.2f}-{e:.2f}" for s, e in holes)
    path = None
    if pitch_cache:
        path = (pitch_cache[:-len(f".pitch{PITCH_CACHE_VERSION}.npz")]
                + f".relisten{ASR_CACHE_VERSION}.json")
    cache = {}
    if path and os.path.isfile(path):
        try:
            with open(path, encoding="utf-8") as f:
                cache = json.load(f)
        except (OSError, ValueError):
            cache = {}
    if key in cache:
        heard = [Word(**w) for w in cache[key]]
    else:
        heard = transcribe_clips(vocals, SR, holes, opts, log)
        if path and heard:
            cache[key] = [asdict(w) for w in heard]
            try:
                with open(path + ".part", "w", encoding="utf-8") as f:
                    json.dump(cache, f)
                os.replace(path + ".part", path)
            except OSError:
                pass
    asr, added = splice_heard(asr, holes, heard)
    log(f"  {added} words heard on the second listen")
    return asr


def start_year_genre(meta, opts):
    """Start the online year/genre lookup in the background (it waits on the
    network for seconds) while the audio is analysed; add_year_genre picks the
    answer up later, at the same step and with the same log lines as before.
    None when the audio tags already have both."""
    if meta.get("year") and meta.get("genre"):
        return None
    import threading
    artist, title = opts.artist, opts.title
    box = {"lines": [], "artist_title": (artist, title)}

    def work():
        try:
            from .sources.songinfo import lookup
            box["info"] = lookup(artist, title, box["lines"].append)
        except Exception as e:                   # reported by add_year_genre
            box["error"] = e
    box["thread"] = threading.Thread(target=work, daemon=True, name="year-genre")
    box["thread"].start()
    return box


def add_year_genre(meta, opts, log, early=None):
    """#YEAR/#GENRE: from the audio tags or a carried-over chart, else looked
    up online (iTunes / MusicBrainz, sources/songinfo.py).  early: the
    lookup start_year_genre began for this song, if any."""
    tags = meta.get("tags") or {}
    have_year = meta.get("year") or tags.get("YEAR")
    have_genre = meta.get("genre") or tags.get("GENRE")
    if have_year and have_genre:
        return
    try:
        if early is not None and (early["artist_title"] == (opts.artist, opts.title)):
            early["thread"].join()
            for line in early["lines"]:
                log(line)
            if "error" in early:
                raise early["error"]
            info = early["info"]
        else:
            from .sources.songinfo import lookup
            info = lookup(opts.artist, opts.title, log)
    except Exception as e:                       # optional: never stop a run
        log(f"  (year/genre lookup skipped: {e})")
        return
    if not have_year and info["year"]:
        meta["year"] = info["year"]
    if not have_genre and info["genre"]:
        meta["genre"] = info["genre"]
    if info["source"]:
        log(f"  year {meta.get('year') or '?'}, genre {meta.get('genre') or '?'} "
            f"({info['source']})")


def _learned(notes, opts, log):
    """Corrections learned from earlier Chart Editor edits (learn.py), applied
    before quantizing.  -> (golden fraction to use, what was applied: kept in
    the snapshot so the next lesson is measured against the raw generator)."""
    try:
        from . import learn
        out, name = song_folder(opts)
        # the chart this run replaces may hold fresh edits: learn them first
        learn.record(os.path.join(out, name + ".txt"), log)
        if not opts.learn_edits:
            return opts.golden_fraction, {}
        adj = learn.adjustments(opts.out_dir, os.path.basename(out))
        return learn.apply(notes, adj, opts.golden_fraction, log), adj
    except Exception as e:                       # never stop a run for this
        log(f"  (couldn't use what was learned from edits: {e})")
        return opts.golden_fraction, {}


def _feedback_archive(txt, log):
    """Before overwriting a chart: keep it if it was edited by hand (feedback.py)."""
    try:
        from .feedback import archive_if_edited
        archive_if_edited(txt, log)
    except Exception as e:                       # never stop a run for this
        log(f"  (couldn't keep the edited chart for the accuracy report: {e})")


def song_folder(opts):
    """-> (folder, chart name without .txt) a run writes to.  A song already
    in the library (opts.out_folder) keeps its folder and chart name; a new one
    gets <out_dir>/<Artist - Title> (library.song_name)."""
    if opts.out_folder:
        out = os.path.normpath(opts.out_folder)
        return out, opts.chart_name or os.path.basename(out)
    name = song_name(opts.artist, opts.title)
    return os.path.join(opts.out_dir, name), name


def place_mp3(src, out, name, log=print):
    """The song's mp3 in its folder -> its path there.  An mp3 already in the
    folder is used where it is.  Else it is copied to <name>.mp3: a different
    file already there is not overwritten in place - it goes to the Recycle
    Bin (or is kept as .replaced) and the copy goes in in one step."""
    import filecmp
    if os.path.normcase(os.path.dirname(os.path.abspath(src))) == \
            os.path.normcase(os.path.abspath(out)):
        return os.path.abspath(src)
    dst = os.path.join(out, name + ".mp3")
    if os.path.exists(dst) and os.path.samefile(src, dst):
        return dst
    if os.path.exists(dst) and os.path.getsize(dst) == os.path.getsize(src) \
            and filecmp.cmp(src, dst, shallow=False):
        return dst
    tmp = os.path.join(out, name + ".mp3.part")
    shutil.copyfile(src, tmp)
    if os.path.exists(dst):
        log(f"  the folder's {os.path.basename(dst)} is a different file: replacing it "
            "(the old one goes to the Recycle Bin)")
    put_in_place(tmp, dst, (), log)
    return dst


def _backup(txt, log):
    """A dated copy of the chart about to be replaced (backups.py)."""
    from .backups import make_backup
    if os.path.isfile(txt):
        # raises backups.BackupFailed: the old chart is then kept, not replaced
        b = make_backup(txt, "before Generate")
        if b:
            log(f"  previous chart backed up as .backups/{os.path.basename(b)}")


def _preview_medley(meta, notes, bpm, gap_s, log):
    """#PREVIEWSTART and #MEDLEYSTARTBEAT/#MEDLEYENDBEAT from the first chorus
    (chart.preview_medley).  A #PREVIEWSTART carried over from an existing
    chart (someone may have picked it) is kept; medley beats are always new,
    since they depend on this run's BPM and GAP."""
    from .chart import note_lines, preview_medley
    tags = meta.setdefault("tags", {})
    got = preview_medley(note_lines(notes), bpm, gap_s * 1000)
    if tags.get("PREVIEWSTART"):
        got.pop("PREVIEWSTART", None)
    for k in ("MEDLEYSTARTBEAT", "MEDLEYENDBEAT"):
        tags.pop(k, None)
    tags.update(got)
    if "MEDLEYSTARTBEAT" in got:
        b0, b1 = int(got["MEDLEYSTARTBEAT"]), int(got["MEDLEYENDBEAT"])
        log(f"  chorus for preview/medley: {gap_s + b0 * 15 / bpm:.1f}-"
            f"{gap_s + b1 * 15 / bpm:.1f} s")


def _confidence(notes, times, voiced, key, stats, n_asr, n_fill, isolated, has_lyrics,
                synced, log):
    """How far to trust this chart (confidence.py); kept in the snapshot so
    the Inventory can show it.  Never stops a run."""
    try:
        from .confidence import describe, score, voiced_fraction
        timed = stats.get("timed_lines") or 0
        c = score(voiced=voiced_fraction(notes, times, voiced),
                  keyfit=key[1] if key else 0.0,
                  lines=stats.get("first_matched", 0) / timed if synced and timed else None,
                  outside=stats.get("outside", 0) / n_asr if n_asr else 0.0,
                  filler=n_fill / len(notes) if notes else 0.0,
                  isolated=isolated, lyrics=has_lyrics,
                  heard=(stats["anchored"] / stats["words"]
                         if has_lyrics and stats.get("words") else None))
        log(f"Confidence: {describe(c)}")
        return c
    except Exception as e:
        log(f"  (couldn't work out a confidence score: {e})")
        return None


def _feedback_snapshot(txt, opts, info, log):
    """Keep the chart as generated, so later manual edits can be measured."""
    try:
        from .feedback import save_snapshot
        save_snapshot(txt, opts, info, log)
    except Exception as e:
        log(f"  (couldn't save the auto-generated copy for the accuracy report: {e})")



def fetched_lines(fetched, opts, log=lambda m: None):
    """LRCLIB result -> (lyric_lines, windows, raw text), as generate() used
    to do inline: time-synced lines when there are 3+ (and opts.use_synced),
    else the plain lyrics, else the synced text without its times."""
    raw = fetched.get("synced") or fetched.get("plain") or ""
    lines = windows = None
    if fetched.get("synced") and opts.use_synced:
        entries = parse_lrc(fetched["synced"])
        ls, wins = lrc_to_lines(entries, opts.keep_backing)
        if len(ls) >= 3:
            lines, windows = ls, wins
            log(f"  using time-synced lyrics ({len(ls)} timed lines)")
    if lines is None and fetched.get("plain"):
        lines = parse_lyrics(fetched["plain"], opts.keep_backing)
    if lines is None and fetched.get("synced"):
        lines, _ = lrc_to_lines(parse_lrc(fetched["synced"]), opts.keep_backing)
    return lines, windows, raw


def lyrics_fit(lines, asr):
    """How much of what Whisper heard these lyrics account for: lyric words
    matched in order to Whisper's words (align.align_tokens)."""
    from .align import align_tokens, norm
    a = [norm(t) or f"\0a{i}" for i, t in enumerate(t for ln in lines for t in ln)]
    b = [norm(w.text) or f"\0b{i}" for i, w in enumerate(asr)]
    return sum(i2 - i1 for tag, i1, i2, _, _ in align_tokens(a, b) if tag == "equal")


def pick_lyrics(cands, asr, opts, log=lambda m: None):
    """The LRCLIB candidate whose words match the most of Whisper's
    (the first one wins ties)."""
    scored = []
    for c in cands:
        lines, _, _ = fetched_lines(c, opts)
        scored.append((lyrics_fit(lines, asr) if lines else -1, c))
    best = max(scored, key=lambda s: s[0])
    if best[1] is not cands[0]:
        log(f"  lyrics: picked another LRCLIB version that fits the recording better "
            f"({best[0]} vs {scored[0][0]} words matched to Whisper)")
    return best[1]


def synced_misfit(outside, heard, frac=0.15):
    """True when so many Whisper words fall outside their synced line's window
    that the LRC must be for another edit of the song.  On 59 hand-made charts,
    all 9 songs above 15% placed words better without the LRC times (words
    within 0.3 s: White Wedding 45 -> 84%, Groove Is in the Heart 6 -> 38%);
    below it the LRC times mostly helped (Linkin Park 84% with, 56% without)."""
    return heard > 0 and outside > frac * heard


def header_duration(path):
    """The length the mp3's own header claims (seconds), or None."""
    try:
        import mutagen
        f = mutagen.File(path)
        return float(f.info.length) if f is not None and f.info else None
    except Exception:
        return None


def warn_short_decode(path, decoded_s, log, frac=0.8):
    """A damaged mp3 (blocks of zeros on disk) decodes only up to the first bad
    block, and the chart then stops there.  Say so instead of failing quietly."""
    want = header_duration(path)
    if want and decoded_s < frac * want:
        log(f"WARNING: only {decoded_s:.0f} s of this mp3's {want:.0f} s could be "
            "decoded - the file looks damaged; replace it and generate again")
        return True
    return False


class DamagedAudioError(RuntimeError):
    """The mp3 can't be (fully) decoded: a chart made from it would be useless."""


MIN_AUDIO_S = 5.0


def check_decode(path, decoded_s, log):
    """Stop the run on a damaged mp3.  Going on used to hang: with no audio
    Demucs and the tempo step got nothing (~0 BPM) and the run never ended."""
    if warn_short_decode(path, decoded_s, log):
        from .health import looks_blank
        if looks_blank(path):
            log("  Most of the file is blank on disk (zero bytes where the music should "
                "be): the file itself is damaged, no decoder can read it. Inventory > "
                "Health Check finds every such file in the library.")
        raise DamagedAudioError(
            f"Stopped: {os.path.basename(path)} is damaged (only {decoded_s:.0f} s "
            "could be decoded). Replace the mp3 and generate again.")
    if decoded_s < MIN_AUDIO_S:
        raise DamagedAudioError(
            f"Stopped: only {decoded_s:.1f} s of audio could be decoded from "
            f"{os.path.basename(path)}. Replace the mp3 and generate again.")


def generate(opts, log=print):
    import librosa
    meta = read_tags(opts.mp3)
    g_artist, g_title = guess_artist_title(opts.mp3, meta)
    opts.artist = opts.artist.strip() or g_artist      # GUI/CLI values override
    opts.title = opts.title.strip() or g_title
    # tags/filenames often hold "Artist - Title" in the title field
    opts.title = clean_title(opts.artist, opts.title)
    meta["language"] = LANGS.get(opts.language, opts.language)
    if os.name == "nt":
        has_cublas = any(os.path.exists(os.path.join(d, "cublas64_12.dll"))
                         for d in DLL_DIRS)
        log(f"CUDA DLL folders registered: {len(DLL_DIRS)}; "
            f"cublas64_12.dll {'found' if has_cublas else 'NOT found'}")
        for d in DLL_DIRS:
            log("  " + d)

    log(f"Loading {opts.mp3}")
    early = start_year_genre(meta, opts)
    mix, rescued = load_audio(opts.mp3, SR, log)
    check_decode(opts.mp3, len(mix) / SR, log)
    vocals = mix
    work_root = os.path.join(opts.out_dir, ".work")    # Demucs scratch files
    os.makedirs(work_root, exist_ok=True)
    tmp = tempfile.mkdtemp(prefix="usmaker_", dir=work_root)
    try:
        isolated = False
        demucs_src = opts.mp3
        if rescued and opts.use_demucs:     # give Demucs the repaired audio too
            demucs_src = clean_copy(opts.mp3, os.path.join(tmp, "repaired.wav")) or opts.mp3
        if opts.use_demucs:
            cached = vocals_cache_path(opts.mp3, opts.out_dir)
            if os.path.isfile(cached):
                log(f"Using separated vocals from an earlier run ({os.path.basename(cached)})")
                vp = cached
            else:
                vp = separate_vocals(demucs_src, tmp, log)
                if vp:
                    save_vocals_cache(vp, cached, log)
            if vp:
                vocals, _ = librosa.load(vp, sr=SR, mono=True)
                isolated = True
            else:
                log("!" * 60)
                log("WARNING: vocal isolation failed - working from the full mix.")
                log("  Expect stray notes where instruments play, and wordless")
                log("  singing ('nah nah') can't be filled.  See the Demucs error above.")
                log("!" * 60)
        bpm = opts.bpm or estimate_bpm(mix, SR, log)
        pitch_cache = (vocals_cache_path(opts.mp3, opts.out_dir)[:-len(".vocals.flac")]
                       + f".pitch{PITCH_CACHE_VERSION}.npz") if isolated else None
        times = None
        if pitch_cache and os.path.isfile(pitch_cache):
            try:
                with np.load(pitch_cache) as d:
                    times, midi, voiced = d["times"], d["midi"], d["voiced"]
                log("Using the pitch track from an earlier run")
            except Exception:
                times = None
        if times is None:
            times, midi, voiced = track_pitch(vocals, log)
            if pitch_cache:
                try:
                    np.savez(pitch_cache, times=times, midi=midi, voiced=voiced)
                except OSError:
                    pass
        act = activity_mask(vocals, voiced, log)
        audio_end = len(vocals) / SR
        rms = frame_rms(vocals)

        lyric_lines, windows = None, None
        stats = {}                       # alignment numbers for the confidence score
        fetched = None
        raw_lyrics = ""                  # as written, for "na na"/"ooh" lines
        if opts.lyrics:
            try:
                with open(opts.lyrics, encoding="utf-8", errors="replace") as f:
                    raw_lyrics = f.read()
            except OSError:
                pass
            lyric_lines, windows = read_lyrics(opts.lyrics, opts.keep_backing)
            if windows and not opts.use_synced:
                log("  lyrics file has timestamps - ignored (synced lyrics off)")
                windows = None
        elif opts.fetch_lyrics:
            fetched = fetch_lyrics(opts.artist, opts.title, len(mix) / SR, log)
            if fetched:
                lyric_lines, windows, raw_lyrics = fetched_lines(fetched, opts, log)
        prompt = " ".join(" ".join(l) for l in lyric_lines)[:400] if lyric_lines else None
        asr = cached_transcribe(vocals, opts, log, prompt, pitch_cache)
        if not asr:
            raise RuntimeError("No speech/singing detected by Whisper.")
        if fetched and len(fetched.get("others") or []) > 0:
            # LRCLIB often has several versions (radio edit, album, live):
            # keep the one that fits what Whisper heard in this recording
            best = pick_lyrics([fetched] + fetched["others"], asr, opts, log)
            if best is not fetched:
                fetched = best
                lyric_lines, windows, raw_lyrics = fetched_lines(fetched, opts, log)
        if opts.relisten and isolated:
            asr = relisten(asr, vocals, act, audio_end, opts, log, pitch_cache)
        if lyric_lines:
            log("Aligning supplied lyrics to transcription...")
            words = align_lyrics(lyric_lines, asr, act, audio_end, opts.include_extras,
                                 windows, log, stats=stats)
            if windows and synced_misfit(stats.get("outside", 0), len(asr)):
                # the synced lyrics are timed for another edit (longer intro,
                # repeated chorus): their windows push lines into the wrong
                # sections, so trust what Whisper heard instead
                log(f"  synced timing doesn't fit this recording ({stats['outside']} of "
                    f"{len(asr)} Whisper words outside their line) - aligning without it")
                windows = None
                words = align_lyrics(lyric_lines, asr, act, audio_end,
                                     opts.include_extras, None, log, stats=stats)
            late = [w for w in words if w.start >= audio_end - 0.25]
            if late:     # lyrics of a longer version: lines pushed past the end
                words = [w for w in words if w.start < audio_end - 0.25]
                log(f"  dropped {len(late)} lyric words that don't fit before the end "
                    "of the track (the lyrics are of a longer version?)")
            if not opts.keep_backing:
                backing = backing_words(raw_lyrics)
                if backing:
                    n0 = len(words)
                    words = [w for w in words if not (w.extra and backing_key(w.text) in backing)]
                    if n0 - len(words):
                        log(f"  dropped {n0 - len(words)} extra words that are backing vocals "
                            f"in the lyrics ({', '.join(sorted(backing))})")
            log(f"  {sum(1 for w in words if w.extra)} extra sung words kept (not in lyrics)")
        else:
            words = [w for w in asr if active_frac(act, w.start, w.end) >= 0.25]
            log(f"  dropped {len(asr) - len(words)} words heard where nobody is singing")
            assign_lines(words)
        if opts.force_align and isolated and lyric_lines:
            # Whisper's word times are rough (early line starts, unheard
            # lines); line the lyric letters up with the isolated vocal
            from .force_align import realign
            realign(words, vocals, opts.language, log)
            words.sort(key=lambda w: w.start)
        fill_regions, n_fill = [], 0
        if opts.fill_text and isolated and act is not None:
            # without vocal isolation the guitar would be "sung" too
            regions = find_wordless_singing(words, voiced, act, midi)
            if regions:
                log(f"Listening again to {len(regions)} wordless passage(s) "
                    "without the lyrics...")
                second = transcribe_clips(vocals, SR, regions, opts, log)
                lyr = lyric_vocables(raw_lyrics)
                picks = [choose_vocable(r, asr, second, lyr, opts.fill_text)
                         for r in regions]
                texts = [t for t, _ in picks]
                fill = filler_words(regions, voiced, act, opts.fill_text, texts=texts,
                                    rms=rms)
                words = sorted(words + fill, key=lambda w: w.start)
                fill_regions, n_fill = regions, len(fill)
                how = {"heard": "heard", "lyrics": "from lyrics",
                       "song": "heard elsewhere", "default": "fallback"}
                log(f"Filled {len(regions)} wordless sung passage(s) with "
                    f"{len(fill)} notes: " +
                    ", ".join(f"{a:.0f}-{b:.0f}s '{t}' ({how[src]})"
                              for (a, b), (t, src) in zip(regions, picks)))
        notes = build_notes(words, times, midi, voiced,
                            opts.language, opts.octave_shift, rms=rms,
                            melisma=None if opts.fine_notes else MELISMA_OLD)
        if fill_regions:
            k = fold_filler_pitches(notes, fill_regions)
            if k:
                log(f"  moved {k} filler notes by octaves into the lead's range")
        key = estimate_key(midi, voiced, act)
        if opts.snap_key:
            if key is None:
                log("Key: not enough singing to detect - pitches left as measured")
            else:
                tonic, f1, f2 = key
                log(f"Key: {KEY_NAMES[tonic]} major / {KEY_NAMES[(tonic + 9) % 12]} minor "
                    f"({f1 * 100:.0f}% of singing in scale, next best {f2 * 100:.0f}%)")
                if f1 >= 0.85 and f1 - f2 >= 0.02:
                    log(f"  snapped {snap_to_key(notes, tonic)} out-of-scale notes")
                else:
                    log("  key not clear enough - pitches left as measured")
        nlines = tidy_lines(notes, max_words=opts.max_line_words)
        log(f"{nlines} lyric lines (max {opts.max_line_words} words each)")
        if opts.fine_notes:
            shape_timing(notes, pitch=(times, midi, voiced))
            k = merge_held_steps(notes, opts.split_semitones, opts.min_step_s)
            if k:
                log(f"  joined {k} small pitch steps (<= {opts.split_semitones:g} semitones "
                    f"or < {opts.min_step_s:g} s) into the note before")
        if opts.freestyle_adlibs and lyric_lines:
            k = mark_freestyle(notes)
            if k:
                log(f"  {k} ad-lib words (not in the lyrics) made freestyle")
        golden_fraction, learned = _learned(notes, opts, log)
        gap_s = notes[0].t0
        quantize(notes, gap_s, bpm)
        if opts.golden:
            k = mark_golden(notes, golden_fraction, opts.title)
            log(f"Golden notes on {k} phrases")
        if opts.duet:
            from .chart import assign_singers
            got = assign_singers(notes)
            if got:
                log(f"Duet: {got[0]} lines for singer 1, {got[1]} for singer 2 "
                    "(split by voice; fix any line with right-click > Singer in the editor)")
            else:
                log("Duet: the voices don't separate clearly by pitch - written as a solo "
                    "chart (give lines to singer 2 in the editor: right-click > Singer)")

        out, name = song_folder(opts)
        os.makedirs(out, exist_ok=True)
        dst_mp3 = place_mp3(opts.mp3, out, name, log)
        txt = os.path.join(out, name + ".txt")
        meta["tags"] = collect_tags(opts.mp3, out, name, txt, opts.artist, opts.title, log)
        add_year_genre(meta, opts, log, early)
        _preview_medley(meta, notes, bpm, gap_s, log)
        if fetched:
            for ext, key_ in (("txt", "plain"), ("lrc", "synced")):
                if fetched.get(key_):
                    with open(os.path.join(out, f"fetched_lyrics.{ext}"), "w",
                              encoding="utf-8") as f:
                        f.write(fetched[key_])
        _feedback_archive(txt, log)
        _backup(txt, log)
        write_txt(txt, opts, notes, bpm, int(round(gap_s * 1000)), os.path.basename(dst_mp3),
                  meta)
        conf = _confidence(notes, times, voiced, key, stats, len(asr), n_fill, isolated,
                           bool(lyric_lines), bool(windows), log)
        _feedback_snapshot(txt, opts, dict(bpm=bpm, gap_ms=int(round(gap_s * 1000)),
                                           notes=len(notes), isolated=isolated,
                                           lyrics_source=("file" if opts.lyrics else
                                                          "lrclib" if lyric_lines else "whisper"),
                                           synced=bool(windows), confidence=conf,
                                           learned=learned), log)
        log(f"Done: {len(notes)} notes -> {txt}")
        return txt
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
