"""Small remembered settings (library folder, ...) in ~/.ultrastar_song_manager.json,
the same file theme.py keeps the dark/light mode in.

The file is shared by the GUI and its worker processes, so it is never written
in place: a write goes to a temp file beside it that then replaces it in one
step (os.replace), and a reader never sees half a file.  A read that fails
(the file locked for a moment, or broken) is retried; if it still fails,
nothing is written over it, so one bad read can't wipe the other settings."""
import json
import os
import threading
import time

from .fileio import atomic_write
from .theme import SETTINGS

_lock = threading.Lock()
_last_good = {}      # path -> the last settings read whole


class Unreadable(Exception):
    """The settings file is there but can't be read (locked or broken)."""


def _read(path=None, tries=6):
    """-> the settings dict ({} when there is no file yet).
    Raises Unreadable when the file is there but can't be read after a few
    tries; a broken (not JSON) file is first kept aside as '<file>.broken' and
    the last good read (this run) stands in for it, so nothing is lost."""
    path = path or SETTINGS
    err = None
    for i in range(tries):
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            data = data if isinstance(data, dict) else {}
            _last_good[path] = dict(data)
            return data
        except FileNotFoundError:
            return {}
        except (OSError, ValueError) as e:
            err = e
            time.sleep(0.02 * (i + 1))
    if isinstance(err, ValueError):
        # Our own writes are atomic, so a file that stays broken this long was
        # damaged some other way: keep it for the user, never write over it.
        try:
            os.replace(path, path + ".broken")
        except OSError:
            raise Unreadable(f"{path}: {err}") from None
        return dict(_last_good.get(path, {}))
    raise Unreadable(f"{path}: {err}")


def write_json(path, data, indent=1):
    """Write data as JSON to path atomically (fileio.atomic_write)."""
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    atomic_write(path, json.dumps(data, indent=indent).encode("utf-8"))


def get(key, default=None, path=None):
    try:
        return _read(path).get(key, default)
    except Unreadable:
        return default


def update(changes, path=None):
    """Set several keys at once.  -> True if saved, False if the file couldn't
    be read (nothing written then) or written."""
    path = path or SETTINGS
    with _lock:
        try:
            data = _read(path)
        except Unreadable:
            return False
        data.update(changes)
        try:
            write_json(path, data)
        except OSError:
            return False
    return True


def put(key, value, path=None):
    return update({key: value}, path)
