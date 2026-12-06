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


def _read_file(p):
    try:
        with open(p, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _load(name):
    p = _path(name)
    data = _mem.get(p)
    if data is None:
        data = _mem[p] = _read_file(p)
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
    """Store a value.  The GUI and the worker process both write these files:
    the file is read again just before writing (so what the other process
    added since is kept) and replaced in one step from a temp file of its own."""
    from ..fileio import atomic_write
    with _lock:
        p = _path(name)
        data = _load(name)
        data.update(_read_file(p))
        data[key] = {"time": time.time(), "value": value}
        try:
            os.makedirs(os.path.dirname(p), exist_ok=True)
            atomic_write(p, json.dumps(data, ensure_ascii=False).encode("utf-8"))
        except OSError:
            pass                          # a cache that can't be written is just slower
