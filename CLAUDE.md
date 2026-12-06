# UltraStar Song Manager

Manages an UltraStar karaoke library; its core turns a song MP3 into an UltraStar
karaoke chart (`.txt` + audio, cover, video) with syllable timing and pitch. Windows 10,
Python 3.11 venv, GTX 1060 (see HANDOFF.md for the GPU/CUDA setup and the project
history).

## Run

```
run.bat [same options]                            # double-click: GUI with the venv active (.venv from Install.bat, else %USERPROFILE%\venv)
python ultrastar_song_manager.py                  # GUI (old name ultrastar_maker.py still works)
python ultrastar_song_manager.py song.mp3 [options] # CLI (python -m ultrastar ... is the same)
python ultrastar_song_manager.py --edit chart.txt [--ref Good.txt]  # Chart Editor (--preview works too)
python compare_ultrastar.py Good.txt Generated.txt
python batch_evaluate.py "G:\Songs" --out C:\dev\ultrastar_eval --n 60  # overnight: current pipeline vs curated library charts
python ultrastar_song_manager.py --feedback [LIBRARY] # accuracy report from manual edits
python run_tests.py                               # tests, about 1-2 min (pip install -r requirements-dev.txt)
python run_tests.py full                          # + accuracy on real songs (see Testing)
```

## Testing (every session, before you finish)

Run `python run_tests.py` after any change and before you say you are done; it must
end with no failures. Report the pass/skip/fail line. A change in behaviour comes with
a test in the matching `tests/test_<module>.py`. Never delete, skip or loosen a test
to get green; fix the code, or ask. If you changed alignment, notes, pitch, lines,
golden notes or quantizing, also run `python run_tests.py accuracy`.

- Missing optional modules (pygame, cv2, yt-dlp...) and no display show as SKIPPED
  with the reason (`-rs`), never as failures. Tests use a private settings file,
  never `~/.ultrastar_song_manager.json`, and stay offline.
- `tests/baselines/pipeline_synthetic.txt`: the exact chart `generate()` writes for a
  synthetic song (test_pipeline_e2e.py). If a change alters it on purpose, run
  `python -m pytest --update-baselines` and check the diff.
- `tests/baselines/accuracy.json`: per-song scores against the hand-made charts
  (`<Name>.txt.orig` / `Good.txt`) from the cached Demucs vocals (test_accuracy.py,
  marker `accuracy`, not in the quick run). A metric may drop at most 3 points; an
  intended trade-off is accepted with `python -m pytest -m accuracy --update-baselines`.
  Whisper's words are cached next to the vocals on the first run.
- Git pre-commit hook (`python run_tests.py install-hook`) runs `run_tests.py precommit`, which looks at the staged files. Only docs/bat/config changes: no tests. UI, editor, library or download code: only the test files that import the changed modules. Chart-making code (align, audio, chart, core, fill, lyrics, metadata, notes, pipeline, pitch, fastviterbi, transcribe, gpu), `tests/test_accuracy.py` or `tests/baselines/accuracy.json`: quick suite + accuracy, always. Other test setup, requirements or baselines: quick suite. The hook is a fast gate, not the full check: a session still runs `python run_tests.py` before finishing, as above. `git commit --no-verify` skips the hook once.

The repo is `C:\dev\ultrastar_song_manager`. Output and working files go to the song library
`C:\dev\UltraStar Songs`, beside the repo (`core.DEFAULT_OUT`; an `UltraStar Songs/` inside
the repo wins if present). That folder holds copyrighted songs, videos and lyrics: never
commit it (.gitignore).

## Release packaging (`installer/`, README.md)

- Users get `UltraStarSongManager-Setup-<v>.exe` (Inno Setup, `installer/UltraStarSongManager.iss`, no admin) or
  the zip; both run `installer/install.ps1` (also `Install.bat`): uv -> Python 3.11 in `.tools/`, `.venv/`, torch
  2.7.1 from the cu126 index when `nvidia-smi` shows a driver >= 528.33 and >= 2.8 GB, else the CPU index; then
  `installer/requirements-lock.txt` (pinned, from `installer/make_lock.py`) and, for the GPU, `requirements-gpu.txt`.
  `run.bat` uses `.venv`, then `%USM_VENV%`, then `%USERPROFILE%\venv` (the dev venv).
- `.github/workflows/release.yml`: a `v*` tag builds the Setup exe, the zip (`git archive`; dev files are
  `export-ignore` in `.gitattributes`) and SHA256SUMS and makes the GitHub release; `tests.yml` runs the quick
  suite on Windows with CPU torch. Keep `install.ps1`/`.bat` ASCII with CRLF (PowerShell 5.1); `tests/test_packaging.py`
  checks the lock, the .iss file list and the scripts.
- After upgrading libraries in the dev venv: `python run_tests.py full`, then `python installer/make_lock.py`.

## Module map (`ultrastar/`)

Read only the module you are changing; each file is small and self-contained.

| Module | What it does | Key functions |
|---|---|---|
| `core.py` | Constants and data classes, no heavy imports | `SR`, `HOP_S`, `BEAT_NUM`, `PITCH_BASE`, `DEFAULT_OUT`, `Word`, `Note`, `Options`, `LANGS` |
| `gpu.py` | Registers pip CUDA DLLs on Windows (runs on package import) | `DLL_DIRS`, `_torch_cuda_status` |
| `audio.py` | Demucs vocal isolation, tempo, vocal-activity mask | `separate_vocals`, `estimate_bpm`, `activity_mask`, `active_frac` |
| `pitch.py` | pYIN pitch (silent parts skipped, ~30 s pieces on up to 3 cores, decoded by `fastviterbi`; pipeline caches the result next to the vocals - bump `PITCH_CACHE_VERSION` if the output changes), stable-pitch segments, octave folding, key detect/snap | `track_pitch`, `split_pitch_segments`, `fold_octaves`, `estimate_key`, `snap_to_key` |
| `transcribe.py` | faster-whisper word timestamps (GPU, then CPU) | `transcribe` |
| `lyrics.py` | Plain/LRC parsing, backing vocals, LRCLIB lookup (each act of a joint artist name without "The", then a title search; other versions of about the same length come back in `others`, and `pipeline.pick_lyrics` keeps the one matching the most Whisper words) | `parse_lyrics`, `parse_lrc`, `lrc_to_lines`, `read_lyrics`, `fetch_lyrics` |
| `align.py` | Lyric words <-> Whisper words <-> singing (all the timing logic); Whisper's misses: zero-length word runs (`drop_collapsed`), sung stretches with no words (`find_asr_holes`), re-heard words spliced in with prob 0 so they anchor lyrics but never become ad-libs (`splice_heard`, Whisper prob >= 0.3); with synced lyrics, doubtful anchors (second-listen words, lone common words like "I'll"/"you": `weak_anchors`) > 1.5 s from their line's start or > 0.5 s past its window end are dropped and the line start pinned to the window (`doubt_line_starts`) | `align_tokens` (global alignment), `align_lyrics`, `doubt_line_starts`, `drop_isolated_anchors`, `estimate_lrc_offset`, `spread`, `find_asr_holes` |
| `notes.py` | Words -> syllables -> pitched notes (English words pyphen leaves whole split by vowel groups: la-sag-na, ve-ry, `split_vowel_groups`; held syllables split into pitch steps, `MELISMA`; a last step <= 0.25 s already at the next syllable's pitch in the same word goes to that syllable: `hand_over_tails`; after shape_timing `merge_held_steps` joins "~" steps <= `Options.split_semitones` (2) from the note before or shorter than `min_step_s` (0.15 s), the user's chosen default; GUI "Split above semitones" / "Shortest step (s)", CLI `--split-semitones` / `--min-step`); an unheard (`Word.guessed`) line-first word sitting before a rest of >= 0.25 s starts after that rest, at most 4 s later (`move_unheard_line_starts`, Valerie's "'Cause"/"And" glued to the previous line); `shape_timing` starts notes 50 ms early and no longer holds line ends (`hold` 0.3 -> 0 on 2026-12-06: line-final notes ran a median 0.25 s past hand charts; agreement can't see over-long notes, judge holds by precision too) (`--coarse-notes` = old shapes); beat quantizing | `syllabify`, `build_notes`, `shape_timing`, `quantize` |
| `force_align.py` | WhisperX-style forced alignment: torchaudio wav2vec2 (WAV2VEC2_ASR_BASE_960H, English only) lines each lyric line up with the isolated vocal and moves a line start later when Whisper started it early (score >= 0.5, move >= 0.5 s; whole-word re-timing tested worse); lyric words Whisper never heard (`Word.guessed`, set by `align_lyrics`) take the aligner's start, old end kept (`retime_guessed`). Skipped without torchaudio, Demucs or for other languages; `--no-force-align` turns it off; tests never load the model (conftest) | `realign`, `align_line`, `available`, `load_model` |
| `chart.py` | Chart lines, golden notes, chorus -> #PREVIEWSTART/#MEDLEYSTARTBEAT/#MEDLEYENDBEAT (`find_chorus`, `preview_medley`), duets (`assign_singers`: lines split by voice pitch, written as P1/P2 sections; `--duet`), ad-libs (every word Whisper heard that the lyrics lack) as freestyle `F` (`--no-freestyle-adlibs`), writing and reading `.txt` | `tidy_lines`, `mark_freestyle`, `mark_golden`, `write_txt`, `load_ultrastar`, `read_header` |
| `metadata.py` | Audio tags, artist/title guessing, header tags, cover/video files | `read_tags`, `guess_artist_title`, `clean_title`, `collect_tags` |
| `pipeline.py` | The whole MP3 -> chart run, step by step; starts the online year/genre lookup at the start of a run (`start_year_genre`) and uses it at the usual step; keeps Demucs vocals, the pitch track and Whisper's words (`cached_transcribe`, keyed by model/language/lyric prompt) in `<out>/.cache` so re-runs skip them; `relisten` (with Demucs, `--no-relisten` off) transcribes again the sung stretches Whisper skipped (repeated lines, whole 30 s windows: the cause of charts drifting mid-song), cached in `<stem>.relisten1.json`; a damaged mp3 (decodes < 80% of its header length, or < 5 s) stops the run with `DamagedAudioError` before Demucs (it used to hang at ~0 BPM); a song already in the library (`Options.out_folder`/`chart_name`, set by the Generator tab for songs from the Inventory/queue and by `batch.repair_item`) is written in its own folder over its own chart, else `<out>/<library.song_name>` (`song_folder`); the mp3 already in the folder is used as it is, a different one is never overwritten in place (`place_mp3`: old one to the bin via `library.put_in_place`) | `generate(opts, log)`, `vocals_cache_path`, `check_decode`, `song_folder`, `place_mp3` |
| `preview.py` | Chart Editor (opens maximised): Tk piano roll + pygame playback + reference overlay; select, drag to move/resize (Ctrl at or during a drag = copy), add/delete, note panel (Follow selects the sung note while playing), GAP row above the roll, lyrics panel laid out like Preview Song, snap, right-click menu, tooltips | `ChartEditor` (alias `PreviewWindow`), `show_editor` (alias `show_preview`; auto-outlines a `Name.orig.txt`/`Name.txt.orig` reference), `find_reference` |
| `player.py` | Song Preview: view-only karaoke player (not redrawn while paused and unchanged); folder video (OpenCV + Pillow, `#VIDEO`/`#VIDEOGAP`; frames decoded on a thread by `VideoReader`, the Tk tick takes the newest) synced to the mp3 (pygame; unloaded on close so the file isn't kept open), note bars that fill as sung, current/next lyric line | `SongPreview`, `show_song_preview`, `find_media`, `layout_bars` |
| `chartdoc.py` | Editable chart for the editor: notes in beats, edits, undo/redo, line breaks (per singer in duets: notes carry `singer`, `set_singer`, saved as P1/P2 sections), save keeping header lines (`#ENCODING` dropped: always saved as UTF-8) + a one-off `<file>.bak` of the original + a dated backup, written in one step; a chart with note lines it can't read opens read-only (`bad_lines`), since saving would drop them | `ChartDoc`, `backup_path`, `KINDS` |
| `fill.py` | Wordless singing missing from the lyrics ("nah nah"): finds sung, word-free stretches in the isolated vocal and adds one word per note. The syllable is chosen by `choose_vocable`: a second Whisper pass on just that stretch with no lyric prompt (`transcribe.transcribe_clips`), then vocables the main pass heard there, then "na na"/"ooh" lines in the lyrics (near in time if timed), then the song's most-heard vocable, and only then the fallback filler (default nah). Only with Demucs | `find_wordless_singing`, `choose_vocable`, `lyric_vocables`, `filler_words` |
| `fastviterbi.py` | librosa's Viterbi decoder for pYIN, ~10x quicker and bit for bit the same path: only the ~82 possible previous states plus the best one overall (librosa gives every impossible transition the same log(tiny)); `install()` swaps it into librosa in each pitch worker; NaNs or a dense matrix go to librosa's own code | `install`, `viterbi`, `sparse_sources` |
| `fasttheme.py` | Quicker sv-ttk drawing, pixel for pixel the same: ttk tiles an image element's small middle one alpha-blended draw at a time (slow on Windows: tab switches took 0.4-0.7 s); `speed_up` gives each stretchable sv-ttk element a twin with its middle pre-tiled to ~256 px (minimum size kept) and points the layouts at the twins, in both themes, once per Tk | `speed_up` |
| `theme.py` | Look and feel: sv-ttk dark/light (fallback 'clam'), colours for the log and preview canvas, dark Windows title bar, remembered mode in ~/.ultrastar_song_manager.json (copied once from the old ~/.ultrastar_maker.json by `migrate_settings`) | `apply`, `palette`, `style_text` |
| `gui.py` | Tk main window: library folder bar (remembered) + four tabs, UltraStar Inventory / UltraStar Generator / Music Search / Song Downloads. `build_editor` is the Generator tab (per-song settings/options with tooltips, incl. golden %, max words per line, fine notes, forced alignment, freestyle ad-libs; locks controls while a run is going and says why beside them; Stop button (pauses the queue); a 4-row queue that Inventory, Music Search and Song Downloads add songs to (`app.generate(entry)`), run one at a time; Ctrl+A selects the whole queue, Delete or the right-click menu removes the selected songs (not the one being generated); one "UltraStar File Editor" button, enabled once the chart exists where a run would write it: looked up on a worker thread, `update_editor_btn`/`show_editor_btn`) | `run_gui`, `build_editor`, `expected_chart` (mirrors pipeline naming) |
| `guide.py` | The User Guide (USER_GUIDE.html) in a window of the app's own, not the browser: `parse` turns the guide's simple HTML (headings, lists, tables, b/i/code, #links) into styled text runs, `show` lays them into a read-only Tk Text (dark/light, contents links jump, web links open the browser); standard library only. `gui.open_user_guide` opens it | `parse`, `show`, `restyle` |
| `inventory_tab.py` | Inventory tab: library table; the selection is the ticked rows (click a row = just it, Ctrl/Shift+click or tick boxes add; `Table.multi`). Live filter (filterexpr syntax, ? explains it) + missing / known issue / needs repair filter; "Loading..." in the list while a big library is read (count, time left, and why when slow: `scan_progress`). One "Selected song(s)" bar: one-song actions (Load in Generator, Preview Song, Open Folder, Rename, Backups, Replace Video: `ReplaceVideoDialog`, a found video or a pasted link -> `app.queue_repair(e, ["video"], url)`) need exactly one; Generate (to the Generator queue), Find Cover(s), Year/Genre (one song's failure doesn't stop the rest: `show_failures` lists them at the end), Repair (Song Downloads queue, `batch.repair_item`), Accuracy Report, Delete work on all; songs in `app.busy_folders()` (queued/being generated) are left out of anything that writes. Disk work runs in `app.run_bg`, never on the Tk thread: Generate's blank-mp3 checks and `.bak` copies, Rename, Delete, `refresh_folder`; Backups > Open in Editor makes a temp chart whose #MP3 is the real mp3's full path (`backup_view_copy`), removed when the editor closes. A damaged mp3 found by a run is remembered (`library.set_issue`) | `InventoryTab`, `matches`, `needs_repair`, `CoverDialog`, `ask_artist_title` |
| `table.py` | Canvas table for the inventory (per-cell green tick / red cross, "select" tick-box column in `Table.checked`, sort by header (`Column.sort` names a hidden row key to sort by, `desc_first` makes the first click high to low), virtual rows; `multi`: the ticks are the selection - click, Ctrl/Shift+click, Shift+arrows, drag over rows or down the tick column, Ctrl+A; Shift ranges run from `anchor`) | `Table`, `Column`, `sort_key` |
| `library.py` | Song library: scan song folders (8 at once; a rescan re-reads only folders whose files, sizes, times or confidence snapshot changed, remembered between runs in the webcache folder's `library_scan.json`; `scan(tags=False)` doesn't open mp3s and `fill_tags` adds their year/genre afterwards, so the Inventory shows the list first; `read_song` itself always reads), rename a song (`rename_song` keeps it all consistent: folder, every file named after the song, #ARTIST/#TITLE and the file tags `FILE_TAGS` incl. #AUDIO/#VOCALS/#INSTRUMENTAL in every chart in the folder, the audio files' own artist/title tags, `.backups/` and `.autogen/` names and index, a known issue; it checks first (free names, files not in use: `check_writable`), renames files and folder, then rewrites charts/indexes, and puts everything back if a step fails; only audio tag failures go into `problems`), set a header tag (backed up, then written in one step), Recycle Bin (`send_to_trash`: `NoRecycleBin` on a drive without one unless `permanent_ok`, `has_recycle_bin`; `FOF_WANTNUKEWARNING` so Windows asks before deleting for good), open folder. `SongEntry.added` = `date_added(folder)`: the folder's creation time (not its files' times: yt-dlp dates downloads by upload day), shown as the Inventory's "Added" column (newest first on the first click, filter `added=2026-12`). No Tk | `scan`, `read_song`, `SongEntry`, `date_added`, `song_name`, `rename_song`, `set_header_tag`, `send_to_trash` |
| `downloads_tab.py` | Song Downloads tab: links -> queue (playlist expansion, artist/title guessed from the video title, per-item status), runs `batch.process_item` one at a time in a worker; `update_buttons` reads nothing from disk (Add to Generator reads the song folders in `app.run_bg`); Year/Genre columns (given by Music Search, else looked up with `songinfo.lookup` in the background) | `DownloadsTab`, `add_entry`, `queued_songs` |
| `search_tab.py` | Music Search tab: pick a list (Billboard year / decade, UK number ones, Last.fm tag or chart, ListenBrainz artist, KaraFun), songs in the library greyed out (library listed in `app.run_bg` by `refresh_library`; maybe = gold; Add to Downloads on one you have offers to replace its video with the chosen one: `replace_videos`), YouTube video per song (clicked rows first, then a background fill, one lookup at a time), Add to Downloads via `app.queue_download` with the list's artist/title; Last.fm key in settings (`lastfm_key`); the key button becomes "ListenBrainz token..." for the ListenBrainz list (`ask_lb_token`) | `SearchTab`, `fetch_rows`, `VideoChooser`, `SOURCES` |
| `songmatch.py` | Is a song already in the library: tidied names ("The", "&", feat., "(Remastered)", accents), then a close-name "maybe" (each distinct artist compared once, answers remembered; `from_folder` reuses the index while the folder names are unchanged). No Tk | `LibraryIndex`, `norm_artist`, `norm_title` |
| `batch.py` | One link -> song folder: yt-dlp, MP3 + silent MP4 (ffmpeg), cover, then year/genre into the MP3 tags (`tag_year_genre`, looked up if missing, so the chart and Inventory get them), then, with `use_usdb` and a saved login (or a Music Search `usdb_id`), the USDB chart instead of generating (`usdb_chart`: downloads the video the chart was timed to, writes `local_chart`), `repair_item` (Repair / Replace Video: re-download the video and/or music into the folder via `put_in_place`: new file beside as `.new`, old one to the bin or kept as `.replaced` (`retire`), then swapped in, undone on failure; a new video for the old music gets `video_gap`), else `check_lyrics` (LRCLIB's time-synced versions vs the download's length: >10 s apart or a last line past the end -> a `LYRICS_WARN` log line, shown in the Downloads status), then `pipeline.generate`; skips an existing folder; status via `"@status "` log lines | `process_item`, `check_lyrics`, `lyrics_fit`, `work_dir`, `TARGET` |
| `videosync.py` | #VIDEOGAP for a replacement video: cross-correlates the onset envelopes (8 kHz, 10 ms) of the song's mp3 and the new download's sound, first 150 s, lag within 60 s; `MIN_SURE` 0.35 or it says 0. Used by `batch.repair_item` when only the video is replaced | `video_offset`, `best_lag` |
| `sources/video.py` | yt-dlp: list a link/playlist, download (H.264 mp4 preferred), artist/title from a video title | `list_entries`, `download`, `artist_title_from_video`, `single_video_url` |
| `sources/audio_extract.py` | ffmpeg (system first, then imageio-ffmpeg): MP3 320k with tags, silent video (copy H.264, else re-encode) | `find_ffmpeg`, `extract_mp3`, `silent_video` |
| `sources/cover.py` | Covers: iTunes Search, then MusicBrainz + Cover Art Archive; JPEG conversion, square crop for thumbnails | `search_covers`, `save_cover`, `auto_cover` |
| `sources/songinfo.py` | Year and genre online: iTunes (genre, dates) + MusicBrainz first-release date (original year, not the remaster) | `lookup` |
| `sources/charts.py` | Top-song lists: Wikipedia (Billboard Year-End Hot 100 by year, decade merge, UK number ones by decade; HTML table parser with rowspans), Last.fm (free key: tag.gettoptracks, chart.gettoptracks), ListenBrainz (artist via MusicBrainz, then popularity; since 2025 needs the user's ListenBrainz token, `Authorization: Token`, kept in Credential Manager as `UltraStarSongManager:listenbrainz`, checked with validate-token; 429 waits `X-RateLimit-Reset-In`: `lb_fetch`, `TokenNeeded`), KaraFun playlist pages (web page, may break). Cached in webcache | `billboard_year`, `billboard_decade`, `uk_number_ones`, `lastfm_tag`, `lastfm_chart`, `listenbrainz_artist`, `karafun`, `parse_wiki_tables`, `SourceError` |
| `sources/ytmatch.py` | Song -> YouTube video: yt-dlp `ytsearch6` (flat, nothing downloaded), `score` ("Official" in the title counts most: it's the release synced lyrics fit; artist channel/VEVO/Topic, title words, length; minus live/cover/karaoke/remix/lyrics... unless in the song title), cache + hand-picked video remembered (bump `CACHE_VERSION` when scoring changes) | `find`, `choose`, `score`, `rank`, `search` |
| `sources/webcache.py` | JSON cache in ~/.ultrastar_song_manager_cache/ (next to the settings file, so tests use a temp one) | `get`, `put` |
| `sources/usdb.py` | USDB (usdb.animux.de) with the user's own login: sign in, search (`interpret`/`title` list filter), chart by id (gettxt textarea), video the chart was timed to (#VIDEO `v=`/`a=` tags, else a comment link), `local_chart` points the header at our files. One request at a time app-wide, >= 1.5 s apart; signs in again when the session runs out. Site details follow usdb_syncer | `Client` (`search`, `find`, `chart`, `details`), `parse_list`, `parse_txt`, `video_url`, `local_chart` |
| `filterexpr.py` | Filter box syntax for Inventory and Music Search: words, "phrases", -not, field=value / field= (blank) / field!= / == / a\|b / > < ranges / yes-no fields; `help_text` for the ? buttons | `Filter`, `help_text`, `tokens` |
| `widgets.py` | Small shared Tk helpers: "?" help button, hover `Tooltip`, per-cell `tree_tooltip`; `list_keys` gives every Treeview list the same keys (Ctrl+A selects all in multi-select lists, Delete = the list's Remove/Delete, Enter + double-click = its main action) and `popup_target` the same right-click (the clicked row joins the selection); right-click menus start with "Select All" and show the keys. Use them for any new list | `help_button`, `Tooltip`, `tree_tooltip`, `list_keys`, `popup_target` |
| `videoplayer.py` | Music Search > Watch: plays a YouTube video in an app window (yt-dlp `video.download` with `WATCH_FORMAT` into a small cache in the webcache folder, OpenCV picture + pygame sound, play/pause/stop/seek/volume/full screen) | `show_video`, `fetch`, `VideoWindow` |
| `queuestate.py` | The Generator and Song Downloads queues remembered between runs in ~/.ultrastar_song_manager_queues.json (beside the settings file; written aside then swapped in): `gui.run_gui` saves 0.5 s after a change (`app.queues_changed`, called by the Generator queue's `q_show` and `DownloadsTab.show`/`update_buttons`) and on close, and restores at start (`editor.queue_restore`, `DownloadsTab.restore`). The song being worked on when the app closed or crashed is queued again (`INTERRUPTED`); a running Downloads queue carries on (`DownloadsTab.resume`), a paused Generator queue stays paused, waiting songs whose mp3 is gone are dropped. No Tk | `load`, `save`, `resumed`, `path` |
| `settings.py` | Remembered settings (library folder, known issues, theme...) in ~/.ultrastar_song_manager.json: written atomically (`fileio.atomic_write`), reads retried; never written after a failed read (a broken file is kept as `.broken`, this run's last good read stands in). Only the GUI process writes it (the worker doesn't touch known issues) | `get`, `put`, `update` |
| `fileio.py` | Safe writes: temp file beside the target + `os.replace` (retried while Windows has it open). Used for charts, settings, header changes, restores | `atomic_write`, `write_text` |
| `credentials.py` | A saved site login (USDB): username + "signed in" in the settings file, password in the user's Windows Credential Manager (generic credential `UltraStarSongManager:usdb`, advapi32 CredWriteW/CredReadW/CredDeleteW); `vault` is swapped for an in-memory store in tests (conftest) | `save_login`, `load_login`, `has_valid_login`, `WindowsVault` |
| `worker.py` | Runs `generate` in a separate process so the GUI never freezes; Stop kills the process tree (incl. Demucs) on a thread of its own; `poll`/`stop` never wait (a finished process is joined with `join(0)` on later polls, a silent death is reported after `GRACE_S`) | `Job.start/poll/stop`, `kill_tree` |
| `cli.py` | argparse entry point | `main` |
| `compare.py` | Generated vs validated chart metrics | `main`, `parse`, `words` |
| `score.py` | Fuller curated-vs-generated metrics for `batch_evaluate.py` (words found, start timing, coverage/precision, octave-free pitch, agreement); words paired by a time-aware global alignment so a chorus pairs with the nearby repeat (difflib paired wrong repeats: tens of seconds of fake timing error) | `parse`, `compare`, `match_words`, `worst_words`, `lyric_lines` |
| `feedback.py` | Learning from manual edits: snapshot of each generated chart (`<song>/.autogen/`), library scan for charts edited since, note-by-note diff (time-aware alignment), aggregated report in `feedback/` | `save_snapshot`, `archive_if_edited`, `diff_charts`, `scan_library`, `write_report` |
| `learn.py` | Learning from Chart Editor edits: every editor save (and every regeneration of an edited chart) stores what was corrected against the `.autogen` snapshot in `<library>/.cache/learned.json`; generation (`Options.learn_edits`, `--no-learn`) applies library-wide line start/end biases (3+ songs, 40+ line starts, shrunk, capped 100 ms), the preferred golden share, and a song's own offset/octave. Only snapshots with a confidence score (2026-11-29 on) count; what was applied is stored in the snapshot (`info.learned`) and added back, so a correction isn't forgotten | `record`, `lessons`, `adjustments`, `apply` |
| `confidence.py` | 0-100 confidence per generated chart (about the agreement with a hand chart to expect), weights fitted on the 100-song evaluation (Spearman 0.42 leave-one-out): voiced share of note time, key fit, synced line starts matched, words outside their synced line, filler share; penalties for no Demucs / no lyrics / unheard lyrics. Logged, kept in the snapshot, shown in the Inventory (Confidence column, `conf<65`) | `score`, `voiced_fraction`, `describe`, `from_snapshot` |
| `backups.py` | Dated copies before any chart is overwritten (Generate, editor save, header changes, rename, restore, Health Check fixes) in `<song>/.backups/*.bak` + `index.json`, newest 10 kept; Inventory > Backups... views/restores. `make_backup` returns None only for "no file / same as the newest copy" and raises `BackupFailed` when it can't copy: callers then leave the chart alone | `make_backup`, `list_backups`, `restore` |
| `health.py` | Library Health Check (Inventory button): missing/broken files, files blank on disk (`looks_blank`: a third of 12 sampled 4 KB blocks all zeros, what an interrupted copy or failing drive leaves; `Problem.damaged` names mp3/video/cover and the Inventory remembers them as the issue `damaged on disk: mp3, video` via `inventory_tab.sync_damage`, forgotten once they read fine; `library.issue_kinds`: Needs repair / Missing columns follow it, Find Covers picks up damaged covers; batch Generate leaves blank mp3s out), header/note problems, notes past the end of the music, non-UTF-8, duplicates, low confidence never edited; safe fixes (preview/medley tags, UTF-8, note order - not offered while note lines can't be read), threaded | `check_song`, `check_library`, `fix`, `summary` |

Dependency direction: `core` <- analysis modules (`audio`, `pitch`, `lyrics`, `align`,
`notes`, `chart`, `metadata`) <- `pipeline` <- `gui` / `cli`. Analysis modules must not
import `pipeline`, `gui` or `cli`. Entry scripts must keep their `if __name__ == "__main__":` guard: the worker uses
multiprocessing "spawn", which re-imports the main module. Heavy libraries (librosa, faster_whisper, torch,
pygame, tkinter) are imported inside functions so tests stay fast.

Tests mirror the modules: `tests/test_lyrics.py` (lyrics + align), `test_notes.py`
(notes, pitch, round trip), `test_chart.py` (lines, golden, headers, folders),
`test_misc.py` (metadata, Demucs fallback, CLI, pipeline wiring), `test_preview_gui.py`
and `test_editor_gui.py` (Tk, skipped without a display), `test_chartdoc.py` (editor model), `test_player.py` (Song Preview), `test_worker.py` (worker process, Stop), `test_fill.py`, `test_theme.py`, `test_library.py`
(library + settings), `test_sources.py` (yt-dlp/cover/ffmpeg), `test_batch.py`, `test_inventory_gui.py`, `test_songinfo.py`, `test_feedback.py`, `test_charts.py` (chart lists, offline samples), `test_ytmatch.py` (video scoring, cache), `test_songmatch.py` (library matching), `test_search_gui.py` (Music Search tab), `test_filterexpr.py` (filter syntax), `test_videoplayer.py` (Watch cache), `test_backups.py`, `test_confidence.py`, `test_health.py`, `test_learn.py`, `test_usdb.py` (USDB client against a fake site, login storage, Music Search rows, downloads using a USDB chart).
`test_pipeline_e2e.py` (whole `generate()` on a synthetic song), `test_compare.py`, `test_score.py`, `test_batch_evaluate.py` (overnight run: fake mode end to end, library untouched, pipeline options), `test_more_units.py` (LRCLIB, tags/covers, rename/trash, yt-dlp download, ffmpeg, Whisper), `test_main_window_gui.py` (main window + Downloads queue), `test_real_charts.py` (every library chart loads and round-trips), `test_run_tests.py` (which tests the pre-commit hook picks), `test_accuracy.py` (real songs, marker `accuracy`), `test_fastviterbi.py` (quick pYIN decoder = librosa's path), `test_fasttheme.py` (theme twins: same pixels, same sizes), `test_videosync.py` (#VIDEOGAP from shifted synthetic sound), `test_queuestate.py` (queues saved and restored across app runs), `test_guide.py` (User Guide window: parsed text, contents links, theme switch).
`tests/conftest.py` stubs the online year/genre lookup so tests stay offline, gives each test its own settings file and turns a missing third-party module into a skip. Patch names where they are used, e.g.
`monkeypatch.setattr(pipeline, "transcribe", ...)`, `monkeypatch.setattr(cli, "generate", ...)`.

## Where new features go

- Getting raw material (videos, audio, covers) goes in `ultrastar/sources/`: each module takes
  a URL/path and returns local file paths; no UltraStar logic.
- `batch.py` stays a thin loop over existing functions; new tabs get their own `*_tab.py`
  and talk to the rest through the `app` namespace built in `gui.run_gui`.
- New `Options` fields go in `core.py`; wire CLI flags in `cli.py` and GUI controls in
  `gui.py`; `pipeline.generate` is the only place that strings chart steps together.
- Downloads are for the user's own library: no cookies, logins or restriction bypassing.

## Hard-won facts (don't re-learn these)

- UltraStar time: `seconds = GAP/1000 + beat * 15 / BPM` (`BEAT_NUM = 15`), never 60/BPM.
- Tone 0 = MIDI 48 (`PITCH_BASE`). Tests assert both; don't change them.
- Hand-made charts: <= 8 words per line, golden notes = phrase-final runs worth ~10-15%
  of points (~7% of sung beats), backing vocals in brackets left out.
- Repeated choruses: `align_tokens` (Needleman-Wunsch, earliest repeat on ties) replaced
  difflib, which jumped choruses to the wrong repeat.
- Whisper hears words in instrumental intros; `drop_isolated_anchors` and the activity
  mask handle it.

## Before tuning generation accuracy: read the feedback report

Every generation keeps the chart as generated in `<song>/.autogen/<Artist - Title>.txt.autogen`
with `.autogen.json` (settings, time, sha256); an edited chart that gets regenerated is kept
in `.autogen/history/<time>/` first. Hand edits in the Chart Editor are therefore measurable.

1. Refresh the report: `python ultrastar_song_manager.py --feedback` (or Inventory tab >
   "Accuracy Report"). It writes `feedback/latest.md` (summary) and `feedback/latest.json`
   (every changed note with auto/edited beat, length, pitch, time), plus dated copies in
   `feedback/reports/` to compare before/after a change.
2. Read `feedback/latest.md` first: the "Most common error patterns" list is ranked by how
   many notes each pattern touched; fix the top ones. "Manual edits" (snapshot vs now) is the
   ground truth for the current generator; "Reference charts" compares hand-made `* Good.txt` / `*.txt.orig` charts with
   the latest auto chart (may be from an older generator if the song has no snapshot).
3. Sign convention: shifts are edited minus auto, so `+` = the person moved it later / higher /
   longer. `resid_ms` is the shift after removing the song-wide offset (a GAP change).
4. Use the JSON's `settings` per song to see which options produced the errors, and
   `worst` + timestamps to open the passage in the editor (`--edit chart.txt`).
5. After a change, regenerate a few edited songs and rerun the report: the archived pairs keep
   the old evidence, and the new snapshot shows whether the pattern shrank.
