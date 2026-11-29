#!/usr/bin/env python3
"""
UltraStar Song Manager - generate UltraStar karaoke .txt files from an MP3.

The code lives in the `ultrastar/` package (module map: CLAUDE.md).

  python ultrastar_song_manager.py                      -> GUI
  python ultrastar_song_manager.py song.mp3 [--lyrics lyrics.txt|.lrc] [--no-demucs] ...
  python ultrastar_song_manager.py --preview chart.txt [--ref validated.txt]

(`python -m ultrastar ...` and the old `ultrastar_maker.py` do the same.)
"""
from ultrastar.cli import main

if __name__ == "__main__":
    main()
