# UltraStar Maker: handoff to Claude Code

> Renamed to **UltraStar Song Manager** (2026-11-28): folder `C:\dev\ultrastar_song_manager`, entry script `ultrastar_song_manager.py` (old `ultrastar_maker.py` kept as a shim), settings `~/.ultrastar_song_manager.json` (migrated from `~/.ultrastar_maker.json`). History below keeps the old names.

(The app is now called UltraStar Song Manager; this document predates the rename.)

Read this first. It records what exists, what was learned, what is verified, and what is left.

## 1. Goal

A Windows Python tool that takes a song MP3 and produces an UltraStar karaoke chart (`.txt` + copied MP3) with
syllable-level lyrics, timing and pitch. It replaces UltraStar-Creator, which the user found unreliable.

- Format spec: https://github.com/UltraStar-Deluxe/format/blob/main/The%20UltraStar%20File%20Format%20(v1).md
- Prior art: https://github.com/UltraStar-Deluxe/UltraStar-Creator
- Editor the user compares against: https://ultrastar-play.com/learn/song-editor
- Quality bar: hand-validated ("Good") charts supplied by the user (see section 7).

## 2. Files

| File | Status |
|---|---|
| `ultrastar_maker.py` | Single-file app: pipeline, CLI, Tkinter GUI, preview window (~1150 lines). Compiles. |
| `compare_ultrastar.py` | CLI: compares a generated chart with a validated one (timing offset per word, pitch accuracy). Works. |
| `requirements.txt` | numpy, librosa, soundfile, faster-whisper, pyphen, mutagen, demucs. **Missing: `pygame` (preview audio).** |
| `HANDOFF.md` | This file. |

Suggested layout: `git init`, put these in the repo root, add a `tests/` folder (section 8), keep user charts and
MP3s out of git (copyright).

## 3. User environment

- Windows 10, **Python 3.11 (64-bit)**, venv at `C:\Users\Gordon\venv`. The project lives in `C:\dev\ultrastar_song_manager` (run `C:\dev\ultrastar_song_manager\ultrastar_song_manager.py` or `run.bat`); the song library is `C:\dev\UltraStar Songs`, beside it.
- Run from an *activated venv* (earlier problems came from pip installing into the system Python).
- **GPU: GTX 1060 3 GB (Pascal), driver 560.94, CUDA 12.6.** Constraints:
  - Whisper (faster-whisper / ctranslate2 4.9.1) needs `pip install nvidia-cublas-cu12 nvidia-cudnn-cu12==9.*` in the venv.
    The script registers `venv\Lib\site-packages\nvidia\*\bin` and `torch\lib` with `os.add_dll_directory` at startup
    (`_register_nvidia_dlls`). If GPU transcription fails it retries on CPU/int8 and logs why.
  - Demucs needs a CUDA PyTorch: `pip install torch==2.7.1 torchaudio==2.7.1 --index-url https://download.pytorch.org/whl/cu126`
    (use cu126; cu128+ drops Pascal). Demucs runs with `--segment 6 --overlap 0.1` on GPU for 3 GB VRAM, falling back to CPU.
    The user reports GPU Demucs is working and results are "much better".
  - `ffmpeg` installed via `winget install Gyan.FFmpeg`.
- Songs live at `G:/Songs/<Artist - Title>/...mp3`. Output goes to `~\UltraStar Songs\<Artist - Title>\`.
- The user runs Whisper model `medium` in the GUI. Language `en`.

## 4. Pipeline (`generate()` in `ultrastar_maker.py`)

1. Read tags (mutagen). `clean_title()` strips a leading "Artist - " from the title (tags often include it).
2. `librosa.load` at 16 kHz mono; optional Demucs vocal isolation (`separate_vocals`: GPU, then CPU).
3. `estimate_bpm`: librosa tempo x 4, folded into 240-480. This gives *UltraStar* BPM.
4. `track_pitch`: pYIN (C2-C6, 10 ms hop), then a **tuning-offset correction** (circular mean of cents).
5. `activity_mask`: voiced frames + energy within 30 dB of the 95th percentile. Used to stop words landing in
   instrumentals. Disabled if >95% active (vocals not isolated).
6. Lyrics source, in priority order: user `--lyrics` file (plain or `.lrc`) -> LRCLIB **time-synced** lyrics ->
   LRCLIB plain -> none (use Whisper's own words). Fetched text is saved as `fetched_lyrics.txt` / `.lrc`
   beside the output.
7. `transcribe`: faster-whisper word timestamps, `initial_prompt` = first 400 chars of lyrics, GPU then CPU.
8. `align_lyrics`: `difflib.SequenceMatcher` between lyric words and Whisper words gives anchors. Anchors in
   silence are rejected. Gaps are spread over *singing frames only* (`spread` / `tighten`). With LRC windows:
   estimates the LRC clock offset (median of line-start differences), drops anchors outside their line window
   (+/-1.5 s), and confines each line to its window. Sung words missing from the lyrics are kept as "extras"
   (ad-libs) if Whisper probability >= 0.4.
9. `build_notes`: pyphen syllables; trim words to voiced frames; split long syllables (>=0.9 s) into `~`
   melisma notes using stable-pitch runs (tol 1.8 semitones, min run 12 frames); pitch = median of the central
   60% of a segment; `fold_octaves` fixes isolated octave errors.
10. `estimate_key` / `snap_to_key` (new, see section 6 caveat).
11. `quantize` (beat = `15 / BPM` seconds), `mark_golden` (longest note per line if >= 4 beats), `write_txt`.

## 5. Hard-won facts (do not re-learn these)

- **UltraStar time: `seconds = GAP/1000 + beat * 15 / BPM`.** An early version used `60/BPM` and every chart ran 4x
  too fast. The same analysis showed correct detection otherwise.
- **UltraStar tone 0 = MIDI 48.** (C4=60 is tone 12.) `PITCH_BASE = 48`. Early output was exactly 12 semitones low.
- Ad-libs ("nah nah", outros) are absent from online lyrics; without the "extras" logic the outro was stretched.
- Whisper hallucinates words in instrumental intros. The activity mask handles this. In one song the first line
  landed ~25 s early before this fix.
- LRCLIB (https://lrclib.net/api/get and /search, no key) is the lyrics source. Lyricsify has no API and scraping
  is fragile/against terms. Duration is used to pick the closest version.
- Online lyrics can mismatch the recording (repeats, extra verses). The user can correct `fetched_lyrics.txt` and
  pass it back with `--lyrics`.
- Output must not duplicate the artist: folder and MP3 should be `Artist - Title` (e.g. `Oasis - The masterplan`).

## 6. State of work

### Done and tested (synthetic tests only, no real audio run in the sandbox)
- 15/BPM scale and tone base; alignment with silence-aware spreading; ad-lib extras; melisma split vs vibrato;
  octave folding; LRC parsing (`parse_lrc`, `lrc_to_lines`, enhanced `<mm:ss>` tags stripped, repeated
  timestamps); LRC window alignment with clock-offset detection; key estimation and snapping logic.
- GPU/CPU fallbacks for Whisper and Demucs (mock-tested).

### Written but NOT wired in and NOT tested
- **Preview window** (`load_ultrastar`, `PreviewWindow`, `show_preview`): piano roll, syllable lane, playback via
  pygame, click-to-seek, zoom, optional reference chart overlay (outlined). It compiles but **Tkinter was
  unavailable in the sandbox, so it has never been displayed.** Expect layout/event bugs.
- `Options.use_synced` and `Options.snap_key` exist and are used in `generate()`, but there are **no CLI flags or
  GUI controls** for them yet. They are always on.
- No way to launch the preview from the CLI or GUI.

### Needs a decision: key snapping evidence is weak
I measured it on the user's earlier (pre-fix) generated output vs the Good charts:
- Good charts are very diatonic: all three in A major / F# minor, 100%, 100% and 95% of sung time in scale.
- But snapping did **not** clearly help: exact-pitch accuracy rose 2-4 points, while within +/-1 semitone fell
  by up to 6 points on two songs and was flat on the third.
- Key *detection* on the old generated pitches picked the wrong key on 2 of 3 songs (B and D instead of A). Those
  pitches predate the tuning correction and the other pitch fixes, so this may have improved.
- Current gate: snap only if best scale fraction >= 0.85 and it beats the runner-up by >= 0.02. Long steady
  chromatic notes (>= 0.6 s, within 0.2 st of an integer) are left alone.
- **Recommended:** re-measure on freshly generated charts with `compare_ultrastar.py` (add a flag to disable
  snapping), then decide the default. Consider making it opt-in. Also consider requiring agreement with the
  chord-free "relative minor" ambiguity (major/minor share a scale, which is fine for snapping).

## 7. Validation data

The user has (on their machine) hand-validated charts and the generator's earlier output for three songs:
`Oasis - Wonderwall Good.txt`, `Oasis - Cigarettes & Alcohol Good.txt`, `Oasis - Champagne Supernova Good.txt`
(and the matching generated files). Also reference examples of the format: `30 Seconds to Mars - The kill.txt`,
`Oasis - Champagne Supernova.txt`, `Oasis - Supersonic.txt`, `Oasis - Wonderwall.txt`.

Baseline from the *old* generator after correcting for the 4x bug: roughly 88-92% of words within 0.3 s of the
Good charts on Wonderwall and Champagne Supernova; pitch exact in 29-51% and within +/-1 semitone in 61-83%.
Those numbers predate all later fixes, so **re-measure first** to get a new baseline.

Metrics tool: `python compare_ultrastar.py "Good.txt" "Generated.txt"` (note counts, start-offset median and %
within 0.15/0.3 s, pitch offset and accuracy, 8 worst timing errors).

## 8. Tests to recreate (the sandbox copies were lost)

Create `tests/` with pytest. These all ran as plain scripts and passed:
1. `parse_lrc` / `lrc_to_lines`: multiple timestamps per line, empty-line end markers, enhanced word tags, header
   lines ignored.
2. `align_lyrics` with `act` mask: words Whisper placed in an instrumental intro get re-placed in singing;
   ad-lib "yeah" kept as extra; missing words spread over later singing; no word stretches across a >0.5 s gap.
3. `align_lyrics` with windows: LRC clock 2 s late is detected (offset ~ -1.9 s); an out-of-window anchor is
   dropped.
4. Round trip: `quantize` + `write_txt`, then decode with `15/BPM`; start error <= 2.5 beats; file ends with `E`.
5. `build_notes`: vibrato +/-0.6 st on a held note stays one note; a real 64->67 step becomes note + `~`; an
   isolated octave glitch among stable neighbours is folded; MIDI 64 gives tone 16.
6. `estimate_key` / `snap_to_key`: scale detection on synthetic histogram; out-of-scale short notes move to the
   nearest scale tone; long steady chromatic notes stay.
7. `clean_title("Oasis", "Oasis - The masterplan") == "The masterplan"` (also en/em dash, case-insensitive).
8. `separate_vocals`: with mocked `subprocess.run`, a GPU failure falls back to CPU.

## 9. Next steps, in order

1. **Wire the new features.** CLI: `--no-synced`, `--no-snap`, `--preview FILE [--ref FILE]`. GUI: checkboxes for
   "Use time-synced lyrics" and "Snap to key", a "Preview" button after generation, and "Preview existing file...
   (optional reference)". Add `pygame` to `requirements.txt`.
2. **Test the preview on Windows** with a real chart and MP3. Check: scrolling, zoom, cursor tracking during
   playback, seek while paused, and a chart whose `#MP3` is missing. It should degrade to display-only.
3. **Run the three songs and re-baseline** with `compare_ultrastar.py`. Look at the worst-timing list first; most
   remaining error should be in a few places (intro, outro, repeated lines).
4. **Decide the key-snapping default** from that data (section 6).
5. **Cache Demucs vocals** next to the song (e.g. `<out>/.cache/vocals.wav`, keyed by file hash) so re-runs while
   tuning skip the slow step.
6. Improvements worth trying if accuracy is still short: use LRC line starts as hard anchors for the first word of
   each line; second pass that refines word boundaries from onset/energy; smarter syllable timing using pYIN
   voicing changes; per-line golden note choice; a pitch-confidence threshold for rap/freestyle (`F`/`R` notes).
7. Packaging: `pyinstaller` single-exe is possible but torch/CUDA make it huge; probably document the venv setup
   instead.

## 10. Caveats

- Nothing here has been run end-to-end by me on real audio (no GPU, torch or Whisper models in the sandbox). The
  user's own runs are the only real-audio evidence; their last report was "working much better" *before* the
  synced-lyrics, key-snapping and preview changes. Treat those three as unverified.
- Lyrics are copyrighted. The tool fetches them to the user's machine for alignment only. Don't redistribute
  generated charts or fetched lyrics.

## 11. Suggested first prompt for Claude Code

> Read HANDOFF.md. Set up the repo and a venv, install requirements, and run `python -m py_compile` on the files.
> Then do section 9 steps 1 and 2: wire the synced-lyrics, key-snapping and preview features into the CLI and GUI,
> add pygame to requirements, and write the pytest tests from section 8. I'll test the preview on my Windows
> machine. Don't change the 15/BPM or tone-base logic.

