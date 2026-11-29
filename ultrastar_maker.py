#!/usr/bin/env python3
"""
UltraStar Song Manager - generate UltraStar karaoke .txt files from an MP3.

The code lives in the `ultrastar/` package (module map: CLAUDE.md).  This
launcher keeps the old commands working:

  python ultrastar_maker.py                      -> GUI
  python ultrastar_maker.py song.mp3 [--lyrics lyrics.txt|.lrc] [--no-demucs] ...
  python ultrastar_maker.py --preview chart.txt [--ref validated.txt]

(`python -m ultrastar ...` does the same.)
"""
from ultrastar.cli import main

if __name__ == "__main__":
    main()
