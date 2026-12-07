# UltraStar Song Manager

Turns a song into an [UltraStar](https://usdx.eu/) karaoke chart (lyrics, syllable
timing and pitch), and keeps your karaoke library in order. For Windows 10 and 11.

- **UltraStar Generator**: MP3 in, chart out. Demucs isolates the vocals, Whisper hears
  the words, time-synced lyrics come from LRCLIB, pYIN tracks the pitch, and the app
  writes the `.txt` with golden notes, line breaks, preview/medley tags and (optionally)
  duets. A queue runs one song after another.
- **UltraStar Inventory**: every song folder at a glance (chart, audio, video, cover,
  year, genre, confidence), with a filter box, a Health Check, cover search, renaming,
  backups and repairs.
- **Music Search**: Billboard, UK number ones, Last.fm, ListenBrainz and KaraFun lists,
  marked with what you already have, each matched to a YouTube video.
- **Song Downloads**: links or picked songs become song folders (MP3, video, cover,
  year/genre) and go straight on to the generator, or use a chart from USDB with your
  own USDB login.
- **Chart Editor** and **Preview Song**: fix a chart on a piano roll while it plays, and
  watch it like the game shows it.

## Install

### With the installer (recommended)

1. From the [latest release](../../releases/latest), download
   `UltraStarSongManager-Setup-<version>.exe` and run it. It needs no administrator
   rights. Windows SmartScreen may say it doesn't know the publisher: click
   **More info**, then **Run anyway**.
2. Setup copies the app to `%LOCALAPPDATA%\Programs\UltraStar Song Manager` and then
   downloads a private Python 3.11 and the libraries into that folder, with a progress
   bar; it takes 5 to 30 minutes depending on your connection.
3. Start **UltraStar Song Manager** from the Start menu or the Desktop, and pick the
   folder that holds (or will hold) your song folders.

### From the zip

Download `UltraStarSongManager-<version>.zip`, unzip it anywhere you like, double-click
**Install.bat**, then start the app with **run.bat**. Same result, without Setup.

### What gets installed

Everything lives in the app's folder: `.tools\` (uv and Python 3.11) and `.venv\` (the
libraries). Nothing is added to the system Python or the PATH.

| Your PC | PyTorch build | Download |
|---|---|---|
| NVIDIA card with 3 GB or more and a driver from 2023 or later (528.33+) | CUDA 12.6: Demucs and Whisper run on the card | about 3 GB |
| Anything else | CPU: works the same, generating takes a few times longer | about 1 GB |

The first song you generate also downloads the models once (Whisper *medium*, Demucs
and the wav2vec2 aligner, about 2 GB) into your user profile's `.cache` folder.

To change your mind later (a new graphics card, an updated driver), run **Install.bat**
again; it also repairs a broken install and updates yt-dlp, which YouTube downloads
depend on. `Install.bat -Torch cpu` or `-Torch gpu` forces the choice.

You need: 64-bit Windows 10 or 11, an internet connection and about 6 GB of free disk
space. ffmpeg is included (imageio-ffmpeg); a system ffmpeg on the PATH is used first if
you have one.

## First steps

[USER_GUIDE.html](USER_GUIDE.html) is a short guide for everyday use, for people new to the app; it comes with
the zip and Setup (Start menu: *UltraStar Song Manager - User Guide*, or **User Guide** in the app).

1. **Song library**: the folder with one sub-folder per song (`Artist - Title`), as
   UltraStar Deluxe uses. Change it with **Change...** at the top.
2. **Generate a chart**: on the UltraStar Generator tab, pick an MP3 (artist and title
   are guessed from its tags or name) and press **Generate**. Lyrics are looked up on
   LRCLIB; you can also give your own lyrics file. The chart and the files go to
   `<library>\Artist - Title\`.
3. **Check it**: **UltraStar File Editor** opens the chart on a piano roll with the song
   playing; **Preview Song** (Inventory tab) plays it like the game.
4. **Find songs**: the Music Search tab lists popular songs; **Add to Downloads** fetches
   them, and the Song Downloads tab turns each into a song folder and a chart.

Settings are kept in `%USERPROFILE%\.ultrastar_song_manager.json`. A USDB password is
stored only in the Windows Credential Manager. The optional Last.fm lists need a free
Last.fm API key (the app explains how to get one).

### Command line

```
run.bat song.mp3 [options]          # generate one chart (run.bat --help lists the options)
run.bat --edit "path\to\chart.txt"  # open the Chart Editor
```

## Troubleshooting

- **"isn't set up yet"** when starting: run **Install.bat** in the app's folder.
- **Setup said downloading the components did not finish**: its message and
  `install.log` in the app's folder say why. Run *UltraStar Song Manager - repair or
  update libraries* from the Start menu (or **Install.bat**) to try again. Behind a firewall or proxy, the downloads from github.com (uv and Python),
  pypi.org and download.pytorch.org must be allowed.
- **Generating doesn't use the graphics card**: the generator's log says which device it
  uses. Update the NVIDIA driver, then run **Install.bat** again.
- **Out of GPU memory**: the app falls back to the CPU for Whisper on its own. Cards with
  less than 3 GB get the CPU build automatically.
- **YouTube downloads fail**: run **Install.bat** again to get the newest yt-dlp.

## Uninstall

Use *Settings > Apps* (if you used Setup) or delete the app's folder (zip). This removes
the app, its Python and its libraries. Your song library is never touched. The models
are in `%USERPROFILE%\.cache\huggingface` and `%USERPROFILE%\.cache\torch`, and the
settings in `%USERPROFILE%\.ultrastar_song_manager.json`, if you want those gone too.

## Please note

The app downloads songs, videos, lyrics, covers and charts from the internet for your
own karaoke use. Respect copyright and the sites' terms: only download what you are
allowed to. Song files are never part of this repository.

## For developers

```
git clone <this repository>
cd ultrastar_song_manager
Install.bat                       # or your own venv: pip install -r requirements.txt
.venv\Scripts\activate
pip install -r requirements-dev.txt
python run_tests.py               # quick tests, 1-2 minutes
python run_tests.py install-hook  # pre-commit check
```

`CLAUDE.md` has the module map and the testing rules; `HANDOFF.md` the project's history
and GPU set-up notes.

### Making a release

1. Update `installer/requirements-lock.txt` if the libraries changed
   (`python installer/make_lock.py` in a venv that passes `python run_tests.py full`).
2. Put the version's "What's new" at the top of `installer/release-notes.md` (it opens the
   release page).
3. Tag and push:

   ```
   git tag v1.0.0
   git push origin v1.0.0
   ```

4. The **Release** workflow (`.github/workflows/release.yml`) builds
   `UltraStarSongManager-Setup-1.0.0.exe` (Inno Setup), `UltraStarSongManager-1.0.0.zip`
   and `SHA256SUMS.txt`, and publishes them as the GitHub release for the tag.
   *Run workflow* on the Actions tab builds the same files as a test, without a release.

The **Tests** workflow runs the quick suite on Windows (CPU PyTorch) for every push and
pull request.

## Credits

Built on [Demucs](https://github.com/facebookresearch/demucs),
[faster-whisper](https://github.com/SYSTRAN/faster-whisper),
[librosa](https://librosa.org/), [PyTorch](https://pytorch.org/),
[yt-dlp](https://github.com/yt-dlp/yt-dlp), [Sun Valley ttk](https://github.com/rdbende/Sun-Valley-ttk-theme),
[pygame](https://www.pygame.org/), [OpenCV](https://opencv.org/), [LRCLIB](https://lrclib.net/)
and [uv](https://github.com/astral-sh/uv); each under its own licence.

## Licence

See [LICENSE](LICENSE).
