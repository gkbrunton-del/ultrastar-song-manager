"""The "UltraStar Inventory" tab: every song folder in the library with what
it has (cover, video, music, UltraStar file), a filter that narrows the list
as you type, and actions on the selected song.  Actions are buttons (enabled
once a row is selected) and the same in a right-click menu; Generate, Rename
and Delete ask for confirmation first."""
import os
import shutil

from . import library
from .fileio import keep_original
from .filterexpr import Filter, help_text
from .table import Column, Table

FILTERS = ("All songs", "Missing anything", "Missing cover", "Missing video",
           "Missing music", "Missing UltraStar file", "Known issue", "Needs repair")
_MISSING = {"Missing cover": "cover", "Missing video": "video",
            "Missing music": "mp3", "Missing UltraStar file": "chart"}
LOADING = "Loading your song library..."

# filter box fields: name -> (getter, what it is)
FIELDS = {
    "artist": (lambda r: r["artist"], "the artist"),
    "title": (lambda r: r["title"], "the song title"),
    "year": (lambda r: r["year"], "release year (year= finds songs without one)"),
    "genre": (lambda r: r["genre"], "genre"),
    "folder": (lambda r: r["entry"].name, "the song folder's name"),
    "cover": (lambda r: r["cover"], "yes / no"),
    "video": (lambda r: r["video"], "yes / no"),
    "music": (lambda r: r["mp3"], "yes / no (a damaged mp3 counts as no)"),
    "ultrastar": (lambda r: r["chart"], "yes / no: has an UltraStar file"),
    "issue": (lambda r: r["entry"].issue, "known problem, e.g. issue=damaged; issue!= any"),
    "duet": (lambda r: r["entry"].duet, "yes / no: a chart for two singers"),
    "health": (lambda r: r.get("health", ""),
               "problems the last Health Check found (health= none, health!= some; "
               "health=overlap one kind, by the word in [ ] in the Health Check's rows)"),
    "res": (lambda r: str(r["res_h"] or ""),
            "video picture height in pixels, e.g. res<720 (res= no video or not measured)"),
    "confidence": (lambda r: "" if r["conf"] is None else str(r["conf"]),
                   "0-100, how far to trust a generated chart (confidence<65 = check it)"),
    "added": (lambda r: r["added"], "date added, YYYY-MM-DD (added=2026-12 = that month)"),
}
FILTER_HELP = help_text([(k, v[1]) for k, v in FIELDS.items()]) + \
    "\n\nExamples:  year=  genre=rock|pop  video=no  year=1980-1989 -live  conf<65"


def needs_repair(e):
    """What Repair would fetch again for a song: ['video', 'mp3'] (missing,
    or damaged: a known issue).  A damaged cover is Find Cover's job."""
    bad = library.issue_kinds(e.issue)
    return [k for k in ("video", "mp3") if not getattr(e, k) or k in bad]

COLUMNS = [Column("sel", "", 36, kind="select"),
           Column("artist", "Artist", 150, stretch=2),
           Column("title", "Title", 170, stretch=3),
           Column("year", "Year", 64),
           Column("genre", "Genre", 110, stretch=1),
           Column("cover", "Cover", 66, kind="check"),
           Column("video", "Video", 66, kind="check"),
           Column("res", "Resolution", 92, sort="res_h", desc_first=True),
           Column("mp3", "Music", 66, kind="check"),
           Column("chart", "UltraStar", 84, kind="check"),
           Column("conf", "Confidence", 92, kind="score"),
           Column("added", "Added", 96, sort="added_ts", desc_first=True)]
HEAD_TIPS = {"conf": "How far to trust a generated chart, 0-100: about the agreement with "
                     "a hand-made chart to expect.\nGreen 80+ likely fine, gold 65-79, red under "
                     "65: check it in the UltraStar File Editor.\nBlank: not made by this generator. "
                     "Hover a number for the reasons.",
             "added": "When the song came into the library (its folder was made).\n"
                      "Click to list the newest first, e.g. to check the latest ones."}


def scan_progress(report, clock=None):
    """progress(done, total) for library.scan -> report(text): the count, a
    rough time left, and on a slow first read why it takes a while."""
    import time
    clock = clock or time.monotonic
    start = {}

    def progress(i, n):
        now = clock()
        if not start:
            start.update(t=now, i=i)
        text = f"{LOADING}  {i} of {n} song folders read"
        left, took = n - i, now - start["t"]
        done = i - start["i"]
        if left and done >= 20 and took >= 3:
            secs = left * took / done
            text += (f", about {max(1, round(secs / 60))} min left" if secs >= 90
                     else f", about {max(5, round(secs / 5) * 5)} s left")
            if took / done > 0.05:       # slower than ~20 folders a second
                text += ("\nThe first time, every song's chart is opened "
                         "(slow on a USB or network drive, or while the virus "
                         "scanner checks each file); later starts only re-read "
                         "songs that changed.")
        report(text)
    return progress


def added_text(ts, full=False):
    """A date-added timestamp as shown: '2026-12-05' (full: with the time);
    '' when unknown."""
    import time
    if not ts:
        return ""
    try:
        return time.strftime("%Y-%m-%d %H:%M" if full else "%Y-%m-%d", time.localtime(ts))
    except (OverflowError, OSError, ValueError):
        return ""


def cell_tip(row, key):
    if key == "conf":
        return row["entry"].confidence_note
    if key == "added" and row.get("added_ts"):
        return f"Added {added_text(row['added_ts'], full=True)}"
    return ""


def cover_image(row, key):
    """Hovering the Cover cell: the song's cover, or a word on why not."""
    if key != "cover":
        return None
    e = row["entry"]
    if not e.cover:
        return None
    if not row["cover"]:                      # the Health Check found it blank on disk
        return ("", "damaged cover")
    return (e.cover, "")


def to_row(e, health_texts=None):
    bad = library.issue_kinds(e.issue)            # a damaged file counts as missing
    return {"id": e.folder, "artist": e.artist, "title": e.title, "year": e.year,
            "genre": e.genre, "cover": bool(e.cover) and "cover" not in bad,
            "video": bool(e.video) and "video" not in bad,
            "mp3": bool(e.mp3) and "mp3" not in bad, "chart": bool(e.chart),
            "conf": e.confidence, "added": added_text(e.added),
            "added_ts": e.added or None, "entry": e,
            "res": f"{e.res}p" if e.res and e.video else "", "res_h": e.res or None,
            "health": (health_texts or {}).get(e.folder, "")}


def _hay(row):
    return " ".join((row["artist"], row["title"], row["year"], row["genre"],
                     row["entry"].name))


def make_filter(query):
    """The filter box's text -> Filter (see filterexpr for the syntax)."""
    if not isinstance(query, str):
        query = " ".join(query)                  # a list of words (older callers)
    return Filter(query, {k: v[0] for k, v in FIELDS.items()}, _hay)


def matches(row, words, show="All songs"):
    """Live filter: every typed word must appear in artist/title/year/genre
    (any order, any case), field=value terms too (filterexpr); `show` narrows
    to songs missing something.  words: the query, a word list or a Filter."""
    e = row["entry"]
    if show == "Missing anything" and not e.missing and not e.issue:
        return False
    if show in _MISSING and row[_MISSING[show]]:
        return False
    if show == "Known issue" and not e.issue:
        return False
    if show == "Needs repair" and not needs_repair(e):
        return False
    f = words if isinstance(words, Filter) else make_filter(words)
    return f.match(row)


def health_text(problems):
    """A row's health text: each problem with its key, so the filter finds
    one kind (health=overlap): 'warning [overlap]: 2 note(s) overlap ...'."""
    return "; ".join(f"{p.severity} [{p.key}]: {p.text}" for p in problems)


def sync_damage(entries, report):
    """Remember the files a Health Check found blank on disk as each song's
    known issue (the Inventory then lists it under Needs repair), and forget
    such an issue once the files read fine again.  A run's "damaged mp3" is
    kept unless the check found what is wrong.  -> True if anything changed."""
    changed = False
    for e in entries:
        kinds = [p.damaged for p in report.get(e.folder, []) if p.damaged]
        if kinds:
            text = library.disk_damage_issue(kinds)
            if e.issue != text:
                library.set_issue(e.folder, text)
                changed = True
        elif (e.issue or "").startswith(library.DISK_DAMAGE):
            library.clear_issue(e.folder)
            changed = True
    return changed


class InventoryTab:
    def __init__(self, parent, app):
        import tkinter as tk
        from tkinter import ttk
        self.tk, self.ttk = tk, ttk
        self.app, self.root = app, app.root
        self.all_rows = []
        self.health_texts = {}      # folder -> the last Health Check's text (kept over rescans)
        self.scanning = False
        self._after = None
        f = ttk.Frame(parent, padding=(0, 10, 0, 0))
        f.pack(fill="both", expand=True)
        self.frame = f

        bar = ttk.Frame(f)
        bar.pack(fill="x", pady=(0, 8))
        ttk.Label(bar, text="Filter").pack(side="left", padx=(0, 8))
        self.query = tk.StringVar()
        box = ttk.Frame(bar)                 # entry + its clear button stay together
        box.pack(side="left")
        self.search = ttk.Entry(box, textvariable=self.query, width=34)
        self.search.pack(side="left")
        self.clear_btn = ttk.Button(box, text="\u00d7", width=3, command=self.clear_filter)
        self.query.trace_add("write", lambda *_: self._refilter_soon())
        self.query.trace_add("write", lambda *_: self._show_clear())
        self.search.bind("<Escape>", lambda e: self.clear_filter())
        self.search.bind("<Down>", lambda e: (self.table.canvas.focus_set(),
                                              self.table.move(1)))
        from .widgets import help_button
        help_button(bar, "Inventory filter", FILTER_HELP).pack(side="left", padx=(4, 0))
        self.show = tk.StringVar(value=FILTERS[0])
        cb = ttk.Combobox(bar, textvariable=self.show, values=FILTERS, state="readonly",
                          width=22)
        cb.pack(side="left", padx=(10, 0))
        cb.bind("<<ComboboxSelected>>", lambda e: self.refilter())
        self.count = ttk.Label(bar, text="", style="Sub.TLabel")
        self.count.pack(side="left", padx=(12, 0))
        self.rescan_btn = ttk.Button(bar, text="Rescan", command=self.rescan)
        self.rescan_btn.pack(side="right")
        self.health_btn = ttk.Button(bar, text="Health Check", command=self.health_check)
        self.health_btn.pack(side="right", padx=(0, 8))

        self.table = Table(f, COLUMNS)
        self.table.empty_text = "No songs found. Pick your song library folder above."
        self.table.frame.pack(fill="both", expand=True)
        self.table.on_select = lambda row: self.update_buttons()
        self.table.on_menu = self.popup
        self.table.on_activate = lambda row: row and self.load()
        # Delete key = the Delete... button (it asks first; Recycle Bin)
        self.table.on_delete = lambda: (self.del_btn.instate(["!disabled"])
                                        and self.delete_any())
        self.table.sort("artist", desc=False)
        self.table.head_tips = HEAD_TIPS
        self.table.cell_tip = cell_tip
        self.table.cell_image = cover_image

        # ---- the selected songs: click a row, Ctrl/Shift+click or tick boxes
        # for more.  "1" actions need exactly one song; "n" ones work on all.
        self.table.multi = True
        self.table.on_check = self.update_buttons
        self.actions = [
            ("Load in Generator", self.load, "1", "row"),
            ("Preview Song", self.preview, "1", "playable"),
            ("Open Folder", self.open_folder, "1", "row"),
            ("Rename...", self.rename, "1", "write"),
            ("Backups...", self.backups, "1", "chart"),
            ("Replace Video...", self.replace_video, "1", "write"),
            (None, None, None, None),
            ("Generate UltraStar File(s)...", self.generate_any, "n", "mp3"),
            ("Find Cover(s)", self.cover_any, "n", "write"),
            ("Year/Genre", self.year_genre_any, "n", "write"),
            ("Repair...", self.repair_any, "n", "write"),
            ("Better Video(s)...", self.better_videos, "n", "write"),
            ("Accuracy Report", self.accuracy_report, "n", "row"),
            ("Delete...", self.delete_any, "n", "write"),
        ]
        self.buttons = {}
        row1 = ttk.Frame(f)
        row1.pack(fill="x", pady=(10, 0))
        ttk.Label(row1, text="Selected song(s)").pack(side="left", padx=(0, 8))
        ttk.Button(row1, text="All", width=5,
                   command=lambda: self.table.check_all(True)).pack(side="left")
        ttk.Button(row1, text="None", width=6,
                   command=lambda: self.table.check_all(False)).pack(side="left", padx=(6, 0))
        self.ticked = ttk.Label(row1, text="", style="Sub.TLabel", width=14)
        self.ticked.pack(side="left", padx=(10, 6))
        row2 = ttk.Frame(f)
        row2.pack(fill="x", pady=(8, 0))
        ttk.Label(row2, text="", width=len("Selected song(s)")).pack(side="left", padx=(0, 8))
        bar_for = {"1": row1, "n": row2}
        for text, cmd, many, _need in self.actions:
            if text:
                b = ttk.Button(bar_for[many], text=text, command=cmd,
                               style="Accent.TButton" if text == "Load in Generator"
                               else "TButton")
                b.pack(side="left", padx=(0, 8) if many == "n" else (8, 0))
                self.buttons[text] = b
        # older names (tests, other tabs)
        self.gen_btn = self.buttons["Generate UltraStar File(s)..."]
        self.covers_btn = self.buttons["Find Cover(s)"]
        self.info_btn = self.buttons["Year/Genre"]
        self.repair_btn = self.buttons["Repair..."]
        self.report_btn = self.buttons["Accuracy Report"]
        self.del_btn = self.buttons["Delete..."]
        self.batch_buttons = (self.gen_btn, self.covers_btn, self.info_btn, self.repair_btn,
                              self.report_btn, self.del_btn)
        self.status = ttk.Label(f, text="", style="Status.TLabel", anchor="w")
        self.status.pack(fill="x", pady=(6, 0))
        self.menu = tk.Menu(self.root, tearoff=0)
        self.update_buttons()

    # ------------------------------------------------------------ scan ---
    def rescan(self, quiet=False):
        root_dir = self.app.library()
        if self.scanning or not root_dir:
            return
        self.scanning = True
        self.rescan_btn.state(["disabled"])
        empty = self.table.empty_text
        loading = not quiet or not self.all_rows
        if loading:                           # say so in the list: big libraries are slow
            self.status.config(text="Scanning...")
            self.table.empty_text = LOADING
            self.table.set_rows([])
            self.count.config(text="Loading...")

        def progress(text):
            if loading and self.scanning:
                self.table.empty_text = text
                self.table.redraw()

        def finish():
            self.scanning = False
            self.rescan_btn.state(["!disabled"])
            self.fill_res(entries_seen[0])

        entries_seen = [[]]

        def done(entries):
            entries_seen[0] = entries
            self.table.empty_text = empty
            self.all_rows = [to_row(e, self.health_texts) for e in entries]
            self.refilter()
            if loading:
                self.status.config(text="")
            if not any(e.tags_pending for e in entries):
                return finish()
            # the list is shown; year/genre from the mp3 tags follow (opening
            # every mp3 is the slow part on a USB stick)
            self.status.config(text="Reading year and genre from the audio files...")

            def tags_done(_changed):
                finish()
                self.all_rows = [to_row(e, self.health_texts) for e in entries]
                self.refilter()
                self.status.config(text="")

            def tags_failed(err):
                finish()
                self.status.config(text=f"Couldn't read every audio file's tags: {err}")
            self.app.run_bg(
                lambda report: library.fill_tags(entries, lambda i, n: report(
                    f"Reading year and genre from the audio files: {i} of {n}")
                    if i % 10 == 0 or i == n else None),
                tags_done, tags_failed, progress=lambda t: self.status.config(text=t))

        def failed(err):
            self.scanning = False
            self.rescan_btn.state(["!disabled"])
            self.table.empty_text = empty
            self.refilter()
            self.status.config(text=f"Scan failed: {err}")

        def work(report):
            return library.scan(root_dir, scan_progress(report), tags=False)
        self.app.run_bg(work, done, failed, progress=progress)

    def health_check(self):
        """Look for problems in every song folder (health.py) and list them."""
        from . import health
        entries = [r["entry"] for r in self.all_rows]
        if not entries or self.scanning:
            return
        self.health_btn.state(["disabled"])
        self.status.config(text="Checking the library...")

        def done(report):
            self.health_btn.state(["!disabled"])
            self.status.config(text=health.summary(report))
            self.health_texts = {f: health_text(ps) for f, ps in report.items()}
            for r in self.all_rows:
                r["health"] = self.health_texts.get(r["id"], "")
            if sync_damage(entries, report):
                self.rescan(quiet=True)       # damaged files now count as missing
            self._health_dialog = HealthDialog(self, report)

        def failed(err):
            self.health_btn.state(["!disabled"])
            self.status.config(text=f"Health check failed: {err}")
        self.app.run_bg(lambda report: health.check_library(entries, lambda i, n: report(
            f"Checking the library: {i} of {n}")), done, failed,
            progress=lambda t: self.status.config(text=t))

    def fill_res(self, entries):
        """Measure the videos not measured yet (library.fill_res) in the
        background, after the list is shown; the Resolution column fills in.
        The rows are rebuilt from their own entries when it ends (a newer
        scan's rows simply show what they have)."""
        if not any(e.res_pending for e in entries) or getattr(self, "_res_busy", False):
            return
        self._res_busy = True

        def done(_got):
            self._res_busy = False
            self.all_rows = [to_row(r["entry"], self.health_texts) for r in self.all_rows]
            self.refilter()
            self.status.config(text="")

        def failed(err):
            self._res_busy = False
            self.status.config(text=f"Couldn't measure every video: {err}")
        self.app.run_bg(
            lambda report: library.fill_res(entries, lambda i, n: report(
                f"Measuring the videos: {i} of {n}") if i % 10 == 0 or i == n else None),
            done, failed, progress=lambda t: self.status.config(text=t))

    def refresh_folder(self, old, new=None):
        """Re-read one song folder (after a rename, cover, delete)."""
        new = new or old

        def read(report):          # opens the chart and the mp3's tags: off the Tk thread
            if not os.path.isdir(new):
                return None
            e = library.read_song(new)
            library.fill_res([e])
            return e

        def done(entry):
            self.all_rows = [r for r in self.all_rows if r["id"] not in (old, new)]
            if entry is not None:
                self.all_rows.append(to_row(entry, self.health_texts))
            self.refilter()
            if entry is not None:
                self.table.select(new)
        self.app.run_bg(read, done)

    def _show_clear(self):
        """The X button shows only while there is something to clear."""
        if self.query.get():
            if not self.clear_btn.winfo_ismapped():
                self.clear_btn.pack(side="left", padx=(4, 0))
        else:
            self.clear_btn.pack_forget()

    def clear_filter(self):
        self.query.set("")
        self.refilter()
        self.search.focus_set()

    def _refilter_soon(self):
        if self._after:
            self.root.after_cancel(self._after)
        self._after = self.root.after(120, self.refilter)

    def refilter(self):
        self._after = None
        f = make_filter(self.query.get())
        rows = [r for r in self.all_rows if matches(r, f, self.show.get())]
        self.table.set_rows(rows)
        n, total = len(rows), len(self.all_rows)
        self.count.config(text=f"{total} songs" if n == total else f"{n} of {total} songs")
        self.update_buttons()

    # --------------------------------------------------------- actions ---
    def chosen(self):
        """SongEntry of every selected song: the ticked rows (also those hidden
        by the filter), else the highlighted one."""
        ids = self.table.checked
        if ids:
            return [r["entry"] for r in self.all_rows if r["id"] in ids]
        row = self.table.selected_row()
        return [row["entry"]] if row else []

    checked = chosen                         # older name

    def entry(self):
        """The one selected song, or None (nothing or several selected)."""
        es = self.chosen()
        return es[0] if len(es) == 1 else None

    def busy(self, e, folders=None):
        """Is the song queued or being generated/repaired right now?  Then its
        files must not be written to from here.  folders: app.busy_folders(),
        when the caller asks about many songs (built once, not per song)."""
        if folders is None:
            folders = self.busy_folders()
        return os.path.normcase(os.path.abspath(e.folder)) in folders

    def busy_folders(self):
        return getattr(self.app, "busy_folders", lambda: set())()

    def _free(self, entries, what):
        """entries minus the busy ones (said in the status line)."""
        busy = self.busy_folders()
        free = [e for e in entries if not self.busy(e, busy)]
        self._left_out = len(entries) - len(free)
        if len(free) < len(entries):
            self.status.config(text=f"{len(entries) - len(free)} song(s) left out of {what}: "
                               "queued or being generated right now.")
        return free

    def _ok(self, need, es):
        if not es:
            return False
        e = es[0]
        if need in ("write", "mp3"):
            busy = self.busy_folders()
            return any((need == "write" or x.mp3) and not self.busy(x, busy) for x in es)
        return {"row": True, "chart": bool(e.chart), "playable": bool(e.chart and e.mp3)}[need]

    def update_buttons(self):
        live = {r["id"] for r in self.all_rows}
        self.table.checked &= live
        es = self.chosen()
        n = len(es)
        self.ticked.config(text=f"{n} selected" if n != 1 else "1 selected")
        for text, _cmd, many, need in self.actions:
            if text in self.buttons:
                ok = (n == 1 if many == "1" else n >= 1) and self._ok(need, es)
                self.buttons[text].state(["!disabled"] if ok else ["disabled"])

    def popup(self, event, row):
        if row["id"] not in self.table.checked:
            self.table.checked = {row["id"]}
            self.table.redraw()
            self.update_buttons()
        m = self.menu
        m.delete(0, "end")
        m.add_command(label="Select All", accelerator="Ctrl+A",
                      command=self.table.select_all)
        m.add_separator()
        keys = {"Load in Generator": "Enter", "Delete...": "Del"}
        for text, cmd, _many, _need in self.actions:
            if text is None:
                m.add_separator()
            else:
                m.add_command(label=text, command=cmd, accelerator=keys.get(text, ""),
                              state="disabled" if
                              self.buttons[text].instate(["disabled"]) else "normal")
        try:
            m.tk_popup(event.x_root, event.y_root)
        finally:
            m.grab_release()

    # one button for one or many songs
    def generate_any(self):
        return self.generate() if len(self.chosen()) == 1 else self.generate_checked()

    def cover_any(self):
        return self.find_cover() if len(self.chosen()) == 1 else self.find_missing_covers()

    def year_genre_any(self):
        return self.year_genre() if len(self.chosen()) == 1 else self.fill_missing_info()

    def repair_any(self):
        return self.repair() if len(self.chosen()) == 1 else self.repair_checked()

    def delete_any(self):
        return self.delete() if len(self.chosen()) == 1 else self.delete_checked()

    def load(self):
        e = self.entry()
        if e:
            self.app.load_in_editor(e)

    def preview(self):
        e = self.entry()
        if e and e.chart:
            self.app.song_preview(e.chart)

    def open_folder(self):
        e = self.entry()
        if e:
            try:
                library.open_folder(e.folder)
            except Exception as err:
                self.status.config(text=f"Couldn't open the folder: {err}")

    def generate(self):
        from tkinter import messagebox
        e = self.entry()
        if not e or not e.mp3:
            return
        if self.busy(e):
            self.status.config(text=f"{e.name} is queued or being generated; "
                               "wait until it has finished.")
            return
        msg = f"Generate a new UltraStar file for\n\n{e.name}\n\nwith the settings on the " \
              "UltraStar Generator tab?"
        if self.app.editor_running() or self.app.downloads_running():
            msg += "\n\nA song is being worked on now; this one joins the Generator queue."
        if e.chart:
            msg += (f"\n\nThis REPLACES the existing chart {os.path.basename(e.chart)}"
                    " (a dated copy goes to Backups...).")
        if not messagebox.askyesno("Generate UltraStar File", msg, icon="warning",
                                   default="no", parent=self.root):
            return
        self.app.run_bg(lambda report: keep_original(e.chart),
                        lambda _bak: self.app.generate(e),
                        lambda err: self.status.config(
                            text=f"Not queued: couldn't copy the chart ({err})"))

    def rename(self):
        from tkinter import messagebox
        e = self.entry()
        if not e:
            return
        if self.busy(e):
            self.status.config(text=f"{e.name} is queued or being generated; "
                               "wait until it has finished.")
            return
        got = ask_artist_title(self.root, "Rename Song", e.artist, e.title)
        if not got:
            return
        artist, title = got
        new = library.song_name(artist, title)
        if new == e.name and (artist, title) == (e.artist, e.title):
            return
        if not messagebox.askyesno(
                "Rename Song", f"Rename\n\n{e.name}\n\nto\n\n{new}\n\nThis renames the folder "
                "and its files, and updates the Artist/Title and file names inside every "
                "chart and the MP3's own tags.", icon="warning",
                default="no", parent=self.root):
            return
        problems = []

        def done(dst):
            self.status.config(text=f"Renamed to {new}" +
                               (f" ({problems[0]})" if problems else ""))
            self.refresh_folder(e.folder, dst)

        def failed(err):
            self.status.config(text="")
            messagebox.showerror("Rename Song", f"Couldn't rename: {err}", parent=self.root)
        self.status.config(text=f"Renaming {e.name}...")
        self.app.run_bg(lambda report: library.rename_song(e.folder, artist, title, problems),
                        done, failed)

    def backups(self):
        e = self.entry()
        if e and e.chart:
            self._backup_dialog = BackupDialog(self.app, e,
                                               lambda: self.refresh_folder(e.folder),
                                               busy=self.busy(e))

    def confirm_no_bin(self, title, folders):
        """Before sending folders to the bin: on a drive with no Recycle Bin
        (USB stick, network drive) they would be deleted for good, so ask.
        -> permanent_ok for send_to_trash (False: the bin is there), or None
        when the user said no."""
        from tkinter import messagebox
        drives = sorted({os.path.splitdrive(os.path.abspath(f))[0] for f in folders})
        nobin = [d for d in drives if not library.has_recycle_bin(d + os.sep)]
        if not nobin:
            return False
        if messagebox.askyesno(
                title, f"{', '.join(nobin)} has no Recycle Bin: the files would be deleted "
                "for good, with no way to get them back.\n\nDelete them permanently?",
                icon="warning", default="no", parent=self.root):
            return True
        return None

    def delete(self):
        from tkinter import messagebox
        e = self.entry()
        if not e:
            return
        if self.busy(e):
            self.status.config(text=f"{e.name} is queued or being generated; "
                               "wait until it has finished.")
            return
        try:
            n = len(os.listdir(e.folder))
        except OSError:
            n = 0
        if not messagebox.askyesno(
                "Delete Song", f"Send the folder\n\n{e.name}\n\nand its {n} file(s) to the "
                "Recycle Bin?", icon="warning", default="no", parent=self.root):
            return
        permanent = self.confirm_no_bin("Delete Song", [e.folder])
        if permanent is None:
            return
        def done(_):
            self.status.config(text=f"{e.name} " + ("deleted" if permanent else
                                                    "moved to the Recycle Bin"))
            # a later song in a folder of the same name starts with no issue
            library.clear_issue(e.folder)
            self.refresh_folder(e.folder)

        def failed(err):
            self.status.config(text="")
            messagebox.showerror("Delete Song", str(err), parent=self.root)
        self.status.config(text=f"Deleting {e.name}...")
        self.app.run_bg(lambda report: trash(e.folder, permanent), done, failed)

    def replace_video(self):
        """Pick another YouTube video for the song (a found one or a pasted
        link): Song Downloads fetches it, keeps the music and chart, and sets
        #VIDEOGAP so the new video fits the music."""
        e = self.entry()
        if e and not self.busy(e):
            ReplaceVideoDialog(self.app, e, lambda text: self.status.config(text=text))

    def find_cover(self):
        e = self.entry()
        if e and not self.busy(e):
            CoverDialog(self.app, e, lambda: self.refresh_folder(e.folder))

    def year_genre(self):
        """Look the song's year and genre up online, then let the user check
        or edit them before anything is written."""
        from .sources import songinfo
        e = self.entry()
        if not e or self.busy(e):
            return
        self.status.config(text=f"Looking up year and genre for {e.name}...")
        notes = []

        def done(info):
            self.status.config(text="")
            found = info["year"] or info["genre"]
            note = (f"Found online ({info['source']}). Check them, then Save."
                    if found else "Nothing found online" +
                    (f": {notes[0].strip()}" if notes else "") + ". You can type them in.")
            got = ask_fields(self.root, f"Year/Genre: {e.name}",
                             [("Year", info["year"] or e.year), ("Genre", info["genre"] or e.genre)],
                             note)
            if not got or (got[0] == e.year and got[1] == e.genre):
                return
            try:
                library.set_year_genre(e, *got)
            except Exception as err:
                self.status.config(text=f"Couldn't save: {err}")
                return
            self.status.config(text=f"Saved year/genre for {e.name}")
            self.refresh_folder(e.folder)

        def failed(err):
            self.status.config(text=f"Lookup failed: {err}")
        self.app.run_bg(lambda report: songinfo.lookup(e.artist, e.title, notes.append),
                        done, failed)

    def fill_missing_info(self):
        """Year/Genre for several songs: look every one up online again (also
        the ones that have both), then show what would change in a review list
        (YearGenreDialog) before anything is written."""
        todo = [e for e in self._free(self.checked(), "Year/Genre") if e.chart or e.mp3]
        if not todo:
            self.status.config(text="None of the ticked songs has an UltraStar file or "
                                    "music to store a year and genre in.")
            return None
        self._year_dialog = YearGenreDialog(self, todo)
        return self._year_dialog

    def accuracy_report(self):
        """Admin: compare every hand-edited chart with the copy the generator
        made (feedback.py) and write feedback/latest.md + latest.json."""
        from tkinter import messagebox

        from . import feedback
        root_dir = self.app.library()
        folders = [e.folder for e in self.checked()]
        if not root_dir or not folders:
            return
        self.report_btn.state(["disabled"])
        self.status.config(text="Comparing edited charts with the generated ones...")

        def done(result):
            md, rep = result
            self.report_btn.state(["!disabled"])
            self.status.config(text=feedback.one_line(rep))
            if messagebox.askyesno(
                    "Accuracy Report", f"{feedback.one_line(rep)}.\n\nThe report is in\n{md}"
                    "\n\nOpen the report folder?", parent=self.root):
                try:
                    library.open_folder(os.path.dirname(md))
                except Exception as err:
                    self.status.config(text=f"Couldn't open the folder: {err}")

        def failed(err):
            self.report_btn.state(["!disabled"])
            self.status.config(text=f"Accuracy report failed: {err}")
        self.app.run_bg(lambda report: feedback.write_report(root_dir, folders=folders),
                        done, failed)

    def generate_checked(self):
        """Generate charts for the ticked songs, one after another, with the
        UltraStar Generator tab's settings.  The disk work (a blank-mp3 check
        per song, the one-off <chart>.bak copies) runs off the Tk thread; the
        songs join the queue when it is done."""
        from tkinter import messagebox

        from .health import looks_blank
        todo = [e for e in self._free(self.checked(), "Generate")
                if e.mp3 and "mp3" not in library.issue_kinds(e.issue)]
        if not todo:
            self.status.config(text="None of the ticked songs has music to generate from.")
            return
        have = [e for e in todo if e.chart]
        msg = (f"Generate new UltraStar files for {len(todo)} ticked song(s), one after "
               "another, with the settings on the UltraStar Generator tab?\n\nThey join "
               "the queue on the UltraStar Generator tab.")
        if have:
            msg += (f"\n\n{len(have)} of them already have one; it will be REPLACED (a dated "
                    "copy of each goes to Backups...).")
        if not messagebox.askyesno("Generate UltraStar Files", msg, icon="warning",
                                   default="no", parent=self.root):
            return

        def work(report):
            ok, blank, failed = [], [], []
            for i, e in enumerate(todo, 1):
                report(f"Checking the music: {i} of {len(todo)} {e.name}")
                # a blank (damaged) mp3 would only stop its run: leave it out, for Repair
                if looks_blank(e.mp3):
                    blank.append(e)
                    continue
                try:
                    keep_original(e.chart)
                except OSError as err:
                    failed.append(f"{e.name}: couldn't copy the chart ({err})")
                    continue
                ok.append(e)
            return ok, blank, failed

        def done(got):
            ok, blank, failed = got
            for e in blank:
                library.set_issue(e.folder, library.disk_damage_issue(
                    ["mp3"] + [k for k in library.issue_kinds(e.issue) if k != "mp3"]))
            queued = sum(self.app.generate(e) is not False for e in ok)
            self.status.config(text=f"Added {queued} song(s) to the UltraStar Generator queue")
            if blank:
                self.rescan(quiet=True)
                messagebox.showwarning(
                    "Generate UltraStar Files",
                    f"{len(blank)} of the ticked songs have a damaged mp3 (most of the file "
                    "is blank on disk) and were left out:\n\n"
                    + "\n".join(e.name for e in blank[:10])
                    + (f"\n... and {len(blank) - 10} more" if len(blank) > 10 else "")
                    + "\n\nShow 'Needs repair' and Repair them to download the music again "
                    "(Health Check finds every damaged file in the library).", parent=self.root)
            if failed:
                messagebox.showerror("Generate UltraStar Files", "Left out:\n\n"
                                     + "\n".join(failed[:12]), parent=self.root)

        self.app.run_bg(work, done,
                        lambda err: self.status.config(text=f"Generate failed: {err}"),
                        progress=lambda t: self.status.config(text=t))

    def generation_finished(self, kind):
        """Called by the Generator tab when a run ends ("done", "error", "stopped")."""
        if kind == "error":
            self.rescan(quiet=True)             # a damaged mp3 now shows as an issue

    # ---------------------------------------------------------- repair ---
    def repair(self):
        e = self.entry()
        if e and not self.busy(e):
            self._repair([e], force=True)

    def repair_checked(self):
        todo = [e for e in self._free(self.checked(), "Repair") if needs_repair(e)]
        if not todo:
            self.status.config(text="None of the ticked songs is missing its video or music "
                               "or has a known issue. (Right-click a song > Repair to "
                               "download it again anyway.)")
            return
        self._repair(todo)

    def _repair(self, todo, force=False):
        """Queue the songs on the Song Downloads tab to fetch their video and/or
        music again (the YouTube video found for the song)."""
        from tkinter import messagebox
        jobs = []
        for e in todo:
            need = needs_repair(e) or (["video", "mp3"] if force else [])
            if need:
                jobs.append((e, need))
        if not jobs:
            return
        what = {"video": "video", "mp3": "music"}
        lines = "\n".join(f"{e.name}: {' and '.join(what[n] for n in need)}"
                          + (f"  ({e.issue})" if e.issue else "") for e, need in jobs[:12])
        if len(jobs) > 12:
            lines += f"\n... and {len(jobs) - 12} more"
        nothing_wrong = force and len(todo) == 1 and not needs_repair(todo[0])
        msg = ("Nothing is missing for this song. Download its video and music again "
               "anyway?\n\n" if nothing_wrong else "") + \
            f"Download again from YouTube:\n\n{lines}\n\nReplaced files go to the Recycle " \
            "Bin. With 'Generate UltraStar File after downloading' ticked on the Song " \
            "Downloads tab, songs that get new music are charted again (old chart kept " \
            "in Backups...)."
        if not messagebox.askyesno("Repair Songs", msg, icon="warning", default="no",
                                   parent=self.root):
            return
        added = sum(bool(self.app.queue_repair(e, need)) for e, need in jobs)
        self.status.config(text=f"Added {added} repair(s) to the Song Downloads queue; "
                           "press Start there.")

    def better_videos(self, entries=None):
        """Look on YouTube for a better video (as good a match, taller picture)
        for the selected songs (videocheck.py); the results window queues the
        ones you pick.  Songs without a video are left to Repair."""
        from tkinter import messagebox
        es = self._free(entries if entries is not None else self.chosen(),
                        "Find Better Videos")
        todo = [e for e in es if e.video]
        if not todo:
            self.status.config(text="None of these songs has a video to improve on "
                               "(Repair downloads a missing one).")
            return None
        if len(todo) > 50 and not messagebox.askyesno(
                "Find Better Videos", f"Search YouTube for {len(todo)} songs? That takes a "
                "while (about 2-5 s a song; Stop ends it early).", parent=self.root):
            return None
        self._better_dialog = BetterVideoDialog(self, todo, no_video=len(es) - len(todo))
        return self._better_dialog

    def delete_checked(self):
        from tkinter import messagebox
        todo = self._free(self.checked(), "Delete")
        if not todo:
            return
        names = "\n".join(e.name for e in todo[:12])
        if len(todo) > 12:
            names += f"\n... and {len(todo) - 12} more"
        if not messagebox.askyesno(
                "Delete Songs", f"Send these {len(todo)} song folder(s) and all their files to "
                f"the Recycle Bin?\n\n{names}", icon="warning", default="no",
                parent=self.root):
            return
        permanent = self.confirm_no_bin("Delete Songs", [e.folder for e in todo])
        if permanent is None:
            return
        left_out = getattr(self, "_left_out", 0)

        def work(report):
            failed, gone = [], set()
            for i, e in enumerate(todo, 1):
                report(f"Deleting {i} of {len(todo)}: {e.name}")
                try:
                    trash(e.folder, permanent)
                except Exception as err:      # noqa: BLE001 - listed at the end
                    failed.append(f"{e.name}: {err}")
                if not os.path.exists(e.folder):
                    gone.add(e.folder)
            return failed, gone

        def done(got):
            failed, gone = got
            self.table.checked -= gone
            for folder in gone:              # their known issues go with them
                library.clear_issue(folder)
            self.status.config(text=f"{'Deleted' if permanent else 'Moved'} "
                               f"{len(todo) - len(failed)} song(s)"
                               + ("" if permanent else " to the Recycle Bin") +
                               (f"; {len(failed)} failed" if failed else "") +
                               (f"; {left_out} queued song(s) left out" if left_out else ""))
            if failed:
                messagebox.showerror("Delete Songs", "\n".join(failed[:20]), parent=self.root)
            self.rescan(quiet=True)
        self.app.run_bg(work, done, lambda err: self.status.config(text=f"Delete failed: {err}"),
                        progress=lambda t: self.status.config(text=t))

    def find_missing_covers(self):
        from tkinter import messagebox
        todo = [e for e in self._free(self.checked(), "Find Covers")
                if not e.cover or "cover" in library.issue_kinds(e.issue)]
        if not todo:
            self.status.config(text="Every ticked song already has a cover.")
            return
        if not messagebox.askyesno(
                "Find Covers", f"{len(todo)} of the ticked songs have no cover.\n\nSearch the "
                "internet and save the best match for each?", parent=self.root):
            return
        self.find_covers(todo)

    def find_covers(self, todo):
        """Search the internet for each song's cover and save the best match
        (no question asked: Find Covers and the Health Check's Queue Fixes
        ask first).  Off the Tk thread; one song's failure doesn't stop the rest."""
        from .sources import cover
        self.covers_btn.state(["disabled"])

        def work(report):
            found, failed = 0, []
            for i, e in enumerate(todo, 1):
                report(f"Covers: {i}/{len(todo)} {e.name}")
                dst = os.path.join(e.folder, e.name + ".jpg")
                try:          # one song's failure doesn't stop the rest
                    got, _how = cover.auto_cover(e.artist, e.title, dst)
                    if got and e.chart:
                        library.set_header_tag(e.chart, "COVER", os.path.basename(dst))
                except Exception as err:       # noqa: BLE001 - listed at the end
                    failed.append(f"{e.name}: {err}")
                    continue
                found += bool(got)
            return found, failed

        def done(got):
            found, failed = got
            self.covers_btn.state(["!disabled"])
            self.status.config(text=f"Saved {found} of {len(todo)} covers"
                               + (f"; {len(failed)} failed" if failed else ""))
            self.rescan(quiet=True)
            show_failures("Find Covers", failed, self.root)

        def failed(err):
            self.covers_btn.state(["!disabled"])
            self.status.config(text=f"Cover search failed: {err}")
            self.rescan(quiet=True)
        self.app.run_bg(work, done, failed, progress=lambda t: self.status.config(text=t))


def year_genre_changes(e, info):
    """What a lookup would change for a song: {"YEAR": new, "GENRE": new}
    (only values found online that differ from what the song has)."""
    out = {}
    for key, have in (("year", e.year), ("genre", e.genre)):
        new = (info.get(key) or "").strip()
        if new and new != (have or "").strip():
            out[key.upper()] = new
    return out


class YearGenreDialog:
    """Inventory > Year/Genre with several songs: each one is looked up online
    (in the background; Stop ends it), and every song where the year or the
    genre found differs from what it has gets a row, ticked.  Untick the ones
    you set by hand on purpose, then Save Ticked writes the rest
    (library.set_year_genre: backed up, written in one step).  Songs where
    nothing was found are left alone."""

    def __init__(self, tab, entries):
        import threading
        import tkinter as tk
        from tkinter import ttk

        from . import theme
        self.tab, self.app, self.entries = tab, tab.app, entries
        self.rows, self._next = {}, 0
        self.failed, self.nothing, self.done_n = [], 0, 0
        self.stop_event, self.running, self.saving = threading.Event(), True, False
        self.win = win = tk.Toplevel(tab.root)
        win.title("Year/Genre")
        win.transient(tab.root)
        win.geometry("860x460")
        theme.dark_title_bar(win, theme.mode() == "dark")
        f = ttk.Frame(win, padding=14)
        f.pack(fill="both", expand=True)
        ttk.Label(f, wraplength=800, justify="left", text=(
            "Each song is looked up online again. Songs where the year or genre found is "
            "different are listed, ticked: untick any you set yourself on purpose, then press "
            "Save Ticked. Nothing is written before that.")).pack(fill="x")
        box = ttk.Frame(f)
        box.pack(fill="both", expand=True, pady=10)
        cols = (("song", "Song", 300), ("year", "Year (now \u2192 found)", 170),
                ("genre", "Genre (now \u2192 found)", 260))
        self.tree = ttk.Treeview(box, columns=[c[0] for c in cols], show="headings",
                                 selectmode="extended")
        for key, title, w in cols:
            self.tree.heading(key, text=title)
            self.tree.column(key, width=w, stretch=True)
        sb = ttk.Scrollbar(box, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.tree.pack(side="left", fill="both", expand=True)
        from .widgets import TreeSorter, list_keys
        list_keys(self.tree, on_change=self._buttons)
        self.tree.bind("<<TreeviewSelect>>", lambda ev: self._buttons())
        self.sorter = TreeSorter(self.tree)
        bottom = ttk.Frame(f)
        bottom.pack(fill="x")
        self.status = ttk.Label(bottom, text="", style="Status.TLabel")
        self.status.pack(side="left")
        ttk.Button(bottom, text="Close", command=self.close).pack(side="right")
        self.save_btn = ttk.Button(bottom, text="Save Ticked", style="Accent.TButton",
                                   command=self.save)
        self.save_btn.pack(side="right", padx=(0, 8))
        self.stop_btn = ttk.Button(bottom, text="Stop", command=self.stop)
        self.stop_btn.pack(side="right", padx=(0, 8))
        win.bind("<Escape>", lambda ev: self.close())
        win.protocol("WM_DELETE_WINDOW", self.close)
        self._buttons()
        self.start()

    def _alive(self):
        try:
            return bool(self.win.winfo_exists())
        except Exception:
            return False

    def start(self):
        from .sources import songinfo

        def work(report):
            for e in self.entries:
                if self.stop_event.is_set():
                    break
                try:            # one song's failure doesn't stop the rest
                    report((e, songinfo.lookup(e.artist, e.title), None))
                except Exception as err:      # noqa: BLE001 - listed at the end
                    report((e, None, err))
            return None
        self.status.config(text=f"Looking up: 0 of {len(self.entries)}")
        self.app.run_bg(work, self._finished, self._failed, progress=self._got)

    @staticmethod
    def _pair(now, new):
        if not new:
            return now or ""
        return f"{now or '-'} \u2192 {new}"

    def _got(self, item):
        if not self._alive():
            return
        e, info, err = item
        self.done_n += 1
        if err is not None:
            self.failed.append(f"{e.name}: {err}")
        else:
            change = year_genre_changes(e, info)
            if not (info.get("year") or info.get("genre")):
                self.nothing += 1
            if change:
                iid = str(self._next)
                self._next += 1
                self.rows[iid] = (e, change)
                self.tree.insert("", "end", iid=iid, values=(
                    e.name, self._pair(e.year, change.get("YEAR")),
                    self._pair(e.genre, change.get("GENRE"))))
                self.tree.selection_add(iid)        # ticked unless unticked
                self.sorter.apply()
        self.status.config(text=f"Looking up: {self.done_n} of {len(self.entries)}, "
                           f"{len(self.rows)} with changes")
        self._buttons()

    def _summary(self):
        stopped = self.stop_event.is_set() and self.done_n < len(self.entries)
        return ((f"Stopped after {self.done_n} of {len(self.entries)}" if stopped
                 else f"Looked up {self.done_n} song(s)")
                + f": {len(self.rows)} with changes"
                + (f", {self.nothing} not found" if self.nothing else "")
                + (f", {len(self.failed)} failed" if self.failed else ""))

    def _finished(self, _result):
        self.running = False
        if not self._alive():
            return
        self.status.config(text=self._summary())
        self._buttons()
        show_failures("Year/Genre", self.failed, self.win)

    def _failed(self, err):
        self.running = False
        if self._alive():
            self.status.config(text=f"Lookup failed: {err}")
            self._buttons()

    def chosen(self):
        return [i for i in self.tree.selection() if i in self.rows]

    def _buttons(self):
        n = len(self.chosen())
        self.save_btn.configure(text=f"Save Ticked ({n})" if n else "Save Ticked")
        self.save_btn.state(["!disabled"] if n and not self.saving else ["disabled"])
        self.stop_btn.state(["!disabled"] if self.running and not self.stop_event.is_set()
                            else ["disabled"])

    def stop(self):
        self.stop_event.set()
        if self._alive():
            self.status.config(text="Stopping after this song...")
            self._buttons()

    def close(self):
        self.stop_event.set()
        self.win.destroy()

    def save(self):
        ids = self.chosen()
        if not ids or self.saving:
            return
        busy = self.tab.busy_folders()
        todo = [(i, *self.rows[i]) for i in ids if not self.tab.busy(self.rows[i][0], busy)]
        self.saving = True
        self._buttons()

        def work(report):
            saved, failed = [], []
            for n, (iid, e, change) in enumerate(todo, 1):
                report(f"Saving {n} of {len(todo)}: {e.name}")
                try:
                    library.set_year_genre(e, change.get("YEAR", ""), change.get("GENRE", ""))
                    saved.append(iid)
                except Exception as err:       # noqa: BLE001 - listed at the end
                    failed.append(f"{e.name}: {err}")
            return saved, failed

        def done(got):
            saved, failed = got
            self.saving = False
            self.tab.rescan(quiet=True)
            if not self._alive():
                return
            for iid in saved:
                self.tree.delete(iid)
                self.rows.pop(iid, None)
            left = len(ids) - len(todo)
            self.status.config(text=f"Saved year/genre for {len(saved)} song(s)"
                               + (f"; {len(failed)} failed" if failed else "")
                               + (f"; {left} busy song(s) left out" if left else ""))
            self._buttons()
            show_failures("Year/Genre", failed, self.win)

        def broke(err):
            self.saving = False
            if self._alive():
                self.status.config(text=f"Saving failed: {err}")
                self._buttons()
        self.app.run_bg(work, done, broke,
                        progress=lambda t: self._alive() and self.status.config(text=t))


def show_failures(title, failed, parent):
    """The songs a batch action couldn't do, listed once at the end."""
    if not failed:
        return
    from tkinter import messagebox
    more = f"\n... and {len(failed) - 15} more" if len(failed) > 15 else ""
    messagebox.showerror(title, f"{len(failed)} song(s) couldn't be done:\n\n"
                         + "\n".join(failed[:15]) + more, parent=parent)


def trash(path, permanent=False):
    """library.send_to_trash, with permanent_ok only when the user agreed."""
    if permanent:
        library.send_to_trash(path, permanent_ok=True)
    else:
        library.send_to_trash(path)


def ask_fields(root, heading, fields, note=""):
    """Small modal dialog with labelled entries -> [values] or None."""
    import tkinter as tk
    from tkinter import ttk

    from . import theme
    win = tk.Toplevel(root)
    win.title(heading)
    win.transient(root)
    win.resizable(False, False)
    theme.dark_title_bar(win, theme.mode() == "dark")
    f = ttk.Frame(win, padding=16)
    f.pack(fill="both", expand=True)
    vars_, result = [], {}
    if note:
        ttk.Label(f, text=note, style="Sub.TLabel", wraplength=380, justify="left").grid(
            row=0, column=0, columnspan=2, sticky="w", pady=(0, 8))
    for r, (label, value) in enumerate(fields, 1):
        var = tk.StringVar(value=value)
        vars_.append(var)
        ttk.Label(f, text=label).grid(row=r, column=0, sticky="w", padx=(0, 10), pady=4)
        ent = ttk.Entry(f, textvariable=var, width=42)
        ent.grid(row=r, column=1, pady=4)
        if r == 1:
            ent.focus_set()

    def ok(*_):
        result["v"] = [v.get().strip() for v in vars_]
        win.destroy()
    bf = ttk.Frame(f)
    bf.grid(row=len(fields) + 1, column=0, columnspan=2, sticky="e", pady=(12, 0))
    ttk.Button(bf, text="Save", style="Accent.TButton", command=ok).pack(side="left", padx=(0, 8))
    ttk.Button(bf, text="Cancel", command=win.destroy).pack(side="left")
    win.bind("<Return>", ok)
    win.bind("<Escape>", lambda e: win.destroy())
    win.grab_set()
    root.wait_window(win)
    return result.get("v")


def ask_artist_title(root, heading, artist="", title=""):
    """Small modal dialog -> (artist, title) or None."""
    import tkinter as tk
    from tkinter import ttk

    from . import theme
    win = tk.Toplevel(root)
    win.title(heading)
    win.transient(root)
    win.resizable(False, False)
    theme.dark_title_bar(win, theme.mode() == "dark")
    f = ttk.Frame(win, padding=16)
    f.pack(fill="both", expand=True)
    a, t = tk.StringVar(value=artist), tk.StringVar(value=title)
    result = {}
    for r, (label, var) in enumerate((("Artist", a), ("Title", t))):
        ttk.Label(f, text=label).grid(row=r, column=0, sticky="w", padx=(0, 10), pady=4)
        ent = ttk.Entry(f, textvariable=var, width=42)
        ent.grid(row=r, column=1, pady=4)
        if r == 0:
            ent.focus_set()

    def ok(*_):
        if a.get().strip() and t.get().strip():
            result["v"] = (a.get().strip(), t.get().strip())
            win.destroy()
    bf = ttk.Frame(f)
    bf.grid(row=2, column=0, columnspan=2, sticky="e", pady=(12, 0))
    ttk.Button(bf, text="OK", style="Accent.TButton", command=ok).pack(side="left", padx=(0, 8))
    ttk.Button(bf, text="Cancel", command=win.destroy).pack(side="left")
    win.bind("<Return>", ok)
    win.bind("<Escape>", lambda e: win.destroy())
    win.grab_set()
    root.wait_window(win)
    return result.get("v")


def watch(app, entry, url, report):
    """Watch a candidate video for a song: with the song's UltraStar file and
    music when it has them (player.watch_with_chart: streamed, no download),
    else - or when streaming fails - the downloading Watch window."""
    from .videoplayer import show_video

    def plain():
        try:
            show_video(app, url, entry.name)
            report("")
        except Exception as e:                  # noqa: BLE001 - shown to the user
            report(f"Can't play the video: {e}")
    if entry.chart and entry.mp3:
        from .player import watch_with_chart
        watch_with_chart(app, url, entry.chart, label=url, report=report, fallback=plain)
    else:
        plain()


def video_url_ok(text):
    """A link Replace Video can use: an http(s) address (YouTube or any site
    yt-dlp knows)."""
    t = (text or "").strip()
    return t.startswith(("https://", "http://")) and " " not in t and len(t) > 10


class ReplaceVideoDialog:
    """Inventory > Replace Video...: choose the song's new video."""
    INTRO = ("Pick a video, or paste a link. It is downloaded on the Song Downloads tab; "
             "the song's music and UltraStar file stay as they are, #VIDEOGAP is set so "
             "the new video fits the music, and the old video goes to the Recycle Bin.")

    def __init__(self, app, entry, report=lambda text: None):
        import tkinter as tk
        from tkinter import ttk
        self.app, self.entry, self.report, self.cands = app, entry, report, []
        w = self.win = tk.Toplevel(app.root)
        w.title(f"Replace Video: {entry.name}")
        w.transient(app.root)
        f = ttk.Frame(w, padding=12)
        f.pack(fill="both", expand=True)
        ttk.Label(f, text=self.INTRO, wraplength=720, justify="left").pack(fill="x")
        cols = (("title", "Video", 340), ("channel", "Channel", 170),
                ("length", "Length", 60), ("why", "Why", 230))
        self.tree = ttk.Treeview(f, columns=[c[0] for c in cols], show="headings",
                                 selectmode="browse", height=8)
        for key, title, width in cols:
            self.tree.heading(key, text=title)
            self.tree.column(key, width=width, stretch=key in ("title", "why"))
        self.tree.pack(fill="both", expand=True, pady=(10, 0))
        from .widgets import list_keys
        list_keys(self.tree, on_activate=self.use)          # Enter / double-click
        self.tree.bind("<<TreeviewSelect>>", lambda e: self.link.set(""))
        row = ttk.Frame(f)
        row.pack(fill="x", pady=(8, 0))
        ttk.Label(row, text="Or paste a link:").pack(side="left")
        self.link = tk.StringVar()
        ttk.Entry(row, textvariable=self.link).pack(side="left", fill="x", expand=True,
                                                   padx=(8, 0))
        self.msg = ttk.Label(f, text="Looking for videos on YouTube...", style="Status.TLabel")
        self.msg.pack(fill="x", pady=(6, 0))
        b = ttk.Frame(f)
        b.pack(fill="x", pady=(10, 0))
        ttk.Button(b, text="Use This Video", style="Accent.TButton",
                   command=self.use).pack(side="left")
        ttk.Button(b, text="Watch", command=self.watch).pack(side="left", padx=(8, 0))
        ttk.Button(b, text="Cancel", command=w.destroy).pack(side="right")
        w.bind("<Escape>", lambda e: w.destroy())
        self.search()

    def search(self):
        from .sources import ytmatch
        e = self.entry

        def done(found):
            if not self.win.winfo_exists():
                return
            self.cands = found.get("candidates") or []
            for i, c in enumerate(self.cands):
                n = int(c.get("duration") or 0)
                self.tree.insert("", "end", iid=str(i), values=(
                    c.get("title", ""), c.get("channel", ""),
                    f"{n // 60}:{n % 60:02d}" if n else "",
                    "age-restricted: can't be downloaded" if c.get("age_restricted")
                    else c.get("why", "")), tags=("off",) if c.get("age_restricted") else ())
            self.tree.tag_configure("off", foreground="gray")
            self.msg.config(text="" if self.cands else
                            "No videos found: paste a link instead.")

        def failed(err):
            if self.win.winfo_exists():
                self.msg.config(text=f"YouTube search failed ({err}): paste a link instead.")
        self.app.run_bg(lambda report: ytmatch.find(e.artist, e.title), done, failed)

    def url(self):
        if self.link.get().strip():
            return self.link.get().strip()
        sel = self.tree.selection()
        return self.cands[int(sel[0])]["url"] if sel else ""

    def _restricted(self):
        sel = self.tree.selection()
        return bool(sel and not self.link.get().strip()
                    and self.cands[int(sel[0])].get("age_restricted"))

    def watch(self):
        url = self.url()
        if video_url_ok(url):
            if self._restricted():
                from .sources.video import AGE_RESTRICTED
                self.msg.config(text=AGE_RESTRICTED)
                return
            watch(self.app, self.entry, url, lambda t: self._say(t))

    def _say(self, text):
        if self.win.winfo_exists():
            self.msg.config(text=text)

    def use(self):
        url = self.url()
        if not video_url_ok(url):
            self.msg.config(text="Pick a video in the list, or paste a link that starts "
                                 "with https://")
            return
        if self._restricted():
            from .sources.video import AGE_RESTRICTED
            self.msg.config(text=AGE_RESTRICTED)
            return
        added = self.app.queue_repair(self.entry, ["video"], url)
        self.report(f"{self.entry.name}: the new video is queued on Song Downloads; press "
                    "Start there." if added else
                    f"{self.entry.name} is already waiting on the Song Downloads tab.")
        self.win.destroy()


class CoverDialog:
    """Search iTunes / MusicBrainz for a song's cover, show thumbnails,
    save the chosen one as '<Artist - Title>.jpg' (+ #COVER in the chart)."""
    THUMB = 150

    def __init__(self, app, entry, on_saved):
        import tkinter as tk
        from tkinter import ttk

        from . import theme
        self.app, self.e, self.on_saved = app, entry, on_saved
        self.tk = tk
        self.win = win = tk.Toplevel(app.root)
        win.title(f"Find Cover: {entry.name}")
        win.transient(app.root)
        win.geometry("720x520")
        theme.dark_title_bar(win, theme.mode() == "dark")
        f = ttk.Frame(win, padding=14)
        f.pack(fill="both", expand=True)
        top = ttk.Frame(f)
        top.pack(fill="x")
        self.artist, self.title = tk.StringVar(value=entry.artist), tk.StringVar(value=entry.title)
        ttk.Label(top, text="Artist").pack(side="left")
        ttk.Entry(top, textvariable=self.artist, width=22).pack(side="left", padx=(6, 12))
        ttk.Label(top, text="Title").pack(side="left")
        ttk.Entry(top, textvariable=self.title, width=26).pack(side="left", padx=(6, 12))
        self.search_btn = ttk.Button(top, text="Search", command=self.search)
        self.search_btn.pack(side="left")
        self.grid = ttk.Frame(f)
        self.grid.pack(fill="both", expand=True, pady=12)
        bottom = ttk.Frame(f)
        bottom.pack(fill="x")
        self.status = ttk.Label(bottom, text="", style="Status.TLabel")
        self.status.pack(side="left")
        ttk.Button(bottom, text="Close", command=win.destroy).pack(side="right")
        self.save_btn = ttk.Button(bottom, text="Save Cover", style="Accent.TButton",
                                   command=self.save, state="disabled")
        self.save_btn.pack(side="right", padx=(0, 8))
        self.cands, self.images, self.tiles, self.choice = [], [], [], None
        win.bind("<Return>", lambda e: self.search())
        self.search()

    def search(self):
        from .sources import cover
        artist, title = self.artist.get().strip(), self.title.get().strip()
        self.search_btn.state(["disabled"])
        self.status.config(text="Searching iTunes and MusicBrainz...")
        log = []

        def work(report):
            cands = cover.search_covers(artist, title, log.append)
            thumbs = []
            for c in cands:
                try:
                    thumbs.append(cover.fetch(c.thumb, timeout=10))
                except Exception:
                    thumbs.append(None)
            return [(c, t) for c, t in zip(cands, thumbs) if t]

        def done(found):
            if not self.win.winfo_exists():
                return
            self.search_btn.state(["!disabled"])
            self.show(found)
            self.status.config(text=f"{len(found)} picture(s) found. Click one, then "
                               "Save Cover." if found else
                               "Nothing found. " + (log[0].strip() if log else
                                                    "Try a shorter title."))

        def failed(err):
            if self.win.winfo_exists():
                self.search_btn.state(["!disabled"])
                self.status.config(text=f"Search failed: {err}")
        self.app.run_bg(work, done, failed)

    def show(self, found):
        from tkinter import ttk
        for w in self.grid.winfo_children():
            w.destroy()
        self.cands, self.images, self.tiles, self.choice = [], [], [], None
        self.save_btn.state(["disabled"])
        try:
            import io

            from PIL import Image, ImageTk
        except ImportError:
            Image = None
        for i, (c, data) in enumerate(found):
            img = None
            if Image is not None:
                try:
                    im = Image.open(io.BytesIO(data)).convert("RGB")
                    im.thumbnail((self.THUMB, self.THUMB))
                    img = ImageTk.PhotoImage(im, master=self.win)
                except Exception:
                    img = None
            self.images.append(img)
            tile = ttk.Button(self.grid, text=f"{c.label}\n{c.source}", image=img,
                              compound="top", command=lambda i=i: self.pick(i))
            tile.grid(row=i // 4, column=i % 4, padx=6, pady=6, sticky="n")
            self.tiles.append(tile)
            self.cands.append(c)

    def pick(self, i):
        self.choice = i
        for n, t in enumerate(self.tiles):
            t.configure(style="Accent.TButton" if n == i else "TButton")
        self.save_btn.state(["!disabled"])

    def save(self):
        from tkinter import messagebox

        from .sources import cover
        if self.choice is None:
            return
        e = self.e
        dst = os.path.join(e.folder, e.name + ".jpg")
        if os.path.exists(dst) and not messagebox.askyesno(
                "Replace Cover", f"Replace the existing {os.path.basename(dst)}?",
                icon="warning", default="no", parent=self.win):
            return
        c = self.cands[self.choice]
        self.status.config(text="Saving...")
        self.save_btn.state(["disabled"])

        def work(report):
            cover.save_cover(c.url, dst)
            if e.chart:
                library.set_header_tag(e.chart, "COVER", os.path.basename(dst))
            return dst

        def done(_):
            if self.win.winfo_exists():
                self.win.destroy()
            self.on_saved()

        def failed(err):
            if self.win.winfo_exists():
                self.save_btn.state(["!disabled"])
                self.status.config(text=f"Couldn't save: {err}")
        self.app.run_bg(work, done, failed)


def open_chart(app, chart, status=None):
    """Open a chart in the Chart Editor (the Generator tab's way when there is
    one).  -> the editor (ChartEditor) when it opened, else None."""
    try:
        if hasattr(app, "chart_editor"):
            return app.chart_editor(chart)
        from .preview import show_editor
        return show_editor(chart, master=app.root)
    except Exception as err:
        if status is not None:
            status.config(text=f"Couldn't open it: {err}")
        return None


VIEW_PREFIX = "usm_backup_"


def backup_view_copy(backup, chart, mp3, now=None):
    """A backup put in a new temp folder to look at in the editor, with #MP3
    (and #AUDIO) naming the song's own mp3 by its full path.  Earlier such
    folders more than a day old are removed.  -> (folder, chart copy path)."""
    import tempfile
    import time
    base = tempfile.gettempdir()
    now = time.time() if now is None else now
    try:
        for fn in os.listdir(base):
            p = os.path.join(base, fn)
            if fn.startswith(VIEW_PREFIX) and now - os.path.getmtime(p) > 86400:
                shutil.rmtree(p, ignore_errors=True)
    except OSError:
        pass
    d = tempfile.mkdtemp(prefix=VIEW_PREFIX)
    tmp = os.path.join(d, os.path.basename(chart))
    shutil.copyfile(backup, tmp)
    if mp3:
        full = os.path.abspath(mp3)

        def change(tags):
            tags["MP3"] = full
            if tags.get("AUDIO"):
                tags["AUDIO"] = full
            return tags
        data = library._header_changed(tmp, change)
        if data is not None:
            with open(tmp, "wb") as f:
                f.write(data)
    return d, tmp


class BackupDialog:
    """The dated copies of a song's chart (backups.py), newest first: open
    one in the Chart Editor to look at it, or restore it (the current chart
    is backed up first, so a restore can be undone too)."""

    def __init__(self, app, entry, on_restored, busy=False):
        import tkinter as tk
        from tkinter import ttk

        from . import backups, theme
        self.app, self.e, self.on_restored, self.busy = app, entry, on_restored, busy
        self.win = win = tk.Toplevel(app.root)
        win.title(f"Backups: {entry.name}")
        win.transient(app.root)
        win.geometry("600x380")
        theme.dark_title_bar(win, theme.mode() == "dark")
        f = ttk.Frame(win, padding=14)
        f.pack(fill="both", expand=True)
        self.items = backups.list_backups(entry.chart)
        orig = entry.chart + ".bak"
        if os.path.isfile(orig):
            self.items.append(dict(file=orig, time="", reason="the first original (.bak)"))
        ttk.Label(f, text=("Copies of the chart made before it was overwritten, newest "
                           "first." if self.items else
                           "No backups yet: one is made each time the chart is "
                           "overwritten (Generate, saving in the UltraStar File Editor, header changes)."),
                  style="Sub.TLabel", wraplength=560, justify="left").pack(anchor="w")
        self.tree = ttk.Treeview(f, columns=("when", "why"), show="headings", height=10,
                                 selectmode="browse")
        self.tree.heading("when", text="Saved")
        self.tree.heading("why", text="Made")
        self.tree.column("when", width=180, stretch=False)
        self.tree.column("why", width=360)
        from .widgets import align_headings
        align_headings(self.tree)
        self.tree.pack(fill="both", expand=True, pady=10)
        for i, it in enumerate(self.items):
            when = backups.describe(dict(it, reason="")) if it["time"] else ""
            self.tree.insert("", "end", iid=str(i), values=(when, it.get("reason", "")))
        self.tree.bind("<<TreeviewSelect>>", lambda ev: self._buttons())
        from .widgets import list_keys
        list_keys(self.tree, on_activate=self.view)         # Enter / double-click
        bottom = ttk.Frame(f)
        bottom.pack(fill="x")
        self.status = ttk.Label(bottom, text=("The song is queued or being generated: "
                                              "restore when it has finished." if busy else ""),
                                style="Status.TLabel")
        self.status.pack(side="left")
        ttk.Button(bottom, text="Close", command=win.destroy).pack(side="right")
        self.restore_btn = ttk.Button(bottom, text="Restore", style="Accent.TButton",
                                      command=self.restore, state="disabled")
        self.restore_btn.pack(side="right", padx=(0, 8))
        self.view_btn = ttk.Button(bottom, text="Open in UltraStar File Editor", command=self.view,
                                   state="disabled")
        self.view_btn.pack(side="right", padx=(0, 8))
        win.bind("<Escape>", lambda ev: win.destroy())

    def chosen(self):
        sel = self.tree.selection()
        return self.items[int(sel[0])] if sel else None

    def _buttons(self):
        it = self.chosen()
        self.view_btn.state(["!disabled"] if it else ["disabled"])
        self.restore_btn.state(["!disabled"] if it and not self.busy else ["disabled"])

    def view(self):
        """Opens a copy in a temporary folder, so a save in the editor can't
        overwrite the backup or the real chart.  Its #MP3 points at the song's
        own mp3 (full path: nothing big is copied), and the folder is removed
        when the editor closes (or, failing that, on a later view)."""
        it = self.chosen()
        if not it:
            return
        try:
            d, tmp = backup_view_copy(it["file"], self.e.chart, self.e.mp3)
        except OSError as err:
            self.status.config(text=f"Couldn't open it: {err}")
            return
        w = open_chart(self.app, tmp, self.status)
        win = getattr(w, "win", None)
        if win is None:
            return

        def gone(event):
            if event.widget is win:
                shutil.rmtree(d, ignore_errors=True)
        win.bind("<Destroy>", gone, add="+")

    def restore(self):
        from tkinter import messagebox

        from . import backups
        it = self.chosen()
        if not it or self.busy:
            return
        label = backups.describe(it) if it["time"] else it["reason"]
        if not messagebox.askyesno(
                "Restore Backup", f"Replace the chart of\n\n{self.e.name}\n\nwith the copy "
                f"from {label}?\n\nThe current chart is backed up first.",
                icon="warning", default="no", parent=self.win):
            return
        try:
            backups.restore(it["file"], self.e.chart)
        except OSError as err:
            self.status.config(text=f"Couldn't restore: {err}")
            return
        self.win.destroy()
        self.on_restored()




SEVERITY_RANK = {"error": 0, "warning": 1, "info": 2}
FIX_NOW = ("auto", "restore")                 # the Health Check's Fix button
FIX_QUEUED = ("repair", "cover", "generate")  # its Queue Fixes button


def queue_plan(problems, entries):
    """What Queue Fixes sends where: {"repair": [(entry, need)], "cover":
    [entry], "generate": [entry]}.  One repair per song (music and video
    merged), each song once per queue; a song whose music is downloaded again
    isn't generated as well (Song Downloads charts it again after a new mp3).
    entries: {folder: SongEntry}; problems of songs not in it are left out."""
    repair, cover, gen = {}, {}, {}
    for p in problems:
        e = entries.get(p.folder)
        if e is None:
            continue
        if p.kind == "repair":
            need = repair.setdefault(p.folder, (e, []))[1]
            need += [n for n in (p.need or ("mp3",)) if n not in need]
        elif p.kind == "cover":
            cover[p.folder] = e
        elif p.kind == "generate":
            gen[p.folder] = e
    for folder, (_e, need) in repair.items():
        if "mp3" in need:
            gen.pop(folder, None)
    order = ("video", "mp3")
    return {"repair": [(e, sorted(need, key=order.index)) for e, need in repair.values()],
            "cover": list(cover.values()), "generate": list(gen.values())}


class HealthDialog:
    """Health Check results (health.py): one row per problem, worst first,
    with what can be done about it (Fix column: Auto, Restore, Repair, Find
    Cover, Generate, blank = only marked).  Fix runs the in-place fixes (every
    chart backed up, one backup reason for the run, so Undo Last Fix Run puts
    the run back); Queue Fixes sends the rest to Song Downloads (repair), the
    cover search and the Generator queue.  Songs queued or being worked on are
    left out.  Disk work runs off the Tk thread."""

    def __init__(self, tab, report):
        import tkinter as tk
        from tkinter import ttk

        from . import health, theme
        self.tab, self.app, self.report = tab, tab.app, report
        self.win = win = tk.Toplevel(tab.root)
        win.title("Library Health Check")
        win.transient(tab.root)
        win.geometry("1060x520")
        theme.dark_title_bar(win, theme.mode() == "dark")
        f = ttk.Frame(win, padding=14)
        f.pack(fill="both", expand=True)
        self.head = ttk.Label(f, text=health.summary(report), style="Sub.TLabel")
        self.head.pack(anchor="w")
        box = ttk.Frame(f)
        box.pack(fill="both", expand=True, pady=10)
        self.tree = ttk.Treeview(box, columns=("song", "sev", "problem", "fix"),
                                 show="headings", selectmode="extended")
        for key, title, w, st in (("song", "Song", 240, False), ("sev", "Severity", 80, False),
                                  ("problem", "Problem", 480, True), ("fix", "Fix", 100, False)):
            self.tree.heading(key, text=title)
            self.tree.column(key, width=w, stretch=st)
        from .widgets import align_headings
        align_headings(self.tree)
        sb = ttk.Scrollbar(box, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.tree.pack(side="left", fill="both", expand=True)
        self.problems = {}
        self.fixing = False
        self.last_run = None             # (backup reason, folders) of the last Fix run
        # click a heading to sort by it (Severity: errors first; Fix: Auto first)
        from .widgets import TreeSorter
        fix_order = ["Auto", "Restore", "Repair", "Find Cover", "Generate", ""]
        self.sorter = TreeSorter(self.tree, {
            "sev": lambda v: SEVERITY_RANK.get(v, 9),
            "fix": lambda v: fix_order.index(v) if v in fix_order else 9})
        self.fill()
        self.tree.bind("<<TreeviewSelect>>", lambda ev: self._buttons())
        # Ctrl+A selects every problem (Fix then fixes them all), Enter / double-click opens one
        from .widgets import Tooltip, list_keys
        list_keys(self.tree, on_change=self._buttons, on_activate=self.edit)
        bottom = ttk.Frame(f)
        bottom.pack(fill="x")
        self.status = ttk.Label(bottom, text="", style="Status.TLabel")
        self.status.pack(side="left")
        ttk.Button(bottom, text="Close", command=win.destroy).pack(side="right")
        self.fix_btn = ttk.Button(bottom, text="Fix", style="Accent.TButton", command=self.fix)
        self.fix_btn.pack(side="right", padx=(0, 8))
        Tooltip(self.fix_btn, "Fix the selected problems (all, with none selected) marked "
                "Auto or Restore, here and now. Each UltraStar file is backed up first.")
        self.queue_btn = ttk.Button(bottom, text="Queue Fixes", command=self.queue_fixes)
        self.queue_btn.pack(side="right", padx=(0, 8))
        Tooltip(self.queue_btn, "Repair: download the music/video again (Song Downloads "
                "queue). Find Cover: search for a cover. Generate: a new UltraStar file "
                "(UltraStar Generator queue).")
        self.undo_btn = ttk.Button(bottom, text="Undo Last Fix Run", command=self.undo)
        self.undo_btn.pack(side="right", padx=(0, 8))
        self.edit_btn = ttk.Button(bottom, text="Open in UltraStar File Editor", command=self.edit)
        self.edit_btn.pack(side="right", padx=(0, 8))
        self.video_btn = ttk.Button(bottom, text="Better Videos...", command=self.better_videos)
        self.video_btn.pack(side="right", padx=(0, 8))
        Tooltip(self.video_btn, "Look on YouTube for a sharper video of these songs "
                "(the selected rows' songs, or all listed) that matches as well.")
        self.tick_btn = ttk.Button(bottom, text="Select These Songs", command=self.tick)
        self.tick_btn.pack(side="right", padx=(0, 8))
        win.bind("<Escape>", lambda ev: win.destroy())
        self._buttons()

    def fill(self):
        self.tree.delete(*self.tree.get_children())
        self.problems = {}
        sev_rank = {"error": 0, "warning": 1, "info": 2}
        rows = sorted(((p, folder) for folder, ps in self.report.items() for p in ps),
                      key=lambda x: (sev_rank[x[0].severity], x[0].name.casefold()))
        for i, (p, _folder) in enumerate(rows):
            iid = str(i)
            self.problems[iid] = p
            self.tree.insert("", "end", iid=iid, values=(
                p.name, p.severity, f"[{p.key}] {p.text}" if p.key else p.text, p.label))
        if hasattr(self, "sorter"):
            self.sorter.apply()             # a refill keeps the chosen order

    def chosen(self):
        sel = self.tree.selection() or self.tree.get_children()
        return [self.problems[i] for i in sel]

    def _free(self, problems, kinds):
        """Problems of these fix kinds whose songs aren't queued or being worked on."""
        busy = self.tab.busy_folders()
        from types import SimpleNamespace
        return [p for p in problems if p.kind in kinds
                and not self.tab.busy(SimpleNamespace(folder=p.folder), busy)]

    def _buttons(self):
        sel = [self.problems[i] for i in self.tree.selection()]
        pool = sel or list(self.problems.values())
        fixable = [p for p in pool if p.kind in FIX_NOW]
        queued = {p.folder for p in pool if p.kind in FIX_QUEUED}
        self.fix_btn.configure(text=f"Fix ({len(fixable)})" if fixable else "Fix")
        self.fix_btn.state(["!disabled"] if fixable and not self.fixing else ["disabled"])
        self.queue_btn.configure(text=f"Queue Fixes ({len(queued)})" if queued
                                 else "Queue Fixes")
        self.queue_btn.state(["!disabled"] if queued and not self.fixing else ["disabled"])
        self.undo_btn.state(["!disabled"] if self.last_run and not self.fixing
                            else ["disabled"])
        self.edit_btn.state(["!disabled"] if len(sel) == 1 and sel[0].chart
                            else ["disabled"])
        self.tick_btn.configure(text="Select These Songs" if sel else "Select All These Songs")
        self.tick_btn.state(["!disabled"] if pool else ["disabled"])

    def tick(self):
        folders = {p.folder for p in self.chosen()}
        t = self.tab.table
        t.checked = set(folders)
        t.redraw()
        self.tab.update_buttons()
        self.tab.status.config(text=f"{len(folders)} song(s) from the Health Check selected")

    def better_videos(self):
        folders = {p.folder for p in self.chosen()}
        return self.tab.better_videos([r["entry"] for r in self.tab.all_rows
                                       if r["id"] in folders])

    def edit(self):
        sel = [self.problems[i] for i in self.tree.selection()]
        if len(sel) == 1 and sel[0].chart:
            open_chart(self.app, sel[0].chart, self.status)

    def _progress(self, text):
        if self.win.winfo_exists():
            self.status.config(text=text)

    def _rechecked(self, sub, folders):
        """Put re-checked songs (health.recheck on a copy, off the Tk thread)
        into the report, the list and the Inventory's health texts."""
        from . import health
        for folder in folders:
            if folder in sub:
                self.report[folder] = sub[folder]
            else:
                self.report.pop(folder, None)
            text = health_text(sub.get(folder, []))
            if text:
                self.tab.health_texts[folder] = text
            else:
                self.tab.health_texts.pop(folder, None)
        self.tab.rescan(quiet=True)
        if not self.win.winfo_exists():
            return False
        self.fill()
        self.head.config(text=health.summary(self.report))
        return True

    def _copy(self, folders):
        return {f: list(self.report[f]) for f in folders if f in self.report}

    def fix(self):
        from tkinter import messagebox

        from . import health
        todo = self._free(self.chosen(), FIX_NOW)
        if not todo or self.fixing:
            return
        kinds = sorted({p.text.split(" (")[0] for p in todo})
        if not messagebox.askyesno(
                "Fix Problems", f"Fix {len(todo)} problem(s)?\n\n" + "\n".join(kinds[:8]) +
                "\n\nEach chart is backed up first (Inventory > Backups...); Undo Last Fix "
                "Run puts them all back.", parent=self.win):
            return
        # off the window's thread: each fix backs a chart up and rewrites it
        # (hundreds of them on a USB drive took long enough for "Not Responding")
        self.fixing = True
        self._buttons()
        reason = health.run_reason()
        folders = list(dict.fromkeys(p.folder for p in todo))
        sub = self._copy(folders)

        def work(report):
            fixed, failed = [], []
            for i, p in enumerate(todo, 1):
                report(f"Fixing {i} of {len(todo)}: {p.name}")
                try:
                    health.fix(p, reason)
                    fixed.append(p)
                except Exception as err:
                    failed.append(f"{p.name}: {err}")
            health.recheck(sub, folders)          # what is left in those songs
            return fixed, failed

        def done(result):
            self.fixing = False
            fixed, failed = result
            self.last_run = (reason, folders)
            if not self._rechecked(sub, folders):
                return
            self.status.config(text=f"Fixed {len(fixed)}"
                               + (f", {len(failed)} failed" if failed else ""))
            if failed:
                messagebox.showerror("Fix Problems", "\n".join(failed[:15]), parent=self.win)
            self._buttons()

        def broke(err):
            self.fixing = False
            self.last_run = (reason, folders)     # some may have been fixed
            self.tab.rescan(quiet=True)
            if self.win.winfo_exists():
                self.status.config(text=f"Fix failed: {err}")
                self._buttons()
        self.app.run_bg(work, done, broke, progress=self._progress)

    def queue_fixes(self):
        """Send the Repair / Find Cover / Generate rows to their queues, after
        one question that says how many songs go where."""
        from tkinter import messagebox
        todo = self._free(self.chosen(), FIX_QUEUED)
        if not todo or self.fixing:
            return
        entries = {r["id"]: r["entry"] for r in self.tab.all_rows}
        plan = queue_plan(todo, entries)
        n = {k: len(v) for k, v in plan.items()}
        if not any(n.values()):
            self.status.config(text="Those songs aren't in the Inventory list any more.")
            return
        lines = []
        if n["repair"]:
            lines.append(f"Repair: {n['repair']} song(s) to the Song Downloads queue (music "
                         "and/or video downloaded again; replaced files go to the Recycle Bin)")
        if n["cover"]:
            lines.append(f"Find Cover: {n['cover']} song(s) searched for now")
        if n["generate"]:
            lines.append(f"Generate: {n['generate']} song(s) to the UltraStar Generator queue "
                         "(an existing UltraStar file is REPLACED; a copy goes to Backups...)")
        if not messagebox.askyesno("Queue Fixes", "\n\n".join(lines), icon="warning",
                                   default="no", parent=self.win):
            return
        added = 0
        queue_repair = getattr(self.app, "queue_repair", None)
        if queue_repair:
            added = sum(bool(queue_repair(e, need)) for e, need in plan["repair"])
        if plan["cover"]:
            self.tab.find_covers(plan["cover"])
        if plan["generate"]:
            self._generate(plan["generate"])
        sent = {e.folder for v in (plan["cover"], plan["generate"]) for e in v} | \
            {e.folder for e, _need in plan["repair"]}
        for folder in sent:                  # their rows leave the list: they're queued
            ps = [p for p in self.report.get(folder, [])
                  if not (p in todo and p.kind in FIX_QUEUED)]
            if ps:
                self.report[folder] = ps
            else:
                self.report.pop(folder, None)
        if self.win.winfo_exists():
            self.fill()
            self.status.config(text=f"Queued: {added} repair(s), {n['cover']} cover search(es), "
                               f"{n['generate']} to generate")
            self._buttons()

    def _generate(self, todo):
        """As Generate on the Inventory: the one-off <chart>.bak off the Tk
        thread, then each song joins the Generator queue."""
        def work(report):
            ok, failed = [], []
            for e in todo:
                try:
                    keep_original(e.chart)
                    ok.append(e)
                except OSError as err:
                    failed.append(f"{e.name}: couldn't copy the chart ({err})")
            return ok, failed

        def done(got):
            ok, failed = got
            for e in ok:
                self.app.generate(e)
            show_failures("Generate UltraStar Files", failed, self.tab.root)
        self.app.run_bg(work, done, lambda err: self._progress(f"Generate failed: {err}"))

    def undo(self):
        from tkinter import messagebox

        from . import health
        if not self.last_run or self.fixing:
            return
        reason, folders = self.last_run
        busy = self.tab.busy_folders()
        from types import SimpleNamespace
        folders = [f for f in folders if not self.tab.busy(SimpleNamespace(folder=f), busy)]
        if not folders:
            self.status.config(text="Those songs are queued or being worked on right now.")
            return
        if not messagebox.askyesno(
                "Undo Last Fix Run", f"Put the UltraStar files of {len(folders)} song(s) back "
                f"as they were before the last fix run ({reason})?\n\nLeftover files it sent "
                "to the Recycle Bin stay there.", icon="warning", default="no",
                parent=self.win):
            return
        self.fixing = True
        self._buttons()
        sub = self._copy(folders)

        def work(report):
            report("Undoing the last fix run...")
            got = health.undo_run(reason, folders)
            health.recheck(sub, folders)
            return got

        def done(got):
            self.fixing = False
            restored, failed = got
            self.last_run = None
            if not self._rechecked(sub, folders):
                return
            self.status.config(text=f"Put back {len(restored)} UltraStar file(s)"
                               + (f", {len(failed)} failed" if failed else ""))
            if failed:
                messagebox.showerror("Undo Last Fix Run", "\n".join(failed[:15]),
                                     parent=self.win)
            self._buttons()

        def broke(err):
            self.fixing = False
            self.tab.rescan(quiet=True)
            if self.win.winfo_exists():
                self.status.config(text=f"Undo failed: {err}")
                self._buttons()
        self.app.run_bg(work, done, broke, progress=self._progress)


def match_text(score):
    from .videocheck import match_text as text
    return text(score)


def res_text(h):
    return f"{h}p" if h else "?"


class BetterVideoDialog:
    """Inventory > Better Video(s)...: for each song, a YouTube video that
    matches at least as well as the one it has and has a taller picture
    (videocheck.py).  The search runs in the background, rows appear as they
    are found; Stop ends it.  Tick rows and Replace Selected queues each on
    Song Downloads (app.queue_repair(e, ["video"], url)), as Replace Video
    does: #VIDEOGAP is set, the old video goes to the Recycle Bin."""

    def __init__(self, tab, entries, no_video=0, check=None):
        import threading
        import tkinter as tk
        from tkinter import ttk

        from . import theme
        self.tab, self.app, self.entries = tab, tab.app, entries
        self.results, self.found, self.done_n = {}, 0, 0
        self._next_iid = 0                   # row names are never reused (rows get removed)
        self.stop_event = threading.Event()
        self.running = True
        self.no_video = no_video
        self.check = check
        self.win = win = tk.Toplevel(tab.root)
        win.title("Better Videos")
        win.transient(tab.root)
        win.geometry("1100x480")
        theme.dark_title_bar(win, theme.mode() == "dark")
        f = ttk.Frame(win, padding=14)
        f.pack(fill="both", expand=True)
        ttk.Label(f, wraplength=1040, justify="left", text=(
            "Videos on YouTube that match the song at least as well as the one you have, are "
            "about as long as its music and have a sharper picture. Tick the ones you want and "
            "press Replace Selected: they are downloaded on the Song Downloads tab, #VIDEOGAP "
            "is set so they fit the music, and the old videos go to the Recycle Bin.")).pack(
            fill="x")
        box = ttk.Frame(f)
        box.pack(fill="both", expand=True, pady=10)
        cols = (("song", "Song", 190), ("now", "Now", 56), ("title", "Better video", 250),
                ("channel", "Channel", 120), ("res", "Picture", 60),
                ("score", "New match", 96), ("cur", "Current match", 104),
                ("music", "Music", 56), ("len", "Video length", 100), ("link", "Link", 190))
        self.tree = ttk.Treeview(box, columns=[c[0] for c in cols], show="headings",
                                 selectmode="extended")
        for key, title, w in cols:
            self.tree.heading(key, text=title)
            self.tree.column(key, width=w, stretch=key in ("title", "link"))
        sb = ttk.Scrollbar(box, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.tree.pack(side="left", fill="both", expand=True)
        from .widgets import list_keys
        list_keys(self.tree, on_change=self._buttons, on_activate=self.watch)
        self.tree.bind("<<TreeviewSelect>>", lambda ev: self._buttons())
        from .widgets import TreeSorter, seconds_of

        def first_int(v):
            import re
            m = re.match(r"-?\d+", v or "")
            return int(m.group()) if m else -1
        def match_key(v):                   # by the score in brackets; Not recorded last
            import re
            m = re.search(r"\((-?\d+)\)", v or "")
            return int(m.group(1)) if m else -10 ** 6
        # Video length sorts by the new video's length (the one after the arrow)
        self.sorter = TreeSorter(self.tree, {
            "now": first_int, "res": first_int, "score": match_key, "cur": match_key,
            "music": lambda v: seconds_of(v) or 0, "len": lambda v: seconds_of(v) or 0})
        from .videocheck import CURRENT_HELP, MATCH_HELP
        from .widgets import tree_tooltip
        heads = {"now": "Picture height of the video the song has now",
                 "res": "Picture height of the better video (counted up to 1080p, what a "
                        "download gets)",
                 "score": MATCH_HELP, "cur": CURRENT_HELP,
                 "music": "Length of the song's music (mp3)",
                 "len": "Length of the video you have now -> length of the better video "
                        "(sorts by the better one)",
                 "link": "The better video on YouTube (Watch plays it)"}
        tree_tooltip(self.tree, lambda iid, key: self._cell_tip(iid, key, heads),
                     heading_for=heads.get)
        bottom = ttk.Frame(f)
        bottom.pack(fill="x")
        self.status = ttk.Label(bottom, text="", style="Status.TLabel")
        self.status.pack(side="left")
        ttk.Button(bottom, text="Close", command=self.close).pack(side="right")
        self.replace_btn = ttk.Button(bottom, text="Replace Selected", style="Accent.TButton",
                                      command=self.replace)
        self.replace_btn.pack(side="right", padx=(0, 8))
        self.watch_btn = ttk.Button(bottom, text="Watch", command=self.watch)
        self.watch_btn.pack(side="right", padx=(0, 8))
        self.stop_btn = ttk.Button(bottom, text="Stop", command=self.stop)
        self.stop_btn.pack(side="right", padx=(0, 8))
        win.bind("<Escape>", lambda ev: self.close())
        win.protocol("WM_DELETE_WINDOW", self.close)
        self._buttons()
        self.start()

    def start(self):
        from . import videocheck
        self.status.config(text=f"Searching YouTube: 0 of {len(self.entries)}")
        self.app.run_bg(lambda report: videocheck.check_songs(
            self.entries, report, self.stop_event, check=self.check),
            self._finished, self._failed, progress=self._got)

    def _alive(self):
        try:
            return bool(self.win.winfo_exists())
        except Exception:
            return False

    def _got(self, r):
        """One song checked (on the Tk thread)."""
        if not self._alive():
            return
        self.done_n += 1
        if r.better:
            c = r.better
            iid = str(self._next_iid)
            self._next_iid += 1
            self.results[iid] = r
            self.found += 1
            from .widgets import mmss
            self.tree.insert("", "end", iid=iid, values=(
                r.entry.name, res_text(r.height), c.get("title", ""), c.get("channel", ""),
                res_text(c.get("height")), match_text(c.get("score")), match_text(r.score),
                mmss(r.music_len), f"{mmss(r.video_len) or '?'} → "
                f"{mmss(c.get('duration')) or '?'}", c.get("url", "")))
            self.sorter.apply()
        self.status.config(text=f"Searching YouTube: {self.done_n} of {len(self.entries)}, "
                           f"{self.found} better video(s) found")
        self._buttons()

    def _cell_tip(self, iid, key, heads):
        r = self.results.get(iid)
        if r is None:
            return ""
        if key == "score":
            return (f"{match_text(r.better.get('score'))}: "
                    f"{r.better.get('why') or 'no details'}\n\n" + heads["score"])
        if key == "cur":
            src = r.source or {}
            if r.score is None:
                return heads["cur"]
            return (f"{match_text(r.score)}: {src.get('title', '')} ({src.get('how', '')})"
                    f"\n{src.get('url', '')}")
        if key == "title":
            return r.better.get("title", "")
        return ""

    def _finished(self, results):
        self.running = False
        if not self._alive():
            return
        stopped = self.stop_event.is_set() and len(results) < len(self.entries)
        self.status.config(text=(f"Stopped after {len(results)} of {len(self.entries)}"
                                 if stopped else f"Checked {len(results)} song(s)")
                           + f": {self.found} better video(s)"
                           + (f"; {self.no_video} without a video left to Repair"
                              if self.no_video else ""))
        self._buttons()

    def _failed(self, err):
        self.running = False
        if self._alive():
            self.status.config(text=f"Search failed: {err}")
            self._buttons()

    def stop(self):
        self.stop_event.set()
        if self._alive():
            self.status.config(text="Stopping after this song...")
            self.stop_btn.state(["disabled"])

    def close(self):
        self.stop_event.set()
        self.win.destroy()

    def chosen(self):
        return [self.results[i] for i in self.tree.selection() if i in self.results]

    def _buttons(self):
        sel = self.chosen()
        self.replace_btn.configure(text=f"Replace Selected ({len(sel)})" if sel
                                   else "Replace Selected")
        self.replace_btn.state(["!disabled"] if sel else ["disabled"])
        self.watch_btn.state(["!disabled"] if len(sel) == 1 else ["disabled"])
        self.stop_btn.state(["!disabled"] if self.running and not self.stop_event.is_set()
                            else ["disabled"])

    def watch(self):
        sel = self.chosen()
        if len(sel) == 1:
            watch(self.app, sel[0].entry, sel[0].better["url"],
                  lambda t: self._alive() and self.status.config(text=t))

    def replace(self):
        from tkinter import messagebox
        sel = self.chosen()
        if not sel:
            return
        busy = self.tab.busy_folders()
        todo = [r for r in sel if not self.tab.busy(r.entry, busy)]
        if not todo:
            self.status.config(text="Those songs are queued or being worked on right now.")
            return
        names = "\n".join(f"{r.entry.name}: {res_text(r.height)} -> "
                          f"{res_text(r.better['height'])}" for r in todo[:12])
        if len(todo) > 12:
            names += f"\n... and {len(todo) - 12} more"
        if not messagebox.askyesno(
                "Replace Videos", f"Download {len(todo)} new video(s) on the Song Downloads "
                f"tab?\n\n{names}\n\nThe music and UltraStar files stay as they are; #VIDEOGAP "
                "is set so each video fits the music; the old videos go to the Recycle Bin.",
                icon="warning", default="no", parent=self.win):
            return
        added = 0
        for r in todo:
            added += bool(self.app.queue_repair(r.entry, ["video"], r.better["url"]))
        gone = {id(r) for r in todo}
        for iid, r in list(self.results.items()):
            if id(r) in gone:
                self.tree.delete(iid)
                del self.results[iid]
        self.status.config(text=f"Queued {added} new video(s) on Song Downloads; press Start "
                           "there." + (f" {len(sel) - len(todo)} busy song(s) left out."
                                       if len(sel) > len(todo) else ""))
        self._buttons()
