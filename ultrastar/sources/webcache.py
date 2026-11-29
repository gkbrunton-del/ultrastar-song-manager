"""A small JSON cache for things looked up online (chart lists, YouTube
matches), so the Music Search tab doesn't ask the same site twice.

Files live in ~/.ultrastar_song_manager_cache/<name>.json, beside the settings
file (tests point theme.SETTINGS at a temp folder, so they never touch it).

    hit = get("charts", "billboard 1995", max_age=None)   # None if missing / too old
    put("charts", "billboard 1995", rows)
"""
import json
import os
import threading
import time

_lock = threading.Lock()
_mem = {}                  # name -> dict, read once per run


def folder():
    from .. import theme
    return os.path.join(os.path.dirname(theme.SETTINGS) or ".",
                        ".ultrastar_song_manager_cache")


def _path(name):
    return os.path.join(folder(), name + ".json")


def _load(name):
    p = _path(name)
    data = _mem.get(p)
    if data is None:
        try:
            with open(p, encoding="utf-8") as f:
                data = json.load(f)
            if not isinstance(data, dict):
                data = {}
        except (OSError, ValueError):
            data = {}
        _mem[p] = data
    return data


def get(name, key, max_age=None):
    """-> the stored value, or None when missing or older than max_age seconds."""
    with _lock:
        hit = _load(name).get(key)
    if not isinstance(hit, dict) or "value" not in hit:
        return None
    if max_age is not None and time.time() - hit.get("time", 0) > max_age:
        return None
    return hit["value"]


def put(name, key, value):
    with _lock:
        data = _load(name)
        data[key] = {"time": time.time(), "value": value}
        p = _path(name)
        try:
            os.makedirs(os.path.dirname(p), exist_ok=True)
            tmp = p + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False)
            os.replace(tmp, p)
        except OSError:
            pass                          # a cache that can't be written is just slower
