"""Chart Editor: Tk piano roll with pygame playback, reference overlay and
note editing (select, drag, resize, add, delete, attributes, undo, save)."""
import os

from .chart import load_ultrastar
from .chartdoc import KINDS, ChartDoc
from .core import PITCH_BASE
from .pitch import KEY_NAMES


def preview_geometry(song, pps, row_h, pmin, pmax, top=22):
    """Pixel rectangles for every note: [(x0, y0, x1, y1, note)]."""
    rects = []
    for n in song["notes"]:
        y = top + (pmax - n["pitch"]) * row_h
        rects.append((n["start"] * pps, y, max(n["end"] * pps, n["start"] * pps + 2),
                      y + row_h - 1, n))
    return rects


def lyric_items(song, mode="syllables"):
    """Lyric labels for the text lane: [(start_seconds, text)].
    mode 'syllables': one per sung syllable; 'words': syllables joined into
    words (a word starts at a leading space or a new line)."""
    items, cuts, ci = [], song.get("cuts", []), 0
    for n in song["notes"]:
        new_line = False
        while ci < len(cuts) and n["start"] >= cuts[ci]:
            ci, new_line = ci + 1, True
        raw = n["text"]
        txt = raw.strip()
        if not txt or txt in ("~", "-"):
            continue
        if mode == "words" and items and not new_line and not raw.startswith(" "):
            items[-1] = (items[-1][0], items[-1][1] + txt)
        else:
            items.append((n["start"], txt))
    return items


def layout_lyrics(items, pps, width, rows=3, gap=4):
    """Stack labels into `rows` text rows so none overlap.
    -> ([(x, row, text)], number that didn't fit)."""
    ends, placed, dropped = [-1e9] * rows, [], 0
    for t, txt in items:
        x = t * pps
        for r in range(rows):
            if x >= ends[r] + gap:
                placed.append((x, r, txt))
                ends[r] = x + width(txt)
                break
        else:
            dropped += 1
    return placed, dropped


def fit_text(txt, maxw, width):
    """Longest prefix of txt (with an ellipsis if cut) no wider than maxw."""
    if width(txt) <= maxw:
        return txt
    lo, hi = 0, len(txt)
    while lo < hi:                       # binary search on the prefix length
        mid = (lo + hi + 1) // 2
        if width(txt[:mid].rstrip() + "\u2026") <= maxw:
            lo = mid
        else:
            hi = mid - 1
    return txt[:lo].rstrip() + "\u2026" if lo else ""


def layout_lines(lines, pps, width, rows=2, gap=6):
    """Overview mode (very zoomed out): one label per lyric line, alternating
    rows, each shortened with an ellipsis so it ends before the next label in
    its row.  -> [(x, row, text)]"""
    placed = []
    for i, (start, _end, text) in enumerate(lines):
        x = start * pps
        nxt = next((lines[k][0] * pps for k in range(i + rows, len(lines), rows)), None)
        maxw = (nxt - x - gap) if nxt is not None else 10 ** 6
        t = fit_text(text, maxw, width)
        if t:
            placed.append((x, i % rows, t))
    return placed


def find_reference(chart):
    """The '.orig' copy next to a chart, used as the outlined reference:
    'Song.orig.txt', 'Song.txt.orig' or 'Song.orig' (any letter case).
    -> path or None."""
    folder = os.path.dirname(os.path.abspath(chart))
    stem = os.path.splitext(os.path.basename(chart))[0].lower()
    wanted = [stem + ".orig.txt", stem + ".txt.orig", stem + ".orig"]
    try:
        names = {n.lower(): n for n in os.listdir(folder)}
    except OSError:
        return None
    for w in wanted:
        if w in names and os.path.isfile(os.path.join(folder, names[w])):
            return os.path.join(folder, names[w])
    return None


def fmt_time(t):
    return f"{int(t) // 60}:{t % 60:05.2f}"


def note_name(pitch):
    midi = pitch + PITCH_BASE
    return f"{KEY_NAMES[midi % 12]}{midi // 12 - 1}"


def shade(colour, f=0.45):
    """Mix a #rrggbb colour with black (the faint border round each note)."""
    r, g, b = (int(colour[i:i + 2], 16) for i in (1, 3, 5))
    return "#%02x%02x%02x" % tuple(int(c * (1 - f)) for c in (r, g, b))


def matching_edges(mine, others):
    """Smart guides: the beats where an edge being dragged lines up with an
    edge (start or end) of another note.  mine/others: [(beat, note id)].
    -> [(beat, my note id, other note id)]"""
    at = {}
    for b, nid in others:
        at.setdefault(b, []).append(nid)
    return [(b, mid, oid) for b, mid in mine for oid in at.get(b, ())]


def magnet(mine, others, reach):
    """The smallest shift (in beats, at most `reach`) that lines an edge
    being dragged up with another note's edge; 0 when none is that close."""
    best = 0
    for b, _ in mine:
        for o, _ in others:
            dlt = o - b
            if dlt and abs(dlt) <= reach and (not best or abs(dlt) < abs(best)):
                best = dlt
    return best


def tint(colour, f=0.45):
    """Mix a #rrggbb colour with white (selected notes are drawn lighter)."""
    r, g, b = (int(colour[i:i + 2], 16) for i in (1, 3, 5))
    return "#%02x%02x%02x" % tuple(int(c + (255 - c) * f) for c in (r, g, b))


SNAPS = {"1 beat": 1, "2 beats": 2, "4 beats": 4, "8 beats": 8}
KIND_KEYS = {"n": ":", "g": "*", "f": "F", "r": "R"}
HELP = ("Click a note to select (Ctrl/Shift adds). Drag a note to move it; "
        "Ctrl-drag (or press Ctrl while dragging) drags out a copy. "
        "drag its ends to change start/length. Drag on empty space to box-select; "
        "click empty space or the time ruler to seek. Double-click empty space "
        "to add a note, double-click a note to edit its text. Right-click for more.\n\n"
        "Del  delete      Up/Down  pitch (Shift: octave)\n"
        "Left/Right  previous/next lyric line (never moves notes)\n"
        "Ctrl+Left/Right  move the selected notes a beat\n"
        "Shift+Left/Right  length    Esc  select nothing\n"
        "N G F R  normal/golden/freestyle/rap\n"
        "L  line break    S  split    M  merge\n"
        "Tab  next note   P  play from note\n"
        "Ctrl+C / Ctrl+X / Ctrl+V  copy/cut/paste (at play cursor)\n"
        "Ctrl+D  duplicate after selection\n"
        "Ctrl+H  replace a filler word (nah -> ooh) everywhere\n"
        "Ctrl+Z / Ctrl+Y  undo/redo   Ctrl+S  save")


class ChartEditor:
    """Piano-roll Chart Editor: playback, seek and zoom as before, plus
    selecting, dragging, resizing, adding and deleting notes, a note
    attributes panel, undo/redo and save (with a backup of the original)."""
    TOP = 22
    TEXT_ROWS, TEXT_ROW_H, MAX_TEXT_ROWS = 2, 15, 6
    LANE = TEXT_ROWS * TEXT_ROW_H + 6
    clipboard = []               # copied notes, shared by all editor windows
    EDGE = 6                     # px at each end of a note that resize it
    MAGNET_PX = 6                # an edge this close to another note's edge snaps to it
    DRAG_PX = 3                  # movement below this is a click

    def __init__(self, master, path, ref_path=None):
        import tkinter as tk
        from tkinter import ttk
        self.tk, self.ttk = tk, ttk
        self.path, self.ref_path = path, ref_path
        self.doc = ChartDoc(path)
        self.song = self.doc.song()
        self.ref = load_ultrastar(ref_path) if ref_path else None
        allnotes = self.song["notes"] + (self.ref["notes"] if self.ref else [])
        if not allnotes:
            raise ValueError("no notes found in " + path)
        self.pmin = min(n["pitch"] for n in allnotes) - 2
        self.pmax = max(n["pitch"] for n in allnotes) + 2
        self.row_h, self.pps = 12, 80.0
        self.duration = max(n["end"] for n in allnotes) + 2.0
        self.base, self.playing, self.started, self.alive = 0.0, False, False, True
        self.pg, self.audio_msg = None, ""
        self.sel, self._rects, self._drag, self._loading = set(), [], None, False
        self._panel_id = None
        self._init_audio()

        from . import theme
        self.theme = theme
        self.win = tk.Toplevel(master) if master is not None else tk.Tk()
        if master is None:
            theme.apply(self.win)          # standalone (CLI --preview); again once
            self.win.after_idle(lambda: theme.refresh(self.win))  # built
        else:
            theme.dark_title_bar(self.win, theme.mode() == "dark")
        self.set_colours(theme.palette())
        self.win.geometry("1320x620")
        frame = ttk.Frame(self.win, padding=(10, 8, 10, 6))
        frame.pack(fill="both", expand=True)

        bar = ttk.Frame(frame)
        bar.pack(fill="x", pady=(0, 6))
        # takefocus=False: a focused button would also act on Space, so the
        # window's Space binding and the button would toggle twice
        def button(parent, text, cmd, **kw):
            b = ttk.Button(parent, text=text, command=cmd, takefocus=False, **kw)
            b.pack(side="left", padx=(0, 4))
            return b
        self.play_btn = button(bar, "Play  (Space)", self.toggle,
                               style="Accent.TButton", width=13)
        button(bar, "⏮", lambda: self.seek(0), width=3)
        button(bar, "−", lambda: self.zoom(0.7), width=3)
        ttk.Label(bar, text="Zoom", style="Sub.TLabel").pack(side="left", padx=(0, 4))
        button(bar, "+", lambda: self.zoom(1.4), width=3)
        self.show_text = tk.BooleanVar(value=True)
        ttk.Checkbutton(bar, text="Lyrics", variable=self.show_text,
                        command=self.redraw, takefocus=False).pack(side="left", padx=8)
        from .widgets import Tooltip
        self.Tooltip = Tooltip
        self.time_lbl = ttk.Label(bar, text="0:00.0", width=8, font=(theme.FONT, 11, "bold"))
        self.time_lbl.pack(side="left")
        ttk.Separator(bar, orient="vertical").pack(side="left", fill="y", padx=8)
        self.undo_btn = button(bar, "↶ Undo", self.undo)
        self.redo_btn = button(bar, "↷ Redo", self.redo)
        button(bar, "Add note", self.add_at_cursor)
        self.del_btn = button(bar, "Delete", self.delete_selected)
        self.split_btn = button(bar, "Split", self.split_selected)
        self.merge_btn = button(bar, "Merge", self.merge_selected)
        button(bar, "Replace filler...", self.replace_dialog)
        button(bar, "?", self.show_help, width=3)
        snap_lbl = ttk.Label(bar, text="Snap", style="Sub.TLabel")
        snap_lbl.pack(side="left", padx=(6, 4))
        self.snap = tk.StringVar(value="1 beat")
        snap_box = ttk.Combobox(bar, textvariable=self.snap, values=list(SNAPS), width=7,
                                state="readonly", takefocus=False)
        snap_box.pack(side="left")
        for w in (snap_lbl, snap_box):
            Tooltip(w, "Grid for dragging and adding notes: moves and new notes land on "
                    "whole steps of this many beats.\n1 beat is the finest; 4 or 8 keep "
                    "notes on the music's main pulse.")
        self.follow = tk.BooleanVar(value=True)
        fol = ttk.Checkbutton(bar, text="Follow", variable=self.follow, takefocus=False)
        fol.pack(side="left", padx=(8, 0))
        Tooltip(fol, "While playing, select the note being sung so the Note fields "
                "and the lyrics follow along.\nPause to edit that note.")
        self.save_btn = button(bar, "Save  (Ctrl+S)", self.save, style="Accent.TButton")
        self.save_btn.pack_configure(side="right", padx=0)

        self.info_lbl = ttk.Label(frame, style="Sub.TLabel", text=self.audio_msg or (
            self.doc.read_only and "view only: " + self.doc.read_only) or
            "Space plays/pauses; click the ruler to seek; Ctrl+wheel zooms")
        self.info_lbl.pack(fill="x", padx=2)
        self._build_song_row(frame)

        main = ttk.Frame(frame)
        main.pack(fill="both", expand=True)
        self._build_panel(main)
        left = ttk.Frame(main)
        left.pack(side="left", fill="both", expand=True)
        body = tk.Frame(left, background=self.LINE, padx=1, pady=1)   # 1px border
        body.pack(fill="both", expand=True)
        self.axis = tk.Canvas(body, width=46, bg=self.BG, highlightthickness=0)
        self.axis.pack(side="left", fill="y")
        self.cv = tk.Canvas(body, bg=self.BG, highlightthickness=0, takefocus=True)
        self.cv.pack(side="left", fill="both", expand=True)
        hbar = ttk.Scrollbar(left, orient="horizontal", command=self.cv.xview)
        hbar.pack(fill="x", pady=(4, 0))
        self.cv.configure(xscrollcommand=hbar.set)
        self.cursor = None
        self._build_menu()
        self.redraw()
        self.load_panel()
        self.fill_lyrics()
        self.refresh_ui()
        self.maximize()

        w, cv = self.win, self.cv
        w.bind("<space>", self._space)
        for seq, fn in (("<Control-z>", self.undo), ("<Control-Z>", self.redo),
                        ("<Control-y>", self.redo), ("<Control-s>", self.save)):
            w.bind(seq, lambda e, fn=fn: (fn(), "break")[1])
        cv.bind("<ButtonPress-1>", self._press)
        cv.bind("<B1-Motion>", self._motion)
        cv.bind("<ButtonRelease-1>", self._release)
        cv.bind("<Double-Button-1>", self._double)
        cv.bind("<Motion>", self._hover)
        cv.bind("<Button-3>", self._context)
        cv.bind("<MouseWheel>", self._wheel)
        cv.bind("<Configure>", self._resized)
        self._bind_keys()
        self._resize_job = None
        w.bind("<Destroy>", self._destroyed)
        w.protocol("WM_DELETE_WINDOW", self.close)
        cv.focus_set()
        self.tick()

    # ---- song row (above the roll) -----------------------------------
    def _build_song_row(self, parent):
        tk, ttk = self.tk, self.ttk
        Tooltip = self.Tooltip
        r = ttk.Frame(parent)
        r.pack(fill="x", padx=2, pady=(2, 6))
        ttk.Label(r, text="Song", font=(self.theme.FONT, 11, "bold")).pack(side="left")
        gl = ttk.Label(r, text="GAP (ms)")
        gl.pack(side="left", padx=(12, 4))
        self.v_gap = tk.StringVar()
        gap = ttk.Spinbox(r, textvariable=self.v_gap, from_=-99999, to=9999999,
                          increment=10, width=9, command=self.commit_gap)
        gap.pack(side="left")
        gap.bind("<Return>", lambda e: self.commit_gap())
        gap.bind("<FocusOut>", lambda e: self.commit_gap())
        gap_tip = ("GAP: milliseconds from the start of the mp3 to beat 0 of the chart.\n"
                   "Changing it moves EVERY note earlier/later, e.g. when the whole song "
                   "is out of step.\nTo move just one note, drag it: dragging before "
                   "beat 0 lowers GAP on its own.")
        for w in (gl, gap):
            Tooltip(w, gap_tip)
        self.gap_box = gap
        bpm = ttk.Label(r, text=f"BPM {self.doc.tag('BPM')}", style="Sub.TLabel")
        bpm.pack(side="left", padx=(10, 10))
        Tooltip(bpm, "Beats per minute of the chart grid (one beat = 15/BPM seconds). "
                "Fixed here.")
        self.gap_first_btn = ttk.Button(r, text="GAP = first note", takefocus=False,
                                        command=self.gap_to_first_note)
        self.gap_first_btn.pack(side="left")
        Tooltip(self.gap_first_btn,
                "Tidy-up: makes the first note beat 0 by moving GAP to it. Nothing "
                "moves in time;\nonly the beat numbers change. It does nothing when the "
                "first note already is beat 0\n(charts made by the Generator always "
                "start that way).")

    # ---- side panel ---------------------------------------------------
    def _build_panel(self, parent):
        tk, ttk = self.tk, self.ttk
        Tooltip = self.Tooltip
        pan = ttk.Frame(parent, width=330, padding=(10, 0, 0, 0))
        pan.pack(side="right", fill="y")
        pan.grid_propagate(False)
        ttk.Label(pan, text="Note", font=(self.theme.FONT, 11, "bold")).grid(
            row=0, column=0, columnspan=3, sticky="w")
        self.sel_lbl = ttk.Label(pan, text="", style="Sub.TLabel")
        self.sel_lbl.grid(row=1, column=0, columnspan=3, sticky="w", pady=(0, 6))
        self.v = {k: tk.StringVar() for k in ("kind", "beat", "length", "pitch", "text")}
        self.v_word, self.v_line = tk.BooleanVar(), tk.BooleanVar()
        self.fields = {}
        tips = {
            "kind": "Normal notes score by pitch; Golden ones score extra; Freestyle "
                    "is sung but not scored;\nRap scores the timing only (no pitch). "
                    "Keys: N G F R.",
            "beat": "Where the note starts, in beats from GAP. Ctrl+Left/Right nudge "
                    "it; dragging works too.",
            "length": "How long the note is held, in beats (seconds shown beside). "
                      "Shift+Left/Right changes it.",
            "pitch": "Semitones; 0 is C3. Up/Down arrows change it (Shift: an octave).",
            "text": "The syllable sung on this note. ~ continues the previous syllable "
                    "on a new pitch.",
            "word": "Ticked: this syllable starts a new word (a space before it in the "
                    "lyrics).\nUnticked: it joins on to the syllable before it.",
            "line": "Ticked: the lyric line breaks here, so this note starts the next "
                    "line on screen.",
        }

        def row(r, label, widget, extra=None, key=None):
            lbl = ttk.Label(pan, text=label)
            lbl.grid(row=r, column=0, sticky="w", pady=2)
            widget.grid(row=r, column=1, sticky="we", pady=2)
            if extra is not None:
                extra.grid(row=r, column=2, sticky="w", padx=(6, 0))
            if key:
                for w in (lbl, widget):
                    Tooltip(w, tips[key])
        kinds = [f"{name} ({k})" for k, name in KINDS.items()]
        cb = ttk.Combobox(pan, textvariable=self.v["kind"], values=kinds, width=14,
                          state="readonly")
        cb.bind("<<ComboboxSelected>>", lambda e: self.commit_panel())
        row(2, "Type", cb, key="kind")
        self.fields["kind"] = cb
        for r, (k, label, lo) in enumerate((("beat", "Start beat", -99999), ("length", "Length", 1),
                                            ("pitch", "Pitch", -60)), start=3):
            sb = ttk.Spinbox(pan, textvariable=self.v[k], from_=lo, to=99999, increment=1,
                             width=8, command=self.commit_panel)
            sb.bind("<Return>", lambda e: self.commit_panel())
            sb.bind("<FocusOut>", lambda e: self.commit_panel())
            self.fields[k] = sb
            extra = None
            if k == "pitch":
                self.pitch_lbl = extra = ttk.Label(pan, text="", width=5, style="Sub.TLabel")
            elif k == "length":
                self.len_lbl = extra = ttk.Label(pan, text="", width=7, style="Sub.TLabel")
            row(r, label, sb, extra, key=k)
        en = ttk.Entry(pan, textvariable=self.v["text"], width=16)
        en.bind("<Return>", lambda e: (self.commit_panel(), self.cv.focus_set()))
        en.bind("<FocusOut>", lambda e: self.commit_panel())
        en.bind("<Escape>", lambda e: (self.load_panel(), self.cv.focus_set()))
        row(6, "Syllable", en, key="text")
        self.fields["text"] = en
        for r, (var, text, key) in enumerate(((self.v_word, "Starts a new word", "word"),
                                              (self.v_line, "Starts a new line", "line")),
                                             start=7):
            c = ttk.Checkbutton(pan, text=text, variable=var, command=self.commit_panel)
            c.grid(row=r, column=0, columnspan=3, sticky="w", pady=1)
            Tooltip(c, tips[key])
            self.fields[key] = c
        self.time_info = ttk.Label(pan, text="", style="Sub.TLabel")
        self.time_info.grid(row=9, column=0, columnspan=3, sticky="w", pady=(4, 0))

        ttk.Separator(pan).grid(row=10, column=0, columnspan=3, sticky="we", pady=10)
        lyr = ttk.Label(pan, text="Lyrics", font=(self.theme.FONT, 11, "bold"))
        lyr.grid(row=11, column=0, columnspan=3, sticky="w")
        Tooltip(lyr, "The lyrics as Preview Song shows them, line by line. The sung "
                "part lights up while playing;\nthe selected note is underlined. "
                "Click a syllable to select its note.")
        box = ttk.Frame(pan)
        box.grid(row=12, column=0, columnspan=3, sticky="nsew", pady=(4, 0))
        pan.rowconfigure(12, weight=1)
        pan.columnconfigure(1, weight=1)
        self.lyr = tk.Text(box, wrap="word", width=30, height=10, cursor="arrow",
                           font=(self.theme.FONT, 11), borderwidth=0, padx=8, pady=6,
                           spacing1=2, spacing3=6)
        lsb = ttk.Scrollbar(box, orient="vertical", command=self.lyr.yview)
        self.lyr.configure(yscrollcommand=lsb.set)
        lsb.pack(side="right", fill="y")
        self.lyr.pack(side="left", fill="both", expand=True)
        self.theme.style_text(self.lyr)
        self.lyr.configure(font=(self.theme.FONT, 11))    # like Preview Song, not monospace
        self.lyr.tag_configure("center", justify="center")
        self.lyr.bind("<Button-1>", self._lyric_click)
        self.lyr.config(state="disabled")
        self._lyr_now = None

    # ---- lyrics panel ---------------------------------------------------
    def lyric_lines(self):
        """The chart's lyrics as Preview Song lays them out: one list per line
        (a line starts at each line break), of (note id, text shown)."""
        lines = []
        for i, n in enumerate(self.doc.notes):
            if not lines or self.doc.break_beat(i) is not None:
                lines.append([])
            txt = n["text"]
            if txt.strip() in ("~", "-"):
                txt = ""                      # a held note adds no text
            if not lines[-1] or not any(t for _i, t in lines[-1]):
                txt = txt.lstrip()            # no space at the start of a line
            lines[-1].append((n["id"], txt))
        return lines

    def fill_lyrics(self):
        """(Re)write the lyrics panel; called after every edit."""
        t = self.lyr
        p = self.theme.palette()
        anchor, top = self._lyric_top()
        t.config(state="normal")
        t.delete("1.0", "end")
        self._lyr_line_of = {}
        free_ids = {n["id"] for n in self.doc.notes if n["kind"] == "F"}   # freestyle
        for k, line in enumerate(self.lyric_lines()):
            for nid, txt in line:
                free = ("free",) if nid in free_ids else ()
                t.insert("end", txt, ("center", f"n{nid}") + free)
                self._lyr_line_of[nid] = k
            t.insert("end", "\n", ("center",))
        t.tag_configure("sung", foreground=p.get("accent", "#5ad1ff"))
        t.tag_configure("now", foreground=p.get("gold", "#ffd54a"))
        t.tag_configure("cur", background=p.get("line", "#333333"))
        t.tag_configure("sel", underline=True)
        t.tag_configure("free", font=(self.theme.FONT, 11, "italic"))   # freestyle
        t.tag_raise("sel")
        t.config(state="disabled")
        self._restore_lyric_top(anchor, top)
        self._lyr_now = None
        self.paint_lyrics(self.position(), force=True)

    def _lyric_top(self):
        """Where the lyrics panel is scrolled to: the note shown at its top
        left (or None) and the scroll fraction, so a re-fill can keep it."""
        t = self.lyr
        frac = t.yview()[0]
        try:
            idx = t.index("@0,0")
        except self.tk.TclError:
            return None, frac
        for tag in t.tag_names(idx):
            if tag.startswith("n") and tag[1:].isdigit():
                return int(tag[1:]), frac
        return None, frac

    def _restore_lyric_top(self, anchor, frac):
        """Scroll the re-filled panel back to where it was, so an edit made
        after clicking a lyric doesn't jump the panel back to the top."""
        t = self.lyr
        rng = t.tag_ranges(f"n{anchor}") if anchor is not None else ()
        if rng:
            t.yview(rng[0])
        else:
            t.yview_moveto(frac)

    def note_at(self, t):
        """The note being sung at t seconds (else the last one started), or None."""
        cur = None
        for n in self.doc.notes:
            if self.doc.to_sec(n["beat"]) <= t:
                cur = n
            else:
                break
        return cur

    def paint_lyrics(self, t, force=False):
        """Light up what has been sung (like Preview Song) and the line being
        sung; underline the selected notes."""
        txt = self.lyr
        n = self.note_at(t)
        key = (n["id"] if n else None, frozenset(self.sel))
        if key == self._lyr_now and not force:
            return
        self._lyr_now = key
        for tag in ("sung", "now", "cur", "sel"):
            txt.tag_remove(tag, "1.0", "end")
        if n is not None:
            rng = txt.tag_ranges(f"n{n['id']}")
            if rng:
                txt.tag_add("sung", "1.0", rng[0])
                txt.tag_add("now", rng[0], rng[1])
                line = rng[0].string.split(".")[0]
                txt.tag_add("cur", f"{line}.0", f"{line}.end+1c")
                if self.playing:
                    txt.see(rng[0])
            else:                                 # a held note: everything before it
                i = self.doc.index(n["id"])
                prev = next((m for m in reversed(self.doc.notes[:i + 1])
                             if txt.tag_ranges(f"n{m['id']}")), None)
                if prev is not None:
                    r = txt.tag_ranges(f"n{prev['id']}")
                    txt.tag_add("sung", "1.0", r[1])
        for nid in self.sel:
            rng = txt.tag_ranges(f"n{nid}")
            if rng:
                txt.tag_add("sel", rng[0], rng[1])

    def _lyric_click(self, e):
        idx = self.lyr.index(f"@{e.x},{e.y}")
        for tag in self.lyr.tag_names(idx):
            if tag.startswith("n") and tag[1:].isdigit():
                nid = int(tag[1:])
                self.commit_panel()
                self.select([nid])
                n = self.doc.by_id(nid)
                self.scroll_to(self.doc.to_sec(n["beat"]))
                if not self.playing:
                    self.seek(self.doc.to_sec(n["beat"]))
                break
        return "break"

    def maximize(self):
        """Open using the whole screen: editing wants the room."""
        try:
            self.win.state("zoomed")                    # Windows, macOS
        except self.tk.TclError:
            try:
                self.win.attributes("-zoomed", True)    # X11
            except self.tk.TclError:
                pass

    def show_help(self):
        from tkinter import messagebox
        messagebox.showinfo("UltraStar File Editor help", HELP, parent=self.win)

    def load_panel(self):
        """Show the selected note's attributes (or the multi-select summary)."""
        self._loading = True
        try:
            ids = self.sel_list()
            one = self.doc.by_id(ids[0]) if len(ids) == 1 else None
            self._panel_id = one["id"] if one else None
            self.v_gap.set(f"{self.doc.gap_ms:g}")
            if one:
                i = self.doc.index(one["id"])
                self.sel_lbl.config(text=f"note {i + 1} of {len(self.doc.notes)}")
                self.v["kind"].set(f"{KINDS[one['kind']]} ({one['kind']})")
                for k in ("beat", "length", "pitch"):
                    self.v[k].set(str(one[k]))
                self.v["text"].set(one["text"].lstrip(" "))
                self.v_word.set(one["text"].startswith(" "))
                self.v_line.set(one["br"] is not None)
                self.pitch_lbl.config(text=note_name(one["pitch"]))
                s0 = self.doc.to_sec(one["beat"])
                s1 = self.doc.to_sec(one["beat"] + one["length"])
                self.len_lbl.config(text=f"{s1 - s0:.2f} s")
                self.time_info.config(text=f"{fmt_time(s0)} – {fmt_time(s1)}")
            else:
                self.sel_lbl.config(text=f"{len(ids)} notes selected" if ids else
                                    "nothing selected")
                kinds = {self.doc.by_id(i)["kind"] for i in ids}
                k = kinds.pop() if len(kinds) == 1 else None
                self.v["kind"].set(f"{KINDS[k]} ({k})" if k else "")
                for k in ("beat", "length", "pitch", "text"):
                    self.v[k].set("")
                self.v_word.set(False)
                self.v_line.set(False)
                self.pitch_lbl.config(text="")
                self.len_lbl.config(text="")
                self.time_info.config(text="")
            editable = not self.doc.read_only
            for k, w in self.fields.items():
                on = editable and (one is not None or (k == "kind" and ids))
                if k == "kind":
                    w.state(["!disabled", "readonly"] if on else ["disabled"])
                else:
                    w.state(["!disabled"] if on else ["disabled"])
            if one is not None and self.doc.index(one["id"]) == 0:
                self.fields["line"].state(["disabled"])
            self.gap_box.state(["!disabled"] if editable else ["disabled"])
            self.gap_first_btn.state(["!disabled"] if editable else ["disabled"])
        finally:
            self._loading = False

    def commit_panel(self):
        """Apply what's typed in the panel (one undo step)."""
        if self._loading or self.doc.read_only:
            return
        kind = self.v["kind"].get()
        kind = kind[kind.rfind("(") + 1:-1] if kind.endswith(")") else None
        if self._panel_id is None:
            ids = self.sel_list()
            if kind and ids and self.doc.set_kind(set(ids), kind):
                self.after_edit()
            return
        n = self.doc.by_id(self._panel_id)
        if n is None:
            return

        def num(k):
            try:
                return int(round(float(self.v[k].get().replace(",", "."))))
            except ValueError:
                return None
        text = self.v["text"].get()
        text = (" " if self.v_word.get() else "") + text.lstrip(" ") if text.strip() else n["text"]
        changed = self.doc.update(self._panel_id, kind=kind, beat=num("beat"),
                                  length=num("length"), pitch=num("pitch"), text=text,
                                  line_break=self.v_line.get())
        if changed:
            self.after_edit()
        else:
            self.load_panel()

    def gap_to_first_note(self):
        """GAP = the first note's time; no note moves."""
        self.commit_panel()
        if not self.editable():
            return
        if self.doc.gap_to_first_note():
            self.after_edit()
            self.info_lbl.config(text=f"GAP is now {self.doc.gap_ms:g} ms: the first note "
                                      "is beat 0. No note moved in time.")
        else:
            self.info_lbl.config(text="Nothing to do: the first note already starts at "
                                      "beat 0 (GAP is already at the first note).")

    def commit_gap(self):
        if self._loading or self.doc.read_only:
            return
        try:
            g = float(self.v_gap.get().replace(",", "."))
        except ValueError:
            return self.load_panel()
        if self.doc.set_gap(g):
            self.after_edit()

    # ---- context menu and keys ----------------------------------------
    def _build_menu(self):
        tk = self.tk
        m = self.menu = tk.Menu(self.win, tearoff=0)
        m.add_command(label="Edit syllable    Enter", command=self.focus_text)
        types = tk.Menu(m, tearoff=0)
        for k, name in KINDS.items():
            types.add_command(label=name, command=lambda k=k: self.set_kind(k))
        m.add_cascade(label="Type", menu=types)
        singers = tk.Menu(m, tearoff=0)            # duets: who sings the selected notes
        for s in (1, 2):
            singers.add_command(label=f"Singer {s}" + ("  (teal)" if s == 2 else ""),
                                command=lambda s=s: self.set_singer(s))
        m.add_cascade(label="Singer (duet)", menu=singers)
        m.add_command(label="Toggle line break    L", command=self.toggle_break)
        m.add_command(label="Split    S", command=self.split_selected)
        m.add_command(label="Merge    M", command=self.merge_selected)
        m.add_command(label="Play from here    P", command=self.play_selected)
        m.add_separator()
        m.add_command(label="Copy    Ctrl+C", command=self.copy_selected)
        m.add_command(label="Cut    Ctrl+X", command=self.cut_selected)
        m.add_command(label="Paste at play cursor    Ctrl+V", command=self.paste_at_cursor)
        m.add_command(label="Duplicate    Ctrl+D", command=self.duplicate_selected)
        m.add_command(label="Replace filler...    Ctrl+H", command=self.replace_dialog)
        m.add_separator()
        m.add_command(label="Add note here", command=lambda: self.add_at(*self._menu_xy))
        m.add_command(label="Delete    Del", command=self.delete_selected)
        self._menu_xy = (0, 0)

    def _bind_keys(self):
        cv = self.cv

        def b(seq, fn):
            cv.bind(seq, lambda e: (fn(), "break")[1])
        b("<Delete>", self.delete_selected)
        b("<BackSpace>", self.delete_selected)
        b("<Up>", lambda: self.nudge(dpitch=1))
        b("<Down>", lambda: self.nudge(dpitch=-1))
        b("<Shift-Up>", lambda: self.nudge(dpitch=12))
        b("<Shift-Down>", lambda: self.nudge(dpitch=-12))
        # plain arrows move through the song, never a note left selected by
        # mistake (or by Follow); Ctrl+arrows move the selected notes
        b("<Left>", lambda: self.step_line(-1))
        b("<Right>", lambda: self.step_line(1))
        b("<Control-Left>", lambda: self.nudge(dbeat=-1))
        b("<Control-Right>", lambda: self.nudge(dbeat=1))
        b("<Shift-Left>", lambda: self.stretch(-1))
        b("<Shift-Right>", lambda: self.stretch(1))
        b("<Home>", lambda: self.seek(0))
        b("<Escape>", lambda: self.select([]))
        # Esc anywhere in the window (not only on the roll) selects nothing
        self.win.bind("<Escape>", lambda e: self.escape(e))
        b("<Control-a>", lambda: self.select(n["id"] for n in self.doc.notes))
        b("<Tab>", lambda: self.step_selection(1))
        b("<Shift-Tab>", lambda: self.step_selection(-1))
        try:
            b("<ISO_Left_Tab>", lambda: self.step_selection(-1))     # X11 Shift+Tab
        except self.tk.TclError:
            pass
        b("<Return>", self.focus_text)
        b("<Control-c>", self.copy_selected)
        b("<Control-x>", self.cut_selected)
        b("<Control-v>", self.paste_at_cursor)
        b("<Control-d>", self.duplicate_selected)
        self.win.bind("<Control-h>", lambda e: (self.replace_dialog(), "break")[1])
        for key, kind in KIND_KEYS.items():
            b(key, lambda kind=kind: self.set_kind(kind))
            b(key.upper(), lambda kind=kind: self.set_kind(kind))
        for key, fn in (("l", self.toggle_break), ("s", self.split_selected),
                        ("m", self.merge_selected), ("p", self.play_selected)):
            b(key, fn)
            b(key.upper(), fn)

    def escape(self, e):
        if isinstance(e.widget, (self.ttk.Entry, self.tk.Entry, self.ttk.Spinbox)):
            return None                       # the field's own Esc (undo typing) runs
        self.select([])
        self.cv.focus_set()
        return "break"

    def step_line(self, d):
        """Left/Right: to the start of the previous/next lyric line (half a
        second before it, so its first note is heard)."""
        t = self.position()
        starts = sorted(s for s, _e, _txt in self.song["lines"])
        if d > 0:
            nxt = [s for s in starts if s - 0.5 > t + 0.05]
            target = nxt[0] - 0.5 if nxt else self.duration
        else:
            prev = [s for s in starts if s - 0.5 < t - 0.6]
            target = prev[-1] - 0.5 if prev else 0.0
        target = max(0.0, target)
        self.seek(target)
        self.scroll_to(target)

    def _space(self, e):
        if isinstance(e.widget, (self.ttk.Entry, self.tk.Entry)):
            return None                       # typing a space in a text field
        self.toggle()
        return "break"

    # ---- selection ----------------------------------------------------
    def sel_list(self):
        return [n["id"] for n in self.doc.notes if n["id"] in self.sel]

    def select(self, ids, add=False):
        ids = set(ids)
        self.sel = (self.sel | ids) if add else ids
        self.paint_selection()
        self.load_panel()
        self.refresh_ui()
        self.paint_lyrics(self.position())

    def step_selection(self, d):
        notes = self.doc.notes
        if not notes:
            return
        ids = self.sel_list()
        if ids:
            i = self.doc.index(ids[-1] if d > 0 else ids[0]) + d
        else:
            t = self.doc.to_beat(self.position())
            i = next((k for k, n in enumerate(notes) if n["beat"] >= t), len(notes) - 1)
        i = max(0, min(len(notes) - 1, i))
        self.commit_panel()
        self.select([notes[i]["id"]])
        self.scroll_to(self.doc.to_sec(notes[i]["beat"]))
        if not self.playing:
            self.seek(self.doc.to_sec(notes[i]["beat"]))

    def scroll_to(self, t):
        total = self.duration * self.pps
        left, right = (v * total for v in self.cv.xview())
        x = t * self.pps
        if x < left + 40 or x > right - 80:
            self.cv.xview_moveto(max(0.0, (x - 200) / total))

    SINGER2 = "#2fb39a"            # duets: singer 2's normal notes (teal)

    def fill(self, kind, selected=False, singer=0):
        c = self.GOLD if kind in "*G" else self.FREE if kind in "FR" else \
            self.SINGER2 if singer == 2 else self.NOTE
        return tint(c) if selected else c

    def border(self, kind, singer=0):
        """Faint outline so notes that touch still read as separate notes."""
        return shade(self.fill(kind, singer=singer), 0.45)

    def outline(self, n, on):
        """(colour, width) of a note's border: the selection, else a warning
        border for notes that overlap the next one or have no length (the
        Health Check's rule, health.note_flags), else the faint one."""
        if on:
            return self.SEL, 2
        if n["id"] in self.flagged:
            return self.WARN, 2
        return self.border(n["kind"], n.get("singer", 0)), 1

    def paint_selection(self):
        for x0, y0, x1, y1, nid in self._rects:
            on, n = nid in self.sel, self.doc.by_id(nid)
            s = n.get("singer", 0)
            colour, width = self.outline(n, on)
            self.cv.itemconfigure(f"n{nid}", outline=colour, width=width,
                                  fill=self.fill(n["kind"], on, s))

    # ---- mouse --------------------------------------------------------
    def roll_bottom(self):
        return self.TOP + (self.pmax - self.pmin + 1) * self.row_h

    def hit(self, cx, cy):
        """-> (note id, 'move' | 'left' | 'right') under canvas point, or None."""
        rows = [r for r in reversed(self._rects) if r[1] <= cy <= r[3]]
        inside = [r for r in rows if r[0] <= cx < r[2]]   # touching notes: the one
        near = [r for r in rows if r[0] - 1 <= cx <= r[2] + 1]   # really under it
        for x0, y0, x1, y1, nid in inside or near:
            edge = min(self.EDGE, (x1 - x0) / 3)
            if cx >= x1 - edge:
                return nid, "right"
            if cx <= x0 + edge:
                return nid, "left"
            return nid, "move"
        return None

    def beat_at(self, cx, snap=None):
        b = self.doc.to_beat(cx / self.pps)
        s = snap or SNAPS.get(self.snap.get(), 1)
        return int(round(b / s) * s) if s > 1 else int(round(b))

    def pitch_at(self, cy):
        return self.pmax - int((cy - self.TOP) // self.row_h)

    def _xy(self, e):
        return self.cv.canvasx(e.x), self.cv.canvasy(e.y)

    def _press(self, e):
        self.cv.focus_set()
        self.press(*self._xy(e), ctrl=bool(e.state & 0x4), shift=bool(e.state & 0x1))

    def _motion(self, e):
        self.drag(*self._xy(e), ctrl=bool(e.state & 0x4))

    def _release(self, e):
        self.release(*self._xy(e))

    def _double(self, e):
        self.double(*self._xy(e))

    def press(self, cx, cy, ctrl=False, shift=False):
        self.commit_panel()
        self._drag = None
        if cy < self.TOP or cy > self.roll_bottom():           # ruler / lyric lane
            self.seek(cx / self.pps)
            return
        h = self.hit(cx, cy)
        if h is None or self.doc.read_only:
            self._drag = dict(mode="box", x0=cx, y0=cy, add=ctrl or shift, item=None,
                              moved=False)
            return
        nid, zone = h
        if ctrl:                       # click: toggle selection; drag: drag out a copy
            self._drag = dict(mode="copy", x0=cx, y0=cy, nid=nid, moved=False)
            return
        collapse = nid in self.sel and len(self.sel) > 1 and not shift
        if nid not in self.sel:
            self.select([nid], add=shift)
        orig = {i: dict(self.doc.by_id(i)) for i in self.sel}
        self._drag = dict(mode=zone, x0=cx, y0=cy, nid=nid, orig=orig, moved=False,
                          collapse=collapse)

    def drag(self, cx, cy, ctrl=False):
        d = self._drag
        if not d:
            return
        if ctrl and d["moved"] and d["mode"] == "move" and not d.get("copied"):
            self.copy_mid_drag(d)              # Ctrl pressed while moving: duplicate
        if not d["moved"]:
            if abs(cx - d["x0"]) < self.DRAG_PX and abs(cy - d["y0"]) < self.DRAG_PX:
                return
            d["moved"] = True
            if d["mode"] == "copy":
                self.start_copy_drag(d)
            elif d["mode"] != "box":
                self.doc.checkpoint()
        if d["mode"] == "box":
            if d["item"] is None:
                d["item"] = self.cv.create_rectangle(d["x0"], d["y0"], cx, cy,
                                                     outline=self.SEL, dash=(3, 2))
            self.cv.coords(d["item"], d["x0"], d["y0"], cx, cy)
            return
        ppb = self.pps * self.doc.beat_len()
        snap = SNAPS.get(self.snap.get(), 1)
        db = int(round((cx - d["x0"]) / ppb / snap) * snap)
        for i, o in d["orig"].items():                 # back to where the drag began
            n = self.doc.by_id(i)
            n.update(beat=o["beat"], length=o["length"], pitch=o["pitch"], br=o["br"])
        if d["mode"] == "move":
            dp = -int(round((cy - d["y0"]) / self.row_h))
            lo = self.doc.min_beat() - min(o["beat"] for o in d["orig"].values())
            for i, o in d["orig"].items():
                n = self.doc.by_id(i)
                n["beat"] = o["beat"] + max(db, lo)
                n["pitch"] = o["pitch"] + dp
                if o["br"] is not None:
                    n["br"] = o["br"] + max(db, lo)
        else:
            o, n = d["orig"][d["nid"]], self.doc.by_id(d["nid"])
            if d["mode"] == "right":
                end = self.beat_at(cx) if snap > 1 else o["beat"] + o["length"] + db
                n["length"] = max(1, end - o["beat"])
            else:
                end = o["beat"] + o["length"]
                start = self.beat_at(cx) if snap > 1 else o["beat"] + db
                start = max(self.doc.min_beat(), min(start, end - 1))
                n["beat"], n["length"] = start, end - start
        self.smart_guides(d, ppb, snap)
        for i in d["orig"]:
            self._place(self.doc.by_id(i))
        self.show_drag_info(self.doc.by_id(d["nid"]))

    def _edges(self, d):
        """(the dragged edges, every other note's edges) as [(beat, note id)]."""
        moving = [self.doc.by_id(i) for i in d["orig"]]
        if d["mode"] == "move":
            mine = [(n["beat"], n["id"]) for n in moving] +                 [(n["beat"] + n["length"], n["id"]) for n in moving]
        else:
            n = self.doc.by_id(d["nid"])
            mine = [((n["beat"] + n["length"]) if d["mode"] == "right" else n["beat"],
                     n["id"])]
        others = [(n["beat"], n["id"]) for n in self.doc.notes if n["id"] not in d["orig"]]
        others += [(n["beat"] + n["length"], n["id"]) for n in self.doc.notes
                   if n["id"] not in d["orig"]]
        return mine, others

    def smart_guides(self, d, ppb, snap):
        """Like PowerPoint's guides: an edge dragged near another note's start
        or end snaps to it (1-beat snap only), and a line joins edges that
        line up, across pitches."""
        self.cv.delete("guide")
        mine, others = self._edges(d)
        if snap == 1:
            shift = magnet(mine, others, max(1, int(self.MAGNET_PX / max(ppb, 1e-6))))
            if shift and self.MAGNET_PX >= abs(shift) * ppb:
                if d["mode"] == "move":
                    lo = self.doc.min_beat() - min(self.doc.by_id(i)["beat"] for i in d["orig"])
                    shift = max(shift, lo)
                    for i in d["orig"]:
                        n = self.doc.by_id(i)
                        n["beat"] += shift
                        if n["br"] is not None:
                            n["br"] += shift
                else:
                    n = self.doc.by_id(d["nid"])
                    if d["mode"] == "right":
                        n["length"] = max(1, n["length"] + shift)
                    else:
                        end = n["beat"] + n["length"]
                        start = max(self.doc.min_beat(), min(n["beat"] + shift, end - 1))
                        n["beat"], n["length"] = start, end - start
                mine, others = self._edges(d)
        d["guides"] = matching_edges(mine, others)
        for beat, mid, oid in d["guides"]:
            a, b = self.doc.by_id(mid), self.doc.by_id(oid)
            x = self.doc.to_sec(beat) * self.pps
            ys = [self.TOP + (self.pmax - n["pitch"]) * self.row_h for n in (a, b)]
            y0, y1 = min(ys) - 4, max(ys) + self.row_h + 4
            self.cv.create_line(x, y0, x, y1, fill=self.GUIDE, width=2, dash=(4, 2),
                                tags="guide")
            for y in ys:
                self.cv.create_oval(x - 3, y + self.row_h / 2 - 3, x + 3,
                                    y + self.row_h / 2 + 3, fill=self.GUIDE, outline="",
                                    tags="guide")

    def start_copy_drag(self, d):
        """Ctrl-drag: copies of the selection (plus the grabbed note) are made
        in place and dragged; the originals stay where they are."""
        ids = self.sel | {d["nid"]}
        order = [n["id"] for n in self.doc.notes if n["id"] in ids]
        self.doc.checkpoint()
        new = self.doc.paste(self.doc.copy(ids), self.doc.by_id(order[0])["beat"],
                             checkpoint=False)
        mapping = dict(zip(order, new))
        self.sel = set(new)
        self.song = self.doc.song()
        self.redraw()
        self.load_panel()
        d.update(mode="move", nid=mapping[d["nid"]], copied=True,
                 orig={i: dict(self.doc.by_id(i)) for i in new})

    def copy_mid_drag(self, d):
        """Ctrl pressed during a move: the moved notes go back where they were
        and copies of them carry on with the drag (one undo step, as before)."""
        for i, o in d["orig"].items():
            self.doc.by_id(i).update(beat=o["beat"], length=o["length"], pitch=o["pitch"],
                                     br=o["br"])
        order = [n["id"] for n in self.doc.notes if n["id"] in d["orig"]]
        first = min(o["beat"] for o in d["orig"].values())
        new = self.doc.paste(self.doc.copy(set(order)), first, checkpoint=False)
        mapping = dict(zip(order, new))
        self.sel = set(new)
        self.song = self.doc.song()
        self.redraw()
        d.update(nid=mapping[d["nid"]], copied=True,
                 orig={i: dict(self.doc.by_id(i)) for i in new})
        self.info_lbl.config(text="Ctrl: dragging a copy; the originals stay put")

    def _place(self, n):
        """Move one note's rectangle (fast path while dragging)."""
        y = self.TOP + (self.pmax - n["pitch"]) * self.row_h
        x0 = self.doc.to_sec(n["beat"]) * self.pps
        x1 = max(self.doc.to_sec(n["beat"] + n["length"]) * self.pps, x0 + 2)
        self.cv.coords(f"n{n['id']}", x0, y, x1, y + self.row_h - 1)

    def show_drag_info(self, n):
        self.info_lbl.config(text=f"beat {n['beat']}   length {n['length']}   "
                                  f"pitch {n['pitch']} ({note_name(n['pitch'])})   "
                                  f"{fmt_time(self.doc.to_sec(n['beat']))}")

    def release(self, cx, cy):
        d, self._drag = self._drag, None
        self.cv.delete("guide")
        if not d:
            return
        if d["mode"] == "box":
            if d["item"] is not None:
                self.cv.delete(d["item"])
            if not d["moved"]:                         # plain click on empty roll
                if not d["add"]:
                    self.select([])
                self.seek(cx / self.pps)
                return
            xa, xb = sorted((d["x0"], cx))
            ya, yb = sorted((d["y0"], cy))
            self.select([nid for x0, y0, x1, y1, nid in self._rects
                         if x1 >= xa and x0 <= xb and y1 >= ya and y0 <= yb], add=d["add"])
            return
        if not d["moved"]:
            if d["mode"] == "copy":                    # Ctrl-click: toggle selection
                self.select(self.sel ^ {d["nid"]})
                return
            if d.get("collapse"):                      # click in a group: just this one
                self.select([d["nid"]])
            return
        now = {i: dict(self.doc.by_id(i)) for i in d["orig"]}
        self.doc.normalize()                           # dragged before beat 0: GAP follows
        if now == d["orig"]:
            if d.get("copied"):                        # copy dropped on itself: undo it
                self.doc.revert_checkpoint()
                self.sel = {i for i in self.sel if self.doc.by_id(i)}
                self.after_edit()
                return
            self.doc.drop_checkpoint()
            self.redraw()
            return
        self.doc.sort()
        self.after_edit()

    def double(self, cx, cy):
        if self.doc.read_only or not (self.TOP <= cy <= self.roll_bottom()):
            return
        self._drag = None
        h = self.hit(cx, cy)
        if h:
            self.select([h[0]])
            self.focus_text()
        else:
            self.add_at(cx, cy)

    def _hover(self, e):
        if self._drag:
            return
        cx, cy = self._xy(e)
        h = self.hit(cx, cy) if not self.doc.read_only else None
        cur = ("" if not h else "fleur" if h[1] == "move" else "sb_h_double_arrow")
        if str(self.cv.cget("cursor")) != cur:
            self.cv.configure(cursor=cur)

    def _context(self, e):
        cx, cy = self._xy(e)
        self.commit_panel()
        h = self.hit(cx, cy)
        if h and h[0] not in self.sel:
            self.select([h[0]])
        self._menu_xy = (cx, cy)
        try:
            self.menu.tk_popup(e.x_root, e.y_root)
        finally:
            self.menu.grab_release()

    # ---- edit commands ------------------------------------------------
    def editable(self):
        if self.doc.read_only:
            self.info_lbl.config(text="view only: " + self.doc.read_only)
            return False
        return True

    def add_at(self, cx, cy):
        if not self.editable():
            return
        beat = self.beat_at(cx)
        nxt = [n["beat"] for n in self.doc.notes if n["beat"] > beat]
        length = max(1, min(4, (nxt[0] - beat) if nxt else 4))
        pitch = max(self.pmin, min(self.pmax, self.pitch_at(cy)))
        nid = self.doc.add(beat, length, pitch)
        self.sel = {nid}
        self.after_edit()
        self.focus_text()
        return nid

    def add_at_cursor(self):
        """Toolbar 'Add note': at the play cursor, on the selected note's pitch
        (or the middle of the roll)."""
        ids = self.sel_list()
        pitch = self.doc.by_id(ids[-1])["pitch"] if ids else (self.pmin + self.pmax) // 2
        y = self.TOP + (self.pmax - pitch) * self.row_h + 1
        return self.add_at(self.position() * self.pps, y)

    def copy_selected(self):
        if self.sel:
            ChartEditor.clipboard = self.doc.copy(self.sel)
            self.info_lbl.config(text=f"copied {len(ChartEditor.clipboard)} note(s) - "
                                      "Ctrl+V pastes at the play cursor")

    def cut_selected(self):
        if self.sel and self.editable():
            self.copy_selected()
            self.delete_selected()

    def paste_at_cursor(self):
        """Paste the copied notes with the first one at the play cursor."""
        if not ChartEditor.clipboard or not self.editable():
            return
        beat = self.beat_at(self.position() * self.pps)
        self.sel = set(self.doc.paste(ChartEditor.clipboard, beat))
        self.after_edit()

    def duplicate_selected(self):
        """Ctrl+D: a copy straight after the selection."""
        if self.sel and self.editable():
            self.sel = set(self.doc.duplicate(self.sel))
            self.after_edit()
            self.scroll_to(self.doc.to_sec(self.doc.by_id(self.sel_list()[0])["beat"]))

    def replace_filler(self, word, new, selected_only=False):
        """Replace a filler syllable ('nah' -> 'ooh') on every matching note."""
        if not self.editable():
            return 0
        k = self.doc.replace_text(word, new, self.sel if selected_only else None)
        if k:
            self.after_edit()
        self.info_lbl.config(text=f"replaced {k} \u00d7 '{word.strip()}' with "
                                  f"'{new.strip()}'" if k else f"no '{word.strip()}' notes found")
        return k

    def common_fillers(self):
        """Most used one-syllable words in the chart, as suggestions."""
        from collections import Counter
        from .chartdoc import _bare
        c = Counter(_bare(n["text"]) for n in self.doc.notes
                    if n["text"].strip() not in ("~", "-") and _bare(n["text"]))
        fill = ("nah", "na", "la", "ooh", "oh", "ah", "yeah", "hey", "whoa", "mm", "da", "doo")
        return [w for w, _ in c.most_common() if w in fill] or [w for w, _ in c.most_common(5)]

    def replace_dialog(self):
        """Small dialog: Replace [nah] with [ooh]  (all notes / selected)."""
        if not self.editable():
            return
        self.commit_panel()
        tk, ttk = self.tk, self.ttk
        d = tk.Toplevel(self.win)
        d.title("Replace filler")
        d.transient(self.win)
        d.resizable(False, False)
        self.theme.dark_title_bar(d, self.theme.mode() == "dark")
        f = ttk.Frame(d, padding=14)
        f.pack(fill="both", expand=True)
        sugg = self.common_fillers()
        find = tk.StringVar(value=sugg[0] if sugg else "nah")
        new = tk.StringVar(value="ooh")
        only = tk.BooleanVar(value=False)
        ttk.Label(f, text="Replace").grid(row=0, column=0, sticky="w", pady=3)
        fb = ttk.Combobox(f, textvariable=find, values=sugg, width=14)
        fb.grid(row=0, column=1, sticky="we", pady=3, padx=(8, 0))
        ttk.Label(f, text="with").grid(row=1, column=0, sticky="w", pady=3)
        nb = ttk.Entry(f, textvariable=new, width=16)
        nb.grid(row=1, column=1, sticky="we", pady=3, padx=(8, 0))
        cnt = ttk.Label(f, text="", style="Sub.TLabel")
        cnt.grid(row=2, column=0, columnspan=2, sticky="w", pady=(4, 0))
        oc = ttk.Checkbutton(f, text="Selected notes only", variable=only)
        oc.grid(row=3, column=0, columnspan=2, sticky="w", pady=(4, 0))
        if not self.sel:
            oc.state(["disabled"])

        def count(*_):
            k = len(self.doc.find_text(find.get(), self.sel if only.get() else None))
            cnt.config(text=f"{k} matching note{'s' if k != 1 else ''}")
        for var in (find, only):
            var.trace_add("write", count)
        count()

        def go(*_):
            if self.replace_filler(find.get(), new.get(), only.get()):
                d.destroy()
            else:
                count()
        btns = ttk.Frame(f)
        btns.grid(row=4, column=0, columnspan=2, sticky="e", pady=(12, 0))
        ttk.Button(btns, text="Cancel", command=d.destroy).pack(side="right")
        ttk.Button(btns, text="Replace all", style="Accent.TButton",
                   command=go).pack(side="right", padx=(0, 8))
        d.bind("<Return>", go)
        d.bind("<Escape>", lambda e: d.destroy())
        nb.focus_set()
        nb.select_range(0, "end")
        self._replace_win = d
        return d

    def delete_selected(self):
        if self.editable() and self.doc.delete(self.sel):
            self.sel = set()
            self.after_edit()

    def nudge(self, dbeat=0, dpitch=0):
        if self.editable() and self.doc.move(self.sel, dbeat, dpitch):
            self.after_edit()

    def stretch(self, d):
        ids = self.sel_list()
        if not ids or not self.editable():
            return
        self.doc.checkpoint()
        changed = False
        for i in ids:
            changed |= self.doc.resize(i, length=self.doc.by_id(i)["length"] + d,
                                       checkpoint=False)
        if changed:
            self.after_edit()
        else:
            self.doc.drop_checkpoint()

    def set_kind(self, kind):
        if self.editable() and self.doc.set_kind(self.sel, kind):
            self.after_edit()

    def set_singer(self, singer):
        """Duets: give the selected notes to singer 1 or 2 (saved as P1 / P2)."""
        if self.sel and self.editable() and self.doc.set_singer(self.sel, singer):
            self.after_edit()

    def toggle_break(self):
        ids = self.sel_list()
        if ids and self.editable() and self.doc.toggle_break(ids[0]):
            self.after_edit()

    def split_selected(self):
        ids = self.sel_list()
        if len(ids) == 1 and self.editable():
            new = self.doc.split(ids[0])
            if new:
                self.after_edit()

    def merge_selected(self):
        if self.editable() and self.doc.merge(self.sel):
            self.sel = {self.sel_list()[0]}
            self.after_edit()

    def play_selected(self):
        ids = self.sel_list()
        t = self.doc.to_sec(self.doc.by_id(ids[0])["beat"]) - 0.5 if ids else self.position()
        self.seek(max(0.0, t))
        if not self.playing:
            self.toggle()

    def focus_text(self):
        if len(self.sel) == 1 and not self.doc.read_only:
            w = self.fields["text"]
            w.focus_set()
            w.select_range(0, "end")
            w.icursor("end")

    def undo(self):
        self.commit_panel()
        if self.doc.undo():
            self.after_edit()

    def redo(self):
        if self.doc.redo():
            self.after_edit()

    def after_edit(self):
        """Re-read the chart into the drawing after any change."""
        ids = {n["id"] for n in self.doc.notes}
        self.sel &= ids
        self.song = self.doc.song()
        ps = [n["pitch"] for n in self.doc.notes]
        if ps:
            self.pmin, self.pmax = min(self.pmin, min(ps) - 1), max(self.pmax, max(ps) + 1)
        self.duration = max(self.duration, self.song["end"] + 2.0)
        self.redraw()
        self.load_panel()
        self.fill_lyrics()
        self.refresh_ui()

    def refresh_ui(self):
        title = ("UltraStar File Editor - " + os.path.basename(self.doc.path)
                 + (" *" if self.doc.dirty else ""))
        if self.ref_path:
            title += "  (outlined = " + os.path.basename(self.ref_path) + ")"
        self.win.title(title)
        ro = bool(self.doc.read_only)
        for b, on in ((self.undo_btn, self.doc.can_undo()), (self.redo_btn, self.doc.can_redo()),
                      (self.del_btn, bool(self.sel)), (self.split_btn, len(self.sel) == 1),
                      (self.merge_btn, len(self.sel) > 1), (self.save_btn, self.doc.dirty)):
            b.state(["!disabled"] if on and not ro else ["disabled"])

    def save(self):
        self.commit_panel()
        if self.doc.read_only:
            return self.editable()
        try:
            bak = self.doc.save()
        except OSError as e:
            from tkinter import messagebox
            messagebox.showerror("Save failed", str(e), parent=self.win)
            return False
        msg = "Saved " + os.path.basename(self.doc.path)
        if bak:
            msg += "  (original kept as " + os.path.basename(bak) + ")"
        from .learn import record                 # what the edits teach the generator
        learned = record(self.doc.path)
        if learned:
            msg += "; " + learned
        self.info_lbl.config(text=msg)
        self.refresh_ui()
        return True

    def close(self):
        self.commit_panel()
        if self.doc.dirty and not self.doc.read_only:
            from tkinter import messagebox
            ans = messagebox.askyesnocancel(
                "UltraStar File Editor", "Save changes to " + os.path.basename(self.doc.path) + "?",
                parent=self.win)
            if ans is None or (ans and not self.save()):
                return
        self.win.destroy()

    # ---- audio --------------------------------------------------------
    def _init_audio(self):
        mp3 = self.song["mp3"]
        if not mp3 or not os.path.exists(mp3):
            self.audio_msg = "audio file not found - display only"
            return
        try:
            import pygame
            pygame.mixer.init()
            pygame.mixer.music.load(mp3)
            self.pg = pygame
        except ImportError:
            self.audio_msg = "for playback:  pip install pygame"
        except Exception as e:
            self.audio_msg = f"audio unavailable: {e}"

    def position(self):
        if self.pg and self.started:
            p = self.pg.mixer.music.get_pos()
            if p >= 0:
                return self.base + p / 1000.0
            if self.playing:                      # reached the end
                self.playing, self.started = False, False
                self.base = self.duration
                self.play_btn.config(text="Play  (Space)")
        return self.base

    def _play_from(self, t):
        """Start playback at t seconds (formats without seeking start at 0)."""
        try:
            self.pg.mixer.music.play(start=t)
            self.base = t
        except self.pg.error:
            self.pg.mixer.music.play()
            self.base = 0.0
            self.info_lbl.config(text="this audio format can't seek - playing from the start")

    def toggle(self):
        if not self.pg:
            self.info_lbl.config(text=self.audio_msg)
            return
        m = self.pg.mixer.music
        if not self.started:
            if self.base >= self.duration - 0.5:  # at the end: start over
                self.base = 0.0
            self._play_from(self.base)
            self.started, self.playing = True, True
        elif self.playing:
            m.pause()
            self.playing = False
        else:
            m.unpause()
            self.playing = True
        self.play_btn.config(text="Pause  (Space)" if self.playing else "Play  (Space)")

    def seek(self, t):
        t = max(0.0, min(t, self.duration))
        self.base = t
        if self.pg:
            self._play_from(t)
            t = self.base
            self.started = True
            if not self.playing:
                self.pg.mixer.music.pause()
        self.draw_cursor(t)

    # ---- drawing ------------------------------------------------------
    def zoom(self, f):
        t = self.position()
        self.pps = max(15.0, min(600.0, self.pps * f))
        self.redraw()
        total = self.duration * self.pps
        self.cv.xview_moveto(max(0.0, (t * self.pps - 200) / total))

    def _resized(self, e):
        """Stretch the semitone rows to fill the window height."""
        rows = self.pmax - self.pmin + 1
        row_h = int(min(max((e.height - self.TOP - self.LANE) / rows, 8), 28))
        if row_h != self.row_h:
            self.row_h = row_h
            if self._resize_job:
                self.win.after_cancel(self._resize_job)
            self._resize_job = self.win.after(80, self._redraw_after_resize)

    def _redraw_after_resize(self):
        self._resize_job = None
        if self.alive:
            self.redraw()

    def _wheel(self, e):
        if e.state & 0x4:                          # Ctrl held
            self.zoom(1.15 if e.delta > 0 else 0.87)
        else:
            self.cv.xview_scroll(-1 if e.delta > 0 else 1, "units")

    def redraw(self):
        cv, ax = self.cv, self.axis
        cv.delete("all")
        ax.delete("all")
        self.layout_text()               # may change self.LANE (text rows)
        W = self.duration * self.pps
        H = self.TOP + (self.pmax - self.pmin + 1) * self.row_h + self.LANE
        cv.configure(scrollregion=(0, 0, W, H))
        ax.configure(height=H)
        for p in range(self.pmin, self.pmax + 1):
            y = self.TOP + (self.pmax - p) * self.row_h
            midi = p + PITCH_BASE
            c_row = midi % 12 == 0
            cv.create_line(0, y + self.row_h, W, y + self.row_h,
                           fill=self.OCT if c_row else self.GRID)
            ax.create_text(42, y + self.row_h / 2, anchor="e", fill=self.TXT,
                           font=("Segoe UI", 7),
                           text=f"{KEY_NAMES[midi % 12]}{midi // 12 - 1}")
        step = 1 if self.pps >= 120 else 5
        for s in range(0, int(self.duration) + 1, step):
            x = s * self.pps
            cv.create_line(x, self.TOP - 4, x, H - self.LANE, fill=self.GRID)
            cv.create_text(x + 2, 2, anchor="nw", fill=self.MUTED, font=("Segoe UI", 7),
                           text=f"{s // 60}:{s % 60:02d}")
        for t in self.song["cuts"]:
            cv.create_line(t * self.pps, self.TOP, t * self.pps, H - self.LANE,
                           fill=self.CUT, dash=(2, 3))
        if self.ref:                               # reference chart: outlines
            for x0, y0, x1, y1, n in preview_geometry(self.ref, self.pps, self.row_h,
                                                      self.pmin, self.pmax, self.TOP):
                cv.create_rectangle(x0, y0, x1, y1, outline=self.REF, width=2)
        self._rects = []
        from .health import note_flags
        self.flagged = note_flags(self.doc.notes)     # recomputed after every edit
        for x0, y0, x1, y1, n in preview_geometry(self.song, self.pps, self.row_h,
                                                  self.pmin, self.pmax, self.TOP):
            on = n["id"] in self.sel
            s = n.get("singer", 0)
            colour, width = self.outline(n, on)
            cv.create_rectangle(x0, y0, x1, y1, fill=self.fill(n["kind"], on, s),
                                outline=colour, width=width, tags=("note", f"n{n['id']}"))
            if n["kind"] in "RG":                  # rap: hatched so it reads apart
                cv.create_line(x0, y1, x1, y0, fill=self.BG, tags=("note-mark",))
            self._rects.append((x0, y0, x1, y1, n["id"]))
        if self.show_text.get():
            self.draw_lyrics(H)
        self.cursor = cv.create_line(0, 0, 0, H, fill=self.CUR, width=2)
        self.draw_cursor(self.position())

    def set_colours(self, p):
        self.BG, self.GRID, self.OCT, self.TXT = p["roll"], p["grid"], p["octave"], p["text"]
        self.NOTE, self.GOLD, self.FREE, self.REF = p["note"], p["gold"], p["free"], p["ref"]
        self.CUR, self.CUT, self.TICK, self.MUTED = p["cursor"], p["cut"], p["tick"], p["muted"]
        self.LINE, self.SEL = p["line"], p["fg"]
        self.GUIDE = "#ff4fd8"                    # smart guides: stands out on any note
        self.WARN = p["err"]                      # overlapping / zero-length notes

    def layout_text(self):
        """Choose how lyrics are shown at this zoom: syllables when there is
        room, otherwise whole words, using up to MAX_TEXT_ROWS stacked rows
        so labels never overlap or get cut off."""
        if not self.show_text.get():
            self._placed, self.LANE = [], 6
            return
        from tkinter import font as tkfont
        if not hasattr(self, "_fonts"):
            self._fonts = {8: tkfont.Font(family="Segoe UI", size=8),
                           7: tkfont.Font(family="Segoe UI", size=7)}
        tries = [("syllables", 2, 8), ("syllables", 3, 8), ("words", 3, 8)]
        tries += [("words", r, 8) for r in range(4, self.MAX_TEXT_ROWS + 1)]
        tries += [("words", self.MAX_TEXT_ROWS, 7)]
        for mode, rows, size in tries:
            placed, dropped = layout_lyrics(lyric_items(self.song, mode), self.pps,
                                            self._fonts[size].measure, rows, gap=3)
            if not dropped:
                break
        else:                            # overview: one shortened label per line
            mode, size, dropped = "lines", 8, 0
            placed = layout_lines(self.song["lines"], self.pps, self._fonts[8].measure)
        self._font = self._fonts[size]
        self.lyric_mode, self.lyric_dropped, self._placed = mode, dropped, placed
        used = 1 + max((r for _, r, _ in placed), default=0)
        self.LANE = used * self.TEXT_ROW_H + 6

    def draw_lyrics(self, H):
        y0 = H - self.LANE + 3
        for x, r, txt in self._placed:
            self.cv.create_text(x + 1, y0 + r * self.TEXT_ROW_H, anchor="nw", fill=self.TXT,
                                font=self._font, text=txt)
            if r:                                   # tick so a stacked label is
                self.cv.create_line(x, y0, x, y0 + r * self.TEXT_ROW_H + 2,  # traceable
                                    fill=self.TICK)

    def draw_cursor(self, t):
        if self.cursor is None:
            return
        H = self.TOP + (self.pmax - self.pmin + 1) * self.row_h + self.LANE
        x = t * self.pps
        self.cv.coords(self.cursor, x, 0, x, H)
        self.time_lbl.config(text=f"{int(t) // 60}:{t % 60:04.1f}")
        if hasattr(self, "_lyr_line_of"):
            self.paint_lyrics(t)

    def tick(self):
        if not self.alive:
            return
        t = self.position()
        if self.playing and not self._drag:
            self.follow_playback(t)
        self.draw_cursor(t)
        if self.playing and not self._drag:      # don't scroll under a drag
            total = self.duration * self.pps
            left, right = (v * total for v in self.cv.xview())
            x = t * self.pps
            if x > right - 80 or x < left:
                self.cv.xview_moveto(max(0.0, (x - 120) / total))
        self.win.after(40, self.tick)

    def follow_playback(self, t):
        """Follow: select the note being sung, so the Note fields show it."""
        if not self.follow.get():
            return
        focus = self.win.focus_get()
        if isinstance(focus, (self.ttk.Entry, self.tk.Entry)):   # typing in a field
            return
        n = self.note_at(t)
        if n is not None and self.sel != {n["id"]}:
            self.sel = {n["id"]}
            self.paint_selection()
            self.load_panel()
            self.refresh_ui()

    def _destroyed(self, e):
        if e.widget is self.win and self.alive:
            self.alive = False
            if self.pg:
                try:
                    self.pg.mixer.music.stop()
                    # SDL keeps the mp3 open until unloaded (Rename, Delete
                    # and Repair of the song would fail on Windows)
                    self.pg.mixer.music.unload()
                except Exception:
                    pass


PreviewWindow = ChartEditor          # old name, kept for callers and tests


def show_editor(path, ref=None, master=None):
    """Open the Chart Editor; without a ref, a '.orig' copy next to the chart
    (see find_reference) is outlined as the reference."""
    w = ChartEditor(master, path, ref or find_reference(path))
    if master is None:
        w.win.mainloop()
    return w


show_preview = show_editor
