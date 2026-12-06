"""Safe file writes for the song library (no Tk, standard library only).

A chart, index or settings file is never written in place: the new contents go
to a temp file in the same folder, which then replaces the old file in one step
(os.replace).  A crash, Stop or failing drive mid-write leaves the old file, not
a cut-off one."""
import os
import tempfile
import time


def atomic_write(path, data, retries=10):
    """Write bytes to path atomically (temp file beside it + os.replace; the
    replace is retried briefly, since Windows refuses while another program
    has the file open)."""
    folder = os.path.dirname(os.path.abspath(path))
    fd, tmp = tempfile.mkstemp(prefix=os.path.basename(path) + ".", suffix=".tmp",
                               dir=folder)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        for i in range(retries):
            try:
                os.replace(tmp, path)
                return
            except PermissionError:
                if i == retries - 1:
                    raise
                time.sleep(0.05 * (i + 1))
    finally:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass


def write_text(path, text, encoding="utf-8", errors="strict"):
    """atomic_write for text (newlines written as they are, no CRLF)."""
    atomic_write(path, text.encode(encoding, errors))


def keep_original(chart):
    """The one-off '<chart>.bak' next to a chart: a copy of the very first
    original, made before the first overwrite and never replaced.  Nothing to
    do without a chart or when the .bak is there.  -> the .bak path or None."""
    if not chart or not os.path.isfile(chart):
        return None
    bak = chart + ".bak"
    if os.path.exists(bak):
        return None
    with open(chart, "rb") as f:
        atomic_write(bak, f.read())
    return bak
