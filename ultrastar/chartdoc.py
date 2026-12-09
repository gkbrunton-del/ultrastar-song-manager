"""Editable UltraStar chart for the Chart Editor: notes kept in beats, every
edit undoable, saved back with the original header lines and a one-off
backup of the file as it was before the first save.

No Tk here, so it is tested without a display."""
import copy
import math
import os

from .core import BEAT_NUM
from .fileio import decode_chart

KINDS = {":": "Normal", "*": "Golden", "F": "Freestyle", "R": "Rap", "G": "Golden rap"}
UNDO_LIMIT = 300


def backup_path(path):
    """Where the untouched original is kept: 'Song.txt' -> 'Song.txt.bak'.
    A .bak extension so UltraStar doesn't list the backup as a second song."""
    return path + ".bak"


PUNCT = ",.!?;:\"'…"


def _bare(text):
    return text.strip().strip("~").rstrip(PUNCT).strip().lower()


class ChartDoc:
    """Notes are dicts: id, kind, beat, length, pitch, text, br.
    br is None, or the beat of the line break ('- beat') right before the note."""

    def __init__(self, path):
        self.path = path
        self.header = []           # raw '#TAG:value' lines in file order
        self.notes = []
        self.read_only = ""        # reason the file can't be saved back, if any
        self.duet = False          # P1/P2 sections: each note has "singer" 1 or 2
        self._next_id = 0
        self._undo, self._redo = [], []
        self.saved_state = None
        self._load(path)
        self.saved_state = self._state()

    # ---- reading ------------------------------------------------------
    def _load(self, path):
        with open(path, "rb") as f:
            raw = f.read()
        text = decode_chart(raw)[0]
        pending_br = None
        self.bad_lines = []        # note lines that can't be read (M3)
        singer = 0                 # 0 = solo; 1 / 2 after a P1 / P2 line (duets)
        first_of = set()           # singers whose first note has been read
        for ln in text.splitlines():
            s = ln.rstrip("\r")
            if s.startswith("#"):
                if not self.notes and pending_br is None:
                    self.header.append(s)
            elif len(s) > 2 and s[0] in ":*FRG" and s[1] == " ":
                p = s.split(" ", 4)
                try:
                    b, l, pt = int(p[1]), int(p[2]), int(p[3])
                except (ValueError, IndexError):
                    self.bad_lines.append(s)        # kept out, so no saving (below)
                    continue
                n = self._new(s[0], b, l, pt, p[4] if len(p) > 4 else "",
                              pending_br if singer in first_of else None)
                n["singer"] = singer
                first_of.add(singer)
                self.notes.append(n)
                pending_br = None
            elif s.startswith("-"):
                parts = s.split()
                try:
                    pending_br = int(parts[1]) if len(parts) >= 2 else -1
                except ValueError:
                    pending_br = -1
                if singer not in first_of:
                    pending_br = None
            elif s.strip() in ("P1", "P2"):
                singer, pending_br = int(s.strip()[1]), None
                self.duet = True
            elif s.strip() == "P3":
                self.read_only = "charts with notes for both singers (P3) can be viewed " \
                                 "but not edited"
            elif s.strip() == "E":
                break
        # a word ending in a space ("~ " then "like") reads as a leading space
        from .fileio import lead_word_spaces
        for sg in {n["singer"] for n in self.notes}:
            part = [n for n in self.notes if n["singer"] == sg]
            for n, t in zip(part, lead_word_spaces([n["text"] for n in part])):
                n["text"] = t
        if not self.tag("BPM"):
            raise ValueError(f"{os.path.basename(path)} has no #BPM line - "
                             "not an UltraStar chart?")
        if self.tag("RELATIVE").lower() in ("yes", "true", "1"):
            self.read_only = "#RELATIVE charts can be viewed but not edited"
        if self.bad_lines and not self.read_only:
            n = len(self.bad_lines)
            self.read_only = (f"{n} note line(s) can't be read (e.g. "
                              f"{self.bad_lines[0][:40]!r}); saving would drop them - "
                              "fix them in a text editor first")
        # '-' lines without a usable beat: put the break where the gap is
        self.sort()
        for i, n in enumerate(self.notes):
            if n["br"] == -1:
                p = self.prev_of(i)
                n["br"] = None if p is None else p["beat"] + p["length"]

    def _new(self, kind, beat, length, pitch, text, br=None):
        self._next_id += 1
        return dict(id=self._next_id, kind=kind, beat=int(beat), length=max(1, int(length)),
                    pitch=int(pitch), text=text, br=br, singer=0)

    def tag(self, name):
        for h in self.header:
            k, _, v = h[1:].partition(":")
            if k.strip().upper() == name:
                return v.strip()
        return ""

    def set_tag(self, name, value):
        for i, h in enumerate(self.header):
            if h[1:].partition(":")[0].strip().upper() == name:
                self.header[i] = f"#{h[1:].partition(':')[0]}:{value}"
                return
        self.header.append(f"#{name}:{value}")

    @property
    def bpm(self):
        return float(self.tag("BPM").replace(",", "."))

    @property
    def gap_ms(self):
        try:
            return float((self.tag("GAP") or "0").replace(",", "."))
        except ValueError:
            return 0.0

    # ---- time <-> beat (seconds = GAP/1000 + beat * 15 / BPM) ------------
    def beat_len(self):
        return BEAT_NUM / self.bpm

    def to_sec(self, beat):
        return self.gap_ms / 1000.0 + beat * self.beat_len()

    def to_beat(self, sec):
        return (sec - self.gap_ms / 1000.0) / self.beat_len()

    # ---- lookup -------------------------------------------------------
    def sort(self):
        self.notes.sort(key=lambda n: (n["beat"], n["id"]))
        seen = set()
        for n in self.notes:                    # each singer's first note starts no break
            if n.get("singer", 0) not in seen:
                n["br"] = None
                seen.add(n.get("singer", 0))

    def prev_of(self, i):
        """The note before note i sung by the same singer (duets), or None."""
        s = self.notes[i].get("singer", 0)
        for j in range(i - 1, -1, -1):
            if self.notes[j].get("singer", 0) == s:
                return self.notes[j]
        return None

    def singers(self):
        """[0] for a solo chart, [1, 2] for a duet."""
        return sorted({n.get("singer", 0) for n in self.notes}) or [0]

    def set_singer(self, ids, singer):
        """Give notes to singer 1 or 2 (makes the chart a duet)."""
        ns = [n for n in self.notes if n["id"] in ids and n.get("singer", 0) != singer]
        if not ns or singer not in (1, 2):
            return False
        self.checkpoint()
        if not self.duet:
            for n in self.notes:
                n["singer"] = n.get("singer") or 1
            self.duet = True
        for n in ns:
            n["singer"] = singer
            n["br"] = None
        self.sort()
        for i, n in enumerate(self.notes):         # a moved note starts its own line
            if n["id"] in ids and self.prev_of(i) is not None:
                self._set_break(n, True)
        return True

    def by_id(self, nid):
        for n in self.notes:
            if n["id"] == nid:
                return n
        return None

    def index(self, nid):
        for i, n in enumerate(self.notes):
            if n["id"] == nid:
                return i
        return -1

    def break_beat(self, i):
        """Beat of the '- ' line before note i (None if it doesn't start a
        line); kept between the previous note's start and this note's start."""
        n = self.notes[i]
        if i == 0 or n["br"] is None:
            return None
        p = self.prev_of(i)
        if p is None:
            return None
        if p["beat"] <= n["br"] <= n["beat"]:
            return n["br"]
        return max(p["beat"], min(p["beat"] + p["length"], n["beat"]))

    def song(self):
        """The dict the piano roll draws (same shape as chart.load_ultrastar)."""
        out, cuts = [], []
        for i, n in enumerate(self.notes):
            if self.break_beat(i) is not None:
                cuts.append(self.to_sec(self.break_beat(i)))
            out.append(dict(id=n["id"], kind=n["kind"], pitch=n["pitch"], text=n["text"],
                            start=self.to_sec(n["beat"]),
                            end=self.to_sec(n["beat"] + n["length"])))
        for n, o in zip(self.notes, out):
            o["singer"] = n.get("singer", 0)
        lines = []
        for s in self.singers():
            cur = []
            for n, o in zip(self.notes, out):
                if n.get("singer", 0) != s:
                    continue
                if n["br"] is not None and cur:
                    lines.append(cur)
                    cur = []
                cur.append(o)
            if cur:
                lines.append(cur)
        lines.sort(key=lambda l: l[0]["start"])
        info = [(l[0]["start"], l[-1]["end"],
                 "".join(x["text"] for x in l if x["text"].strip() != "~").strip())
                for l in lines]
        mp3 = self.tag("MP3") or self.tag("AUDIO")
        if mp3:
            mp3 = os.path.join(os.path.dirname(os.path.abspath(self.path)), mp3)
        return dict(notes=out, lines=info, cuts=cuts, mp3=mp3,
                    end=max((o["end"] for o in out), default=0.0))

    # ---- undo / redo --------------------------------------------------
    def _state(self):
        return (copy.deepcopy(self.notes), list(self.header))

    def checkpoint(self):
        """Call before every change: remembers the chart for Undo."""
        self._undo.append(self._state())
        del self._undo[:-UNDO_LIMIT]
        self._redo.clear()

    def drop_checkpoint(self):
        """Forget the last checkpoint (a drag that ended where it started)."""
        if self._undo:
            self._undo.pop()

    def can_undo(self):
        return bool(self._undo)

    def can_redo(self):
        return bool(self._redo)

    def undo(self):
        if not self._undo:
            return False
        self._redo.append(self._state())
        self.notes, self.header = self._undo.pop()
        return True

    def redo(self):
        if not self._redo:
            return False
        self._undo.append(self._state())
        self.notes, self.header = self._redo.pop()
        return True

    @property
    def dirty(self):
        return self._state() != self.saved_state

    # ---- song start (GAP) ---------------------------------------------
    def min_beat(self):
        """Earliest beat a note may start on: 0 s into the song. Beats below 0
        are allowed while editing; normalize() turns them back into beat 0
        by lowering GAP, so no note moves in time."""
        return -int(math.floor(self.gap_ms / 1000.0 / self.beat_len() + 1e-9))

    def _write_gap(self, gap_ms):
        g = round(gap_ms, 3)
        self.set_tag("GAP", (f"{g:.3f}".rstrip("0").rstrip(".")) if g % 1 else str(int(g)))

    def _shift_all(self, k):
        """Add k beats to every note and take k beats off GAP: all notes keep
        their time in the song."""
        if not k:
            return
        self._write_gap(self.gap_ms - k * self.beat_len() * 1000.0)
        for n in self.notes:
            n["beat"] += k
            if n["br"] is not None:
                n["br"] += k

    def normalize(self):
        """Notes moved before beat 0: lower GAP to the earliest one instead."""
        if self.notes:
            lo = min(n["beat"] for n in self.notes)
            if lo < 0:
                self._shift_all(-lo)

    def gap_to_first_note(self):
        """Set GAP to the first note's time (it becomes beat 0) without
        moving any note."""
        if not self.notes or self.notes[0]["beat"] == 0:
            return False
        self.checkpoint()
        self._shift_all(-self.notes[0]["beat"])
        return True

    # ---- edits (each makes its own checkpoint) ------------------------
    def move(self, ids, dbeat=0, dpitch=0, checkpoint=True):
        ns = [n for n in self.notes if n["id"] in ids]
        if not ns or (not dbeat and not dpitch):
            return False
        dbeat = max(dbeat, self.min_beat() - min(n["beat"] for n in ns))   # not before 0 s
        if checkpoint:
            self.checkpoint()
        for n in ns:
            n["beat"] += dbeat
            n["pitch"] += dpitch
            if n["br"] is not None:
                n["br"] += dbeat
        self.sort()
        self.normalize()
        return True

    def resize(self, nid, start=None, length=None, checkpoint=True):
        """Set a note's start beat and/or length (length >= 1)."""
        n = self.by_id(nid)
        if n is None:
            return False
        start = n["beat"] if start is None else max(self.min_beat(), int(start))
        length = n["length"] if length is None else max(1, int(length))
        if (start, length) == (n["beat"], n["length"]):
            return False
        if checkpoint:
            self.checkpoint()
        n["beat"], n["length"] = start, length
        self.sort()
        self.normalize()
        return True

    def add(self, beat, length, pitch, text=None):
        """New note; text defaults to '~' when it continues a word, else ' la'."""
        self.checkpoint()
        beat = max(self.min_beat(), int(beat))
        prev = [m for m in self.notes if m["beat"] < beat]
        if text is None:
            text = "~" if prev and prev[-1]["beat"] + prev[-1]["length"] >= beat else " la"
        n = self._new(":", beat, length, pitch, text)
        if self.duet:
            n["singer"] = prev[-1].get("singer", 1) if prev else 1
        self.notes.append(n)
        self.sort()
        self.normalize()
        return n["id"]

    def delete(self, ids):
        ids = set(ids)
        if not any(n["id"] in ids for n in self.notes):
            return False
        self.checkpoint()
        for i, n in enumerate(self.notes):
            # a deleted note that started a line hands the break to the next one
            if n["id"] in ids and n["br"] is not None and i + 1 < len(self.notes):
                nxt = self.notes[i + 1]
                if nxt["id"] not in ids and nxt["br"] is None:
                    nxt["br"] = n["br"]
        self.notes = [n for n in self.notes if n["id"] not in ids]
        self.sort()
        return True

    def set_kind(self, ids, kind):
        ns = [n for n in self.notes if n["id"] in ids and n["kind"] != kind]
        if not ns or kind not in KINDS:
            return False
        self.checkpoint()
        for n in ns:
            n["kind"] = kind
        return True

    def update(self, nid, **attrs):
        """Set any of kind, beat, length, pitch, text, line_break (bool).
        -> True if something changed."""
        n = self.by_id(nid)
        if n is None:
            return False
        if attrs.get("kind") is not None and attrs["kind"] not in KINDS:
            raise ValueError(f"unknown note type {attrs['kind']!r}")
        before, redo = copy.deepcopy(self.notes), list(self._redo)
        self.checkpoint()
        had_break, old_beat = n["br"] is not None, n["beat"]
        for k in ("kind", "beat", "length", "pitch", "text"):
            if attrs.get(k) is not None:
                n[k] = attrs[k]
        n["beat"] = max(self.min_beat(), int(n["beat"]))
        n["length"], n["pitch"] = max(1, int(n["length"])), int(n["pitch"])
        self.sort()
        want = attrs.get("line_break")
        want = had_break if want is None else bool(want)
        if n["beat"] != old_beat:
            n["br"] = None                       # re-placed before the note's new spot
        self._set_break(n, want)
        self.normalize()
        if self.notes == before:                 # nothing really changed
            self._undo.pop()
            self._redo = redo
            return False
        return True

    def _set_break(self, n, on):
        i = self.index(n["id"])
        if i <= 0:
            n["br"] = None
            return
        p = self.prev_of(i)
        if not on or p is None:
            n["br"] = None
        elif n["br"] is None:
            n["br"] = min(p["beat"] + p["length"], n["beat"])

    def toggle_break(self, nid):
        """Start a new lyric line at this note, or join it to the line before."""
        i = self.index(nid)
        if i <= 0:
            return False
        self.checkpoint()
        n = self.notes[i]
        self._set_break(n, n["br"] is None)
        return True

    def split(self, nid):
        """Cut a note in two halves; the second sings on with '~'."""
        n = self.by_id(nid)
        if n is None or n["length"] < 2:
            return None
        self.checkpoint()
        a = n["length"] // 2
        m = self._new(n["kind"], n["beat"] + a, n["length"] - a, n["pitch"], "~")
        n["length"] = a
        self.notes.append(m)
        self.sort()
        return m["id"]

    def merge(self, ids):
        """Join selected neighbouring notes into the first: it spans them all
        and takes their text (held '~' syllables are dropped)."""
        ns = [n for n in self.notes if n["id"] in ids]
        if len(ns) < 2:
            return False
        self.checkpoint()
        first = ns[0]
        end = max(n["beat"] + n["length"] for n in ns)
        first["text"] += "".join(n["text"] for n in ns[1:] if n["text"].strip() != "~")
        first["length"] = end - first["beat"]
        drop = {n["id"] for n in ns[1:]}
        self.notes = [n for n in self.notes if n["id"] not in drop]
        self.sort()
        return True

    def copy(self, ids):
        """Clipboard copy of notes: beats relative to the first one.
        Line breaks inside the selection are kept, one before it is not."""
        ns = [n for n in self.notes if n["id"] in ids]
        if not ns:
            return []
        b0 = ns[0]["beat"]
        return [dict(kind=n["kind"], beat=n["beat"] - b0, length=n["length"],
                     pitch=n["pitch"], text=n["text"], singer=n.get("singer", 0),
                     br=None if k == 0 or n["br"] is None else n["br"] - b0)
                for k, n in enumerate(ns)]

    def paste(self, clip, beat, checkpoint=True):
        """Insert copied notes with the first at `beat`. -> new ids in order."""
        if not clip:
            return []
        if checkpoint:
            self.checkpoint()
        beat = max(self.min_beat(), int(beat))
        new = []
        for c in clip:
            n = self._new(c["kind"], beat + c["beat"], c["length"], c["pitch"], c["text"],
                          None if c["br"] is None else beat + c["br"])
            if self.duet:
                n["singer"] = c.get("singer") or 1
            self.notes.append(n)
            new.append(n["id"])
        self.sort()
        self.normalize()
        return new

    def duplicate(self, ids, offset=None, checkpoint=True):
        """Copies of the notes, by default straight after the last one.
        -> new ids, with the same relative timing."""
        clip = self.copy(ids)
        if not clip:
            return []
        ns = [n for n in self.notes if n["id"] in ids]
        if offset is None:
            offset = max(n["beat"] + n["length"] for n in ns) - ns[0]["beat"]
        return self.paste(clip, ns[0]["beat"] + offset, checkpoint)

    def revert_checkpoint(self):
        """Throw away everything since the last checkpoint (and the checkpoint)."""
        if self._undo:
            self.notes, self.header = self._undo.pop()

    def find_text(self, word, ids=None):
        """Notes whose syllable is `word` (any case; spaces, '~' sustain
        marks and trailing punctuation ignored). -> [note, ...]"""
        key = _bare(word)
        if not key:
            return []
        return [n for n in self.notes
                if (ids is None or n["id"] in ids) and _bare(n["text"]) == key]

    def replace_text(self, word, new, ids=None):
        """Replace the syllable `word` with `new` on every matching note (or
        only those in `ids`), keeping each note's leading space, trailing
        punctuation and capital first letter. One undo step. -> count."""
        hits = self.find_text(word, ids)
        new = new.strip()
        if not hits or not new:
            return 0
        self.checkpoint()
        for n in hits:
            t = n["text"]
            lead = t[:len(t) - len(t.lstrip())]
            core = t.strip()
            tail = core[len(core.rstrip(PUNCT)):]
            core = core[:len(core) - len(tail)]
            rep = new[0].upper() + new[1:] if core[:1].isupper() else new
            n["text"] = lead + rep + tail
        return len(hits)

    def set_gap(self, gap_ms):
        gap_ms = round(float(gap_ms), 3)
        if gap_ms == self.gap_ms:
            return False
        self.checkpoint()
        self._write_gap(gap_ms)
        return True

    def line_spans(self):
        """[(text, start_beat, end_beat)] per lyric line (chart.find_chorus)."""
        out = []
        for i, n in enumerate(self.notes):
            if not out or self.break_beat(i) is not None:
                out.append(["", n["beat"], n["beat"] + n["length"]])
            if n["text"].strip() not in ("~", "-"):
                out[-1][0] += n["text"]
            out[-1][2] = max(out[-1][2], n["beat"] + n["length"])
        return [tuple(x) for x in out]

    # ---- writing ------------------------------------------------------
    def lines_out(self):
        # always written as UTF-8 (save), so an #ENCODING tag (CP1252...) would
        # make UltraStar read the accents wrong: dropped, as health.fix("utf8") does
        out = [h for h in self.header if h[1:].partition(":")[0].strip().upper() != "ENCODING"]
        for s in self.singers():
            if self.duet:
                out.append(f"P{s or 1}")
            for i, n in enumerate(self.notes):
                if n.get("singer", 0) != s:
                    continue
                br = self.break_beat(i)
                if br is not None:
                    out.append(f"- {br}")
                out.append(f"{n['kind']} {n['beat']} {n['length']} {n['pitch']} {n['text']}")
        out.append("E")
        return out

    def save(self, path=None):
        """Write the chart. The first save over the original file copies it
        to <file>.bak first (an existing .bak, the real original, is kept).
        -> the backup path, or None if no backup was made."""
        if self.read_only:
            raise ValueError("can't save: " + self.read_only)
        path = path or self.path
        from .backups import make_backup
        from .fileio import keep_original, write_text
        bak = keep_original(path)
        make_backup(path, "before saving in the UltraStar File Editor")   # raises: no save
        write_text(path, "\n".join(self.lines_out()) + "\n")
        self.path = path
        self.saved_state = self._state()
        return bak
