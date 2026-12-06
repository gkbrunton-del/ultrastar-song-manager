"""The Generator and Song Downloads queues, remembered between runs, so a
crash or an accidental close doesn't lose them: the app writes them (a short
moment after each change, and on close) to ~/.ultrastar_song_manager_queues.json,
next to the settings file, and reads them back at the next start.  A song that
was being worked on when the app went away is queued again, first in line.
No Tk."""
import json
import os

from . import settings

VERSION = 1
INTERRUPTED = "Waiting (interrupted when the app closed)"


def path():
    """Beside the settings file (tests give each test its own)."""
    return os.path.splitext(settings.SETTINGS)[0] + "_queues.json"


def load():
    """-> {"generator": {...}, "downloads": {...}} as last saved, or {}."""
    try:
        with open(path(), encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict) or data.get("version") != VERSION:
        return {}
    return data


def save(generator, downloads):
    """Write both queues at once; a half-written file is never left behind
    (written aside, then swapped in).  -> True when written."""
    data = {"version": VERSION, "generator": generator, "downloads": downloads}
    p = path()
    tmp = p + ".tmp"
    try:
        os.makedirs(os.path.dirname(p) or ".", exist_ok=True)
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=1)
        os.replace(tmp, p)
        return True
    except (OSError, TypeError, ValueError):
        try:
            os.remove(tmp)
        except OSError:
            pass
        return False


def resumed(items, waiting="waiting", working=("working",)):
    """Items as saved (same order), with the one that was being worked on put
    back to waiting and marked as interrupted.  -> (items, n_interrupted)."""
    out, n = [], 0
    for it in items or []:
        if not isinstance(it, dict):
            continue
        it = dict(it)
        if it.get("state") in working:
            it["state"], it["status"] = waiting, INTERRUPTED
            n += 1
        out.append(it)
    return out, n
