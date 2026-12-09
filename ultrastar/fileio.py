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


def same_bytes(a, b, chunk=1 << 20):
    """True when two files hold the same bytes, read every time.  (filecmp.cmp
    remembers its answers by size and modified time, so a file rewritten with
    other bytes of the same size in the same clock tick still counted as the
    same: a missed backup, an mp3 not replaced.)"""
    try:
        if os.path.getsize(a) != os.path.getsize(b):
            return False
        with open(a, "rb") as fa, open(b, "rb") as fb:
            while True:
                x, y = fa.read(chunk), fb.read(chunk)
                if x != y:
                    return False
                if not x:
                    return True
    except OSError:
        return False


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


# ------------------------------------------------------------ chart text ---
# CP1252 leaves five bytes undefined (0x81 0x8D 0x8F 0x90 0x9D).  Python's codec
# raises on them, and errors="replace" turned them into U+FFFD, which was then
# written back: a silent change.  This handler maps each to the C1 control
# character with the same number, as Windows itself does, and back again, so a
# CP1252 chart read and written again is byte for byte the same.
def _c1_errors(err):
    if isinstance(err, UnicodeDecodeError):
        return chr(err.object[err.start]), err.start + 1
    if isinstance(err, UnicodeEncodeError):
        bad = err.object[err.start:err.end]
        if all(0x80 <= ord(c) <= 0x9F for c in bad):
            return bytes(ord(c) for c in bad), err.end
        return b"?" * len(bad), err.end
    raise err


import codecs  # noqa: E402 - beside the handler it registers

codecs.register_error("cp1252_c1", _c1_errors)
CP1252_ERRORS = "cp1252_c1"


def decode_chart(raw):
    """Chart bytes -> (text, encoding): UTF-8 (a BOM is dropped), else CP1252
    (Windows charts) with its undefined bytes kept (see _c1_errors)."""
    try:
        return raw.decode("utf-8-sig"), "utf-8"
    except UnicodeDecodeError:
        return raw.decode("cp1252", errors=CP1252_ERRORS), "cp1252"


def encode_chart(text, encoding):
    """The reverse of decode_chart (same bytes back for an unchanged chart)."""
    return text.encode(encoding, errors=CP1252_ERRORS if encoding == "cp1252" else "strict")


def c1_count(text):
    """How many characters are C1 controls (CP1252's undefined bytes)."""
    return sum(0x80 <= ord(c) <= 0x9F for c in text)


def lead_word_spaces(texts):
    """Syllable texts of one singer's notes, in order -> the same texts with
    every word break written as a space at the START of the word's first
    syllable.  UltraStar allows either side: many charts (UltraSinger,
    UltraStar Creator) end a word with a space instead, often on a held
    "~ " note ("would", "~ ", "like").  Reading only leading spaces, the app
    showed such words joined ("wouldlike").  Only spaces move; nothing else
    in the text changes."""
    out = list(texts)
    for i in range(1, len(out)):
        prev, cur = out[i - 1], out[i]
        if prev[-1:] == " " and cur and cur[:1] != " ":
            out[i - 1] = prev.rstrip(" ")
            out[i] = " " + cur
    return out
