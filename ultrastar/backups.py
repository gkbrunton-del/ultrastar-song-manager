"""Backups before anything overwrites a song's chart.

Every write over an existing chart (a new generation, a Chart Editor save, a
header change from the Inventory, a restore) first copies the chart as it was
into the song folder's .backups/ folder:

    <song>/.backups/<Artist - Title>.txt.20261129-153012.bak
    <song>/.backups/index.json     what each copy is and why it was made

".bak", not ".txt", so UltraStar doesn't list a backup as another song.  The
newest KEEP copies per chart are kept; a copy identical to the newest one is
not made twice.  (The one-off "<chart>.bak" next to the chart, the very first
original, is still made by the editor and the Inventory as before.)

No Tk here."""
import datetime as _dt
import filecmp
import json
import os
import shutil

from .fileio import atomic_write

BACKUP_DIR = ".backups"
INDEX = "index.json"
KEEP = 10


def backup_dir(path):
    return os.path.join(os.path.dirname(os.path.abspath(path)), BACKUP_DIR)


def _index_path(path):
    return os.path.join(backup_dir(path), INDEX)


def _read_index(path):
    try:
        with open(_index_path(path), encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, list) else []
    except (OSError, ValueError):
        return []


def _write_index(path, items):
    p = _index_path(path)
    with open(p + ".part", "w", encoding="utf-8") as f:
        json.dump(items, f, indent=1)
    os.replace(p + ".part", p)


def list_backups(path):
    """Backups of one chart, newest first: [{file, time, reason, original}]
    (file = full path; only copies that still exist)."""
    d = backup_dir(path)
    name = os.path.basename(path).lower()
    out = []
    for it in _read_index(path):
        f = os.path.join(d, it.get("file", ""))
        if it.get("original", "").lower() == name and os.path.isfile(f):
            out.append(dict(it, file=f))
    # copies the index has (of this chart or another: "X.txt.orig" copies
    # start with "X.txt." too) aren't guessed at below
    known = {os.path.normcase(os.path.join(d, it.get("file", ""))) for it in _read_index(path)}
    try:                                       # copies the index lost track of
        for fn in os.listdir(d):
            f = os.path.join(d, fn)
            if (fn.lower().startswith(name + ".") and fn.lower().endswith(".bak")
                    and os.path.normcase(f) not in known):
                stamp = fn[len(name) + 1:-4]
                out.append(dict(file=f, time=stamp, reason="", original=os.path.basename(path)))
    except OSError:
        pass
    out.sort(key=lambda x: x["time"], reverse=True)
    return out


class BackupFailed(OSError):
    """The backup couldn't be made: don't overwrite the chart."""


def make_backup(path, reason="", keep=KEEP, now=None, force=False):
    """Copy `path` into its .backups/ folder before it is overwritten.
    -> the copy's path, or None when no copy is needed (no file yet, or the
    same as the newest copy, unless force: a copy carrying this reason is
    wanted, as Health Check fixes need for their undo).  Raises BackupFailed when the copy can't be
    made: the caller must then leave the chart as it is."""
    try:
        if not os.path.isfile(path):
            return None
        prev = list_backups(path)
        if prev and not force and filecmp.cmp(prev[0]["file"], path, shallow=False):
            return None
        d = backup_dir(path)
        os.makedirs(d, exist_ok=True)
        stamp = (now or _dt.datetime.now()).strftime("%Y%m%d-%H%M%S")
        base = os.path.basename(path)
        fn, n = f"{base}.{stamp}.bak", 1
        while os.path.exists(os.path.join(d, fn)):
            n += 1
            fn = f"{base}.{stamp}-{n}.bak"
        shutil.copy2(path, os.path.join(d, fn))
        items = [it for it in _read_index(path)
                 if os.path.isfile(os.path.join(d, it.get("file", "")))]
        items.append(dict(file=fn, time=stamp if n == 1 else f"{stamp}-{n}",
                          reason=reason, original=base))
        mine = sorted((it for it in items if it.get("original", "").lower() == base.lower()),
                      key=lambda it: it["time"], reverse=True)
        for old in mine[keep:]:
            try:
                os.remove(os.path.join(d, old["file"]))
            except OSError:
                pass
            items.remove(old)
        _write_index(path, items)
        return os.path.join(d, fn)
    except OSError as err:
        raise BackupFailed(f"couldn't back up {os.path.basename(path)} ({err}); "
                           "it was left unchanged") from err


def restore(backup, path):
    """Put a backup back as the chart (the current chart is backed up first,
    so a restore can itself be undone; if that backup fails, nothing is
    restored: BackupFailed).  -> the backup of the current chart."""
    cur = make_backup(path, "before restoring an older copy")
    with open(backup, "rb") as f:
        atomic_write(path, f.read())
    return cur


def describe(item):
    """'29 Nov 2026 15:30 - before Generate' for a list_backups() item."""
    t = item.get("time", "")
    try:
        when = _dt.datetime.strptime(t[:15], "%Y%m%d-%H%M%S").strftime("%d %b %Y %H:%M:%S")
    except ValueError:
        when = t
    return f"{when} - {item['reason']}" if item.get("reason") else when
