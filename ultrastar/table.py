"""A light, themed table on a Tk Canvas for the Inventory tab.

ttk.Treeview can't colour single cells, and the inventory wants a green tick
or a red cross per file column, so this draws the rows itself.  Only the
visible rows are drawn, so a library of thousands of songs stays quick.

    t = Table(parent, [Column("artist", "Artist", 160, stretch=2),
                       Column("cover", "Cover", 60, kind="check")])
    t.set_rows([{"id": "...", "artist": "Oasis", "cover": True}])
    t.on_select = lambda row: ...        # row dict or None
    t.on_menu = lambda event, row: ...   # right-click on a row

With multi=True the ticks are the selection, as in a file manager: click,
Ctrl+click (add/remove), Shift+click or Shift+arrows (a range from the last
clicked row), drag over rows (a range; Ctrl+drag adds), drag down the tick
column (ticks or unticks every row it crosses), Ctrl+A (every row shown).
"""
from dataclasses import dataclass



@dataclass
class Column:
    key: str
    title: str
    width: int = 100
    stretch: float = 0          # share of spare width (0 = fixed)
    kind: str = "text"          # "text", "check" (tick/cross), "select" (checkbox)
                                # or "score" (0-100, green / gold / red; blank = none)
    anchor: str = "w"
    sort: str = ""              # row key to sort by instead of `key` (e.g. a timestamp
                                # behind a date shown as text)
    desc_first: bool = False    # the first click sorts high to low (newest first)


def sort_key(value):
    """Sort text case-insensitively, numbers numerically, blanks last."""
    if isinstance(value, bool):
        return (0, int(value), "")
    s = str(value or "").strip()
    if not s:
        return (2, 0, "")
    try:
        return (0, float(s), "")
    except ValueError:
        return (1, 0, s.casefold())


def draw_mark(canvas, cx, cy, ok, colour, size=6):
    """A tick or a cross drawn with lines (no font needs the glyphs)."""
    s = size
    if ok:
        canvas.create_line(cx - s, cy, cx - s / 3, cy + s * 0.7, cx + s, cy - s * 0.8,
                           fill=colour, width=2.5, capstyle="round", joinstyle="round")
    else:
        canvas.create_line(cx - s * 0.75, cy - s * 0.75, cx + s * 0.75, cy + s * 0.75,
                           fill=colour, width=2.5, capstyle="round")
        canvas.create_line(cx - s * 0.75, cy + s * 0.75, cx + s * 0.75, cy - s * 0.75,
                           fill=colour, width=2.5, capstyle="round")


def draw_box(canvas, cx, cy, fill, ink, outline, on, partial=False, size=7):
    """A checkbox: a filled square with a tick (on) or a dash (some), else an
    empty outline."""
    s = size
    if on or partial:
        canvas.create_rectangle(cx - s, cy - s, cx + s, cy + s, fill=fill, outline=outline)
        if on:
            canvas.create_line(cx - s * 0.55, cy, cx - s / 6, cy + s * 0.45, cx + s * 0.6,
                               cy - s * 0.5, fill=ink, width=2, capstyle="round")
        else:
            canvas.create_line(cx - s * 0.5, cy, cx + s * 0.5, cy, fill=ink, width=2)
    else:
        canvas.create_rectangle(cx - s, cy - s, cx + s, cy + s, outline=outline, width=1.5)


class Table:
    ROW_H = 26
    HEAD_H = 30
    score_high, score_low = 80, 65          # "score" column colours

    def __init__(self, parent, columns):
        import tkinter as tk
        from tkinter import font as tkfont
        from tkinter import ttk

        from . import theme
        self.theme = theme
        self.columns = list(columns)
        self.frame = ttk.Frame(parent)
        self.canvas = tk.Canvas(self.frame, highlightthickness=0, borderwidth=0,
                                takefocus=1)
        self.sb = ttk.Scrollbar(self.frame, orient="vertical", command=self.yview)
        self.sb.pack(side="right", fill="y")
        self.canvas.pack(side="left", fill="both", expand=True)
        self.font = tkfont.Font(family=theme.FONT, size=10)
        self.bold = tkfont.Font(family=theme.FONT, size=10, weight="bold")
        self.rows = []              # all rows, current sort
        self.top = 0                # first visible row
        self.selected = None        # id of the selected row (the highlighted one)
        self.checked = set()        # ids ticked in the "select" column
        self.on_check = None        # called after the ticks change
        self.sort_by, self.sort_desc = None, False
        self.on_select = None
        self.on_menu = None
        self.on_activate = None     # Enter key
        self.on_delete = None       # Delete key
        self.multi = False          # True: clicking a row ticks just it (Ctrl/Shift add)
        self.anchor = None          # id a Shift range starts from (the last clicked row)
        self._base = set()          # ticks kept outside the Shift/drag range
        self._drag = None           # a drag over rows in progress
        self._xs = []
        c = self.canvas
        c.bind("<Configure>", lambda e: self.redraw())
        c.bind("<Button-1>", self._click)
        c.bind("<B1-Motion>", self._drag_to)
        c.bind("<ButtonRelease-1>", lambda e: setattr(self, "_drag", None))
        c.bind("<Button-3>", self._right_click)
        c.bind("<Button-2>", self._right_click)        # macOS
        c.bind("<MouseWheel>", lambda e: self.scroll(-int(e.delta / 120) * 3 or
                                                     (-1 if e.delta > 0 else 1)))
        c.bind("<Button-4>", lambda e: self.scroll(-3))
        c.bind("<Button-5>", lambda e: self.scroll(3))
        for key, step in (("<Up>", -1), ("<Down>", 1), ("<Prior>", "-page"),
                          ("<Next>", "page"), ("<Home>", "home"), ("<End>", "end")):
            c.bind(key, lambda e, s=step: self.move(s))
            c.bind(key.replace("<", "<Shift-"), lambda e, s=step: self.move(s, extend=True))
        for key in ("<Control-a>", "<Control-A>"):
            c.bind(key, lambda e: self.select_all())
        c.bind("<Return>", lambda e: self.on_activate and self.on_activate(self.selected_row()))
        c.bind("<KP_Enter>", lambda e: self.on_activate and self.on_activate(self.selected_row()))
        c.bind("<Delete>", lambda e: self.on_delete and self.on_delete())
        c.bind("<space>", lambda e: self.selected is not None and self.toggle(self.selected))
        # hover text: head_tips[column key] over a header, cell_tip(row, key) over a cell
        self.head_tips, self.cell_tip = {}, None
        from .widgets import ImageHover, Tooltip
        self.tooltip = Tooltip(c, self._tip_text, per_event=True)
        # a picture over a cell: cell_image(row, key) -> (path, text) or None
        self.cell_image = None
        self.image_hover = ImageHover(c, self._image_at)

    # ------------------------------------------------------------ data ---
    def set_rows(self, rows):
        """Show these rows (dicts with an "id"), keeping sort and selection."""
        self.rows = list(rows)
        self._sort()
        if self.selected is not None and self.index_of(self.selected) is None:
            self.selected = None
            self._fire()
        self.top = max(0, min(self.top, len(self.rows) - self.visible_rows()))
        self.redraw()

    def index_of(self, rid):
        for i, r in enumerate(self.rows):
            if r["id"] == rid:
                return i
        return None

    def selected_row(self):
        i = self.index_of(self.selected) if self.selected is not None else None
        return self.rows[i] if i is not None else None

    def select(self, rid, see=True):
        old = self.selected
        self.selected = rid
        if see and rid is not None:
            self.see(self.index_of(rid))
        self.redraw()
        if old != rid:
            self._fire()

    # ----------------------------------------------------------- ticks ---
    def toggle(self, rid):
        self.checked.symmetric_difference_update({rid})
        self.redraw()
        if self.on_check:
            self.on_check()
        return "break"

    def check_all(self, on=True):
        """Tick (or untick) every row shown now."""
        ids = {r["id"] for r in self.rows}
        if on:
            self.checked |= ids
        else:
            self.checked -= ids
        self.redraw()
        if self.on_check:
            self.on_check()

    def select_all(self):
        """Ctrl+A: tick every row shown now (multi tables only)."""
        if self.multi:
            self.check_all(True)
        return "break"

    def _set_anchor(self, rid, base=()):
        self.anchor, self._base = rid, set(base)

    def _range(self, i):
        """The ticks for a range from the anchor row to row i."""
        a = self.index_of(self.anchor) if self.anchor is not None else None
        if a is None:
            a = i
            self._set_anchor(self.rows[i]["id"], self.checked - {self.rows[i]["id"]})
        lo, hi = sorted((a, i))
        return self._base | {r["id"] for r in self.rows[lo:hi + 1]}

    def _fire(self):
        if self.on_select:
            self.on_select(self.selected_row())

    def column(self, key):
        return next((c for c in self.columns if c.key == key), None)

    def sort(self, key, desc=None):
        if desc is None:
            col = self.column(key)
            desc = (not self.sort_desc if key == self.sort_by
                    else bool(col and col.desc_first))
        self.sort_by, self.sort_desc = key, desc
        self._sort()
        if self.selected is not None:
            self.see(self.index_of(self.selected))
        self.redraw()

    def _sort(self):
        if self.sort_by:
            col = self.column(self.sort_by)
            k = (col.sort if col and col.sort else self.sort_by)
            self.rows.sort(key=lambda r: (sort_key(r.get(k)),
                                          sort_key(r.get("artist")), sort_key(r.get("title"))),
                           reverse=self.sort_desc)
            # blanks last in both directions (no video, no score...)
            blank = [r for r in self.rows if sort_key(r.get(k))[0] == 2]
            if blank and self.sort_desc:
                self.rows = [r for r in self.rows if sort_key(r.get(k))[0] != 2] + blank[::-1]

    # ------------------------------------------------------- scrolling ---
    def visible_rows(self):
        h = self.canvas.winfo_height()
        return max(1, (h - self.HEAD_H) // self.ROW_H)

    def scroll(self, n):
        self.image_hover.hide()
        self.top = max(0, min(self.top + n, len(self.rows) - self.visible_rows()))
        self.redraw()

    def see(self, i):
        if i is None:
            return
        vis = self.visible_rows()
        if i < self.top:
            self.top = i
        elif i >= self.top + vis:
            self.top = i - vis + 1
        self.top = max(0, self.top)

    def yview(self, *args):
        n = max(1, len(self.rows))
        if args and args[0] == "moveto":
            self.top = int(float(args[1]) * n)
        elif args and args[0] == "scroll":
            step = int(args[1]) * (self.visible_rows() if args[2] == "pages" else 1)
            self.top += step
        self.top = max(0, min(self.top, len(self.rows) - self.visible_rows()))
        self.redraw()

    def move(self, step, extend=False):
        """Arrow/Page/Home/End keys; extend (Shift) ticks the range from the
        anchor row to the new row."""
        if not self.rows:
            return "break"
        i = self.index_of(self.selected) if self.selected is not None else None
        vis = self.visible_rows()
        if step == "home":
            i = 0
        elif step == "end":
            i = len(self.rows) - 1
        elif step in ("page", "-page"):
            i = (i or 0) + (vis if step == "page" else -vis)
        else:
            i = (-1 if step > 0 else len(self.rows)) if i is None else i
            i += step
        i = max(0, min(i, len(self.rows) - 1))
        if self.multi and extend:               # Shift+key: grow/shrink the range
            self.checked = self._range(i)
        elif self.multi:                        # keyboard: the new row is the selection
            self.checked = {self.rows[i]["id"]}
            self._set_anchor(self.rows[i]["id"])
        self.select(self.rows[i]["id"])
        if self.multi and self.on_check:
            self.on_check()
        return "break"

    # ----------------------------------------------------------- mouse ---
    def _tip_text(self, e):
        col = self._col_at(e.x)
        if col is None:
            return ""
        if e.y < self.HEAD_H:
            return self.head_tips.get(col.key, "")
        row = self._row_at(e.y)
        return (self.cell_tip(row, col.key) or "") if row and self.cell_tip else ""

    def _image_at(self, e):
        if not self.cell_image or e.y < self.HEAD_H:
            return None
        col, row = self._col_at(e.x), self._row_at(e.y)
        return self.cell_image(row, col.key) if row and col else None

    def _row_at(self, y):
        if y < self.HEAD_H:
            return None
        i = self.top + int((y - self.HEAD_H) // self.ROW_H)
        return self.rows[i] if 0 <= i < len(self.rows) else None

    def _col_at(self, x):
        for col, (x0, x1) in zip(self.columns, self._xs):
            if x0 <= x < x1:
                return col
        return None

    def _click(self, e):
        self.canvas.focus_set()
        self._drag = None
        col = self._col_at(e.x)
        if e.y < self.HEAD_H:
            if col and col.kind == "select":        # header box: all / none
                self.check_all(not all(r["id"] in self.checked for r in self.rows))
            elif col:
                self.sort(col.key)
            return
        row = self._row_at(e.y)
        if row and col and col.kind == "select":
            self.toggle(row["id"])
            # dragging on from here ticks/unticks every box it crosses
            self._drag = {"paint": row["id"] in self.checked, "start": self.index_of(row["id"]),
                          "base": set(self.checked)}
            self._set_anchor(row["id"], self.checked - {row["id"]})
            return
        if self.multi and row:                  # the ticks are the selection
            state = getattr(e, "state", 0) or 0
            rid = row["id"]
            if state & 0x1 and self.anchor is not None and \
                    self.index_of(self.anchor) is not None:     # Shift: a range
                self.checked = self._range(self.index_of(rid))
            elif state & 0x4:                   # Ctrl: add / remove this row
                self.checked.symmetric_difference_update({rid})
                self._set_anchor(rid, self.checked - {rid})
            else:
                self.checked = {rid}
                self._set_anchor(rid)
            if not state & 0x1:                 # a drag from here selects a range
                self._drag = {"paint": None, "start": self.index_of(rid)}
            self.select(rid, see=False)
            if self.on_check:
                self.on_check()
            return
        self.select(row["id"] if row else None, see=False)

    def _drag_to(self, e):
        """Button held down and moved: tick the rows from where it started to
        the row under the mouse; past the top/bottom edge the table scrolls."""
        d = self._drag
        if not d or not self.multi or not self.rows:
            return
        h = self.canvas.winfo_height()
        if e.y < self.HEAD_H:
            self.scroll(-1)
        elif e.y > h:
            self.scroll(1)
        y = max(self.HEAD_H, min(e.y, h - 1))
        i = min(self.top + int((y - self.HEAD_H) // self.ROW_H), len(self.rows) - 1)
        lo, hi = sorted((d["start"], i))
        crossed = {r["id"] for r in self.rows[lo:hi + 1]}
        if d["paint"] is None:                  # rows: a range from the anchor
            new = self._range(i)
        elif d["paint"]:                        # tick column: tick what it crosses
            new = d["base"] | crossed
        else:                                   # ... or untick it
            new = d["base"] - crossed
        if new != self.checked or self.selected != self.rows[i]["id"]:
            self.checked = new
            self.select(self.rows[i]["id"], see=False)
            if self.on_check:
                self.on_check()

    def _right_click(self, e):
        self.canvas.focus_set()
        row = self._row_at(e.y)
        if row is None:
            return
        self.select(row["id"], see=False)
        if self.on_menu:
            self.on_menu(e, row)

    # --------------------------------------------------------- drawing ---
    def _layout(self, width):
        fixed = sum(c.width for c in self.columns)
        spare = max(0, width - fixed)
        weight = sum(c.stretch for c in self.columns) or 1
        xs, x = [], 0
        for c in self.columns:
            w = c.width + (spare * c.stretch / weight if c.stretch else 0)
            xs.append((int(x), int(x + w)))
            x += w
        self._xs = xs
        return xs

    def _elide(self, text, width, font):
        if font.measure(text) <= width:
            return text
        while text and font.measure(text + "…") > width:
            text = text[:-1]
        return text + "…"

    def _ink(self):
        return "#000000" if self.theme.mode() == "dark" else "#ffffff"

    def redraw(self):
        c = self.canvas
        p = self.theme.palette()
        c.delete("all")
        W = c.winfo_width()
        c.configure(background=p["field"])
        xs = self._layout(W)
        c.create_rectangle(0, 0, W, self.HEAD_H, fill=p["panel"], outline="")
        c.create_line(0, self.HEAD_H - 1, W, self.HEAD_H - 1, fill=p["line"])
        for col, (x0, x1) in zip(self.columns, xs):
            title = col.title
            if col.key == self.sort_by:
                title += "  ▼" if self.sort_desc else "  ▲"
            anchor = "center" if col.kind in ("check", "select") else col.anchor
            tx = (x0 + x1) / 2 if anchor == "center" else x0 + 10
            if col.kind == "select":
                ids = [r["id"] for r in self.rows]
                n = sum(i in self.checked for i in ids)
                draw_box(c, tx, self.HEAD_H / 2, p["accent"], self._ink(), p["muted"],
                         bool(ids) and n == len(ids), partial=0 < n < len(ids))
                continue
            c.create_text(tx, self.HEAD_H / 2, text=self._elide(title, x1 - x0 - 14, self.bold),
                          anchor=anchor if anchor != "w" else "w", font=self.bold, fill=p["fg"])
            if x0:
                c.create_line(x0, 6, x0, self.HEAD_H - 6, fill=p["line"])
        vis = self.visible_rows() + 1
        for n, row in enumerate(self.rows[self.top:self.top + vis]):
            y0 = self.HEAD_H + n * self.ROW_H
            sel = row["id"] == self.selected
            bg = p["accent"] if sel else (p["panel"] if (self.top + n) % 2 else p["field"])
            fg = ("#000000" if self.theme.mode() == "dark" else "#ffffff") if sel else p["fg"]
            c.create_rectangle(0, y0, W, y0 + self.ROW_H, fill=bg, outline="")
            for col, (x0, x1) in zip(self.columns, xs):
                v = row.get(col.key)
                cy = y0 + self.ROW_H / 2
                if col.kind == "select":
                    draw_box(c, (x0 + x1) / 2, cy, fg if sel else p["accent"],
                             bg if sel else self._ink(), fg if sel else p["muted"],
                             row["id"] in self.checked)
                elif col.kind == "check":
                    colour = fg if sel else (p["ok"] if v else p["err"])
                    draw_mark(c, (x0 + x1) / 2, cy, bool(v), colour)
                elif col.kind == "score":
                    if v is not None and v != "":
                        colour = fg if sel else (p["ok"] if v >= self.score_high else
                                                 p["gold"] if v >= self.score_low else p["err"])
                        c.create_text((x0 + x1) / 2, cy, anchor="center", font=self.font,
                                      fill=colour, text=str(v))
                else:
                    c.create_text(x0 + 10, cy, anchor="w", font=self.font, fill=fg,
                                  text=self._elide(str(v or ""), x1 - x0 - 16, self.font))
        if not self.rows:
            c.create_text(W / 2, self.HEAD_H + 40, text=getattr(self, "empty_text", ""),
                          fill=p["muted"], font=self.font, anchor="n", justify="center",
                          width=max(200, W - 80))
        n = len(self.rows)
        if n:
            self.sb.set(self.top / n, min(1.0, (self.top + vis - 1) / n))
        else:
            self.sb.set(0, 1)
