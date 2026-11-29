"""Small remembered settings (library folder, ...) in ~/.ultrastar_song_manager.json,
the same file theme.py keeps the dark/light mode in."""
import json
import os

from .theme import SETTINGS


def _read():
    try:
        with open(SETTINGS, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def get(key, default=None):
    return _read().get(key, default)


def put(key, value):
    data = _read()
    data[key] = value
    try:
        os.makedirs(os.path.dirname(SETTINGS) or ".", exist_ok=True)
        with open(SETTINGS, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=1)
    except OSError:
        pass
