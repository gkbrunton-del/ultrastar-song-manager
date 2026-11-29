#!/usr/bin/env python3
"""Launcher for ultrastar/compare.py (kept so existing commands keep working).

    python compare_ultrastar.py "Good.txt" "Generated.txt"
"""
import sys

from ultrastar.compare import main, parse, words  # noqa: F401  (re-exported)

if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    main(sys.argv[1], sys.argv[2])
