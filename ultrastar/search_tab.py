"""The "Music Search" tab: lists of top songs (sources/charts.py), each
checked against the library (songmatch.py) and matched to a YouTube video
(sources/ytmatch.py); picked songs go to the Song Downloads queue.

Songs already in the library are greyed out; "maybe" matches are gold.
Videos are found for a song when it is clicked (straight away) and, with
"Find videos in the background" on, for the rest one at a time; every match
is cached, so a list opened again is instant."""
import os

from . import settings
from .filterexpr import Filter, help_text
from .songmatch import LibraryIndex
from .sources import charts, ytmatch

FIELDS = {
    "artist": (lambda r: r["artist"], "the artist"),
    "title": (lambda r: r["title"], "the song title"),
    "year": (lambda r: r.get("year", ""), "year (year= finds songs without one)"),
    "genre": (lambda r: r.get("genre", ""), "genre (Last.fm tag lists)"),
    "rank": (lambda r: str(r.get("rank", "")), "position in the list, e.g. rank<=10"),
    "library": (lambda r: {"have": "yes", "maybe": "maybe"}.get(r["own"], "no"),
                "yes / maybe / no: already in your library"),
    "queued": (lambda r: bool(r["queued"]), "yes / no: in the Downloads queue"),
    "video": (lambda r: (r["match"] or {}).get("title", ""),
              "the YouTube video's title (video= : none found yet)"),
    "channel": (lambda r: (r["match"] or {}).get("channel", ""), "the video's channel"),
}
FILTER_HELP = help_text([(k, v[1]) for k, v in FIELDS.items()]) + \
    "\n\nExamples:  library=no  year=1990-1994  video=official  rank<=20"


def _hay(r):
    return f"{r['artist']} {r['title']} {r.get('year', '')} {r.get('genre', '')}"

COLS = (("rank", "#", 44), ("artist", "Artist", 170), ("title", "Title", 220),
        ("year", "Year", 54), ("library", "Library", 170),
        ("video", "YouTube video", 280), ("length", "Length", 60),
        ("match", "Match", 70))
# (label, key, needs a Last.fm key)
SOURCES = (
    ("Billboard year-end Hot 100 (one year)", "bb_year", False),
    ("Billboard biggest hits of a decade", "bb_decade", False),
    ("UK number ones of a decade", "uk_ones", False),
    ("Genre or tag (Last.fm)", "lf_tag", "lastfm"),
    ("Most played right now (Last.fm)", "lf_chart", "lastfm"),
    ("An artist's top songs (ListenBrainz)", "lb_artist", "listenbrainz"),
    ("Karaoke favourites (KaraFun)", "kf", False),
    ("Charts on USDB (your login)", "usdb", False),    # listed once a login signed in
)
LB_HELP = ("ListenBrainz lists need your own ListenBrainz user token (free; ListenBrainz "
           "asks for one since bots flooded the site):\n\n"
           "1. Open https://listenbrainz.org/settings/ and sign in\n"
           "   (with a free MusicBrainz account).\n"
           "2. Copy the 'User token' shown there and paste it here.\n\n"
           "It is kept in your Windows Credential Manager (entry "
           "UltraStarSongManager:listenbrainz). Leave it blank to forget it.")
USDB_HELP = ("Your USDB (usdb.animux.de) login, the free account you download charts "
             "with.\nThe password is kept in your Windows Credential Manager (entry "
             "UltraStarSongManager:usdb).\nLeave the username blank to forget the login.")
COUNTS = ("25", "50", "100", "200")
LASTFM_HELP = ("Last.fm lists need a free API key:\n\n"
               "1. Open https://www.last.fm/api/account/create and sign in\n"
               "   (or make a free account).\n"
               "2. Application name: UltraStar Song Manager.\n"
               "   Description: personal karaoke library. Leave the rest blank.\n"
               "3. Copy the 'API key' (not the shared secret) and paste it here.")


def fmt_len(sec):
    return f"{sec // 60}:{sec % 60:02d}" if sec else ""


def fetch_rows(source, value, limit, key="", progress=lambda t: None):
    """Run one search -> rows (charts.row dicts)."""
    if source == "bb_year":
        rows = charts.billboard_year(value)
    elif source == "bb_decade":
        rows = charts.billboard_decade(value, limit=limit, progress=progress)
    elif source == "uk_ones":
        rows = charts.uk_number_ones(value)
    elif source == "lf_tag":
        rows = charts.lastfm_tag(value, key, limit=limit)
    elif source == "lf_chart":
        rows = charts.lastfm_chart(key, limit=limit)
    elif source == "lb_artist":
        rows = charts.listenbrainz_artist(value, limit=limit, token=key)
    elif source == "kf":
        rows = charts.karafun(value)
    elif source == "usdb":
        rows = usdb_rows(value, limit)
    else:
        raise ValueError(source)
    return rows[:limit]


def usdb_rows(query, limit, client=None):
    """USDB search -> chart rows with the song's USDB id.  'Artist - Title'
    searches both fields; one word or phrase searches artists, then titles."""
    from .credentials import load_login
    from .sources import usdb
    client = client or usdb.Client(lambda: load_login("usdb"))
    query = query.strip()
    if " - " in query:
        a, _, t = query.partition(" - ")
        found = client.search(artist=a.strip(), title=t.strip(), limit=limit)
    else:
        found = client.search(artist=query, limit=limit)
        if len(found) < limit:
            seen = {r["id"] for r in found}
            found += [r for r in client.search(title=query, limit=limit)
                      if r["id"] not in seen]
    rows = []
    for i, r in enumerate(found[:limit], 1):
        row = charts.row(i, r["artist"], r["title"], r["year"], source="USDB")
        row.update(usdb_id=r["id"], genre=r.get("genre", ""),
                   usdb_note=f"USDB song {r['id']}: rating {r['rating']:g}, "
                             f"{r['views']} views" + (", golden notes" if r["golden"] else "")
                             + (f", {r['edition']}" if r["edition"] else ""))
        rows.append(row)
    return rows


class SearchTab:
    def __init__(self, parent, app):
        import tkinter as tk
        from tkinter import ttk

        from . import theme
        self.app, self.root, self.theme = app, app.root, theme
        self.rows = []                # dicts: charts row + key, own, own_name, queued,
        self.next_key = 1             #        match, cands, vstate ('', busy, none, err)
        self.urgent = []              # rows to look up first (clicked / to add)
        self.busy = None              # the row being looked up
        self.searching = False
        self.generation = 0           # bumps on every new search
        self.index = LibraryIndex()

        f = ttk.Frame(parent, padding=(2, 12, 2, 2))
        f.pack(fill="both", expand=True)
        top = ttk.LabelFrame(f, text=" Find songs ", style="Card.TLabelframe",
                             padding=(12, 6, 12, 10))
        top.pack(fill="x")
        self.source = tk.StringVar(value=SOURCES[0][0])
        ttk.Label(top, text="List").grid(row=0, column=0, sticky="w")
        self.source_box = ttk.Combobox(top, textvariable=self.source, state="readonly",
                                       values=self.source_labels(), width=36)
        self.source_box.grid(row=0, column=1, sticky="w", padx=(8, 14))
        self.source_box.bind("<<ComboboxSelected>>", lambda e: self.source_changed())
        self.param_label = ttk.Label(top, text="Year")
        self.param_label.grid(row=0, column=2, sticky="w")
        self.param_frame = ttk.Frame(top)
        self.param_frame.grid(row=0, column=3, sticky="w", padx=(8, 14))
        last = charts.last_full_year()
        self.year = tk.StringVar(value=str(last - 30))
        self.decade = tk.StringVar(value="1990s")
        self.tag = tk.StringVar(value="britpop")
        self.artist = tk.StringVar(value="")
        self.kf = tk.StringVar(value=next(iter(charts.KARAFUN_LISTS)))
        self.usdb_q = tk.StringVar(value="")
        self.params = {
            "bb_year": ttk.Spinbox(self.param_frame, textvariable=self.year, width=8,
                                   from_=charts.FIRST_BILLBOARD, to=last),
            "bb_decade": ttk.Combobox(self.param_frame, textvariable=self.decade, width=10,
                                      state="readonly", values=charts.DECADES[1:]),
            "uk_ones": ttk.Combobox(self.param_frame, textvariable=self.decade, width=10,
                                    state="readonly", values=charts.DECADES),
            "lf_tag": ttk.Combobox(self.param_frame, textvariable=self.tag, width=22,
                                   values=charts.TAGS),
            "lf_chart": ttk.Label(self.param_frame, text="worldwide, this week"),
            "lb_artist": ttk.Entry(self.param_frame, textvariable=self.artist, width=26),
            "kf": ttk.Combobox(self.param_frame, textvariable=self.kf, width=22,
                               state="readonly", values=list(charts.KARAFUN_LISTS)),
            "usdb": ttk.Entry(self.param_frame, textvariable=self.usdb_q, width=26),
        }
        for w in self.params.values():
            if isinstance(w, (ttk.Entry, ttk.Combobox, ttk.Spinbox)):
                w.bind("<Return>", lambda e: self.search())
        ttk.Label(top, text="How many").grid(row=0, column=4, sticky="w")
        self.count = tk.StringVar(value="100")
        ttk.Combobox(top, textvariable=self.count, values=COUNTS, width=5,
                     state="readonly").grid(row=0, column=5, sticky="w", padx=(8, 14))
        self.search_btn = ttk.Button(top, text="Search", style="Accent.TButton",
                                     command=self.search)
        self.search_btn.grid(row=0, column=6, sticky="e")
        top.columnconfigure(7, weight=1)
        self.key_btn = ttk.Button(top, text="Last.fm key...", command=self.ask_key)
        self.key_btn.grid(row=0, column=8, sticky="e")
        self.usdb_btn = ttk.Button(top, text="USDB login...", command=self.ask_usdb_login)
        self.usdb_btn.grid(row=0, column=9, sticky="e", padx=(8, 0))

        opts = ttk.Frame(top)
        opts.grid(row=1, column=0, columnspan=9, sticky="ew", pady=(8, 0))
        ttk.Label(opts, text="Filter").pack(side="left")
        self.filter = tk.StringVar()
        self.filter.trace_add("write", lambda *a: self.refill())
        ttk.Entry(opts, textvariable=self.filter, width=24).pack(side="left", padx=(8, 0))
        from .widgets import help_button, tree_tooltip
        help_button(opts, "Music Search filter", FILTER_HELP).pack(side="left",
                                                                    padx=(4, 14))
        self.hide_owned = tk.BooleanVar(value=False)
        ttk.Checkbutton(opts, text="Hide songs I already have", variable=self.hide_owned,
                        command=self.refill).pack(side="left")
        self.background = tk.BooleanVar(value=True)
        ttk.Checkbutton(opts, text="Find videos in the background",
                        variable=self.background,
                        command=self.pump_matcher).pack(side="left", padx=(14, 0))

        lf = ttk.LabelFrame(f, text=" Songs ", style="Card.TLabelframe", padding=6)
        lf.pack(fill="both", expand=True, pady=(10, 0))
        self.tree = ttk.Treeview(lf, columns=[c[0] for c in COLS], show="headings",
                                 selectmode="extended", height=14)
        for key, title, width in COLS:
            self.tree.heading(key, text=title)
            self.tree.column(key, width=width, stretch=key in ("title", "video"),
                             anchor="e" if key in ("rank", "length") else "w")
        from .widgets import align_headings
        align_headings(self.tree)
        sb = ttk.Scrollbar(lf, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.tree.pack(side="left", fill="both", expand=True)
        self.tree.bind("<<TreeviewSelect>>", lambda e: self.selection_changed())
        self.tree.bind("<Button-3>", self.popup)
        self.tree.bind("<Button-2>", self.popup)            # macOS
        self.tip = tree_tooltip(self.tree, self.tooltip)
        self.style_tags()

        btns = ttk.Frame(f)
        btns.pack(fill="x", pady=(8, 0))
        self.add_btn = ttk.Button(btns, text="Add to Downloads", style="Accent.TButton",
                                  command=self.add_to_downloads)
        self.add_btn.pack(side="left")
        self.genq_btn = ttk.Button(btns, text="Add to Generator Queue",
                                   command=self.add_to_generator)
        self.genq_btn.pack(side="left", padx=(8, 0))
        ttk.Separator(btns, orient="vertical").pack(side="left", fill="y", padx=14)
        self.watch_btn = ttk.Button(btns, text="Watch", command=self.watch)
        self.watch_btn.pack(side="left")
        self.choose_btn = ttk.Button(btns, text="Choose Video...", command=self.choose)
        self.choose_btn.pack(side="left", padx=(8, 0))
        self.status = ttk.Label(f, text="Pick a list and press Search.",
                                style="Status.TLabel", anchor="w")
        self.status.pack(fill="x", pady=(6, 0))
        ttk.Label(f, text="Grey = in your library, gold = maybe (hover a song for its "
                  "library name).  Double-click to watch.  Lists: Wikipedia, Last.fm, "
                  "ListenBrainz, KaraFun; videos via yt-dlp.",
                  style="Sub.TLabel").pack(fill="x", pady=(6, 0))
        self.menu = tk.Menu(self.root, tearoff=0)
        # Ctrl+A selects the whole list (Add to Downloads takes them all),
        # Enter / double-click watches the song's video
        from .widgets import list_keys
        self.select_all = list_keys(self.tree, on_change=self.update_buttons,
                                    on_activate=self.watch)
        self.source_changed()
        self.update_buttons()

    # ---------------------------------------------------------- helpers ---
    def style_tags(self):
        p = self.theme.palette()
        self.tree.tag_configure("have", foreground=p["muted"])
        self.tree.tag_configure("maybe", foreground=p["gold"])
        self.tree.tag_configure("queued", foreground=p["accent"])
        self.tree.tag_configure("bad", foreground=p["err"])

    def restyle(self):
        self.style_tags()

    def source_key(self):
        return next(s[1] for s in SOURCES if s[0] == self.source.get())

    def source_changed(self):
        key = self.source_key()
        for w in self.params.values():
            w.pack_forget()
        self.params[key].pack(side="left")
        self.param_label.config(text={"bb_year": "Year", "bb_decade": "Decade",
                                      "uk_ones": "Decade", "lf_tag": "Tag",
                                      "lf_chart": "", "lb_artist": "Artist",
                                      "kf": "Playlist", "usdb": "Artist or title"}[key])
        if key in ("bb_decade",) and self.decade.get() == "1950s":
            self.decade.set("1960s")
        if key == "lf_tag" and settings.get("lastfm_key"):
            self.load_tags()
        lb = key == "lb_artist"
        self.key_btn.config(text="ListenBrainz token..." if lb else "Last.fm key...",
                            command=self.ask_lb_token if lb else self.ask_key)

    def param_value(self):
        key = self.source_key()
        return {"bb_year": self.year, "bb_decade": self.decade, "uk_ones": self.decade,
                "lf_tag": self.tag, "lf_chart": self.tag, "lb_artist": self.artist,
                "kf": self.kf, "usdb": self.usdb_q}[key].get().strip()

    def load_tags(self):
        if getattr(self, "_tags_loaded", False):
            return
        self._tags_loaded = True
        key = settings.get("lastfm_key")

        def done(tags):
            known = {x.casefold() for x in charts.TAGS}
            extra = sorted((t for t in tags if t.casefold() not in known), key=str.casefold)
            self.params["lf_tag"].config(values=list(charts.TAGS) + extra)
        self.app.run_bg(lambda r: charts.lastfm_top_tags(key), done, lambda e: None)

    def ask_key(self):
        from tkinter import simpledialog
        k = simpledialog.askstring("Last.fm API key", LASTFM_HELP, parent=self.root,
                                   initialvalue=settings.get("lastfm_key") or "")
        if k is None:
            return False
        settings.put("lastfm_key", k.strip())
        self._tags_loaded = False
        self.status.config(text="Last.fm key saved." if k.strip() else "Last.fm key removed.")
        return bool(k.strip())

    def ask_lb_token(self, then_search=False):
        """The user's ListenBrainz token: checked with ListenBrainz, then kept
        in Windows Credential Manager (credentials.py).  -> False if cancelled."""
        from tkinter import simpledialog

        from .credentials import load_login, save_login
        old = load_login("listenbrainz")
        tok = simpledialog.askstring("ListenBrainz user token", LB_HELP, parent=self.root,
                                     initialvalue=old[1] if old else "", show="*")
        if tok is None:
            return False
        tok = tok.strip()
        if not tok:
            save_login("listenbrainz", "", "")
            self.status.config(text="ListenBrainz token removed.")
            return False
        self.status.config(text="Checking the token with ListenBrainz...")

        def done(user):
            try:
                save_login("listenbrainz", user or "token", tok, validated=True)
            except OSError as e:
                self.status.config(text=f"Couldn't keep the token: {e}")
                return
            self.status.config(text=f"ListenBrainz token saved ({user}).")
            if then_search:
                self.search()

        def failed(err):
            self.status.config(text=f"ListenBrainz token not saved: {charts.friendly(err)}")
        self.app.run_bg(lambda report: charts.lb_check_token(tok), done, failed)
        return True

    @staticmethod
    def lb_token():
        from .credentials import load_login
        got = load_login("listenbrainz")
        return got[1] if got else ""

    @staticmethod
    def source_labels():
        """The lists to offer: USDB only once a USDB login has signed in."""
        from .credentials import has_valid_login
        ok = has_valid_login("usdb")
        return [s[0] for s in SOURCES if s[1] != "usdb" or ok]

    def usdb_login_changed(self):
        self.source_box.config(values=self.source_labels())
        if self.source.get() not in self.source_labels():
            self.source.set(SOURCES[0][0])
            self.source_changed()
        if hasattr(self.app, "usdb_login_changed"):
            self.app.usdb_login_changed()

    def ask_usdb_login(self):
        """The user's own USDB username and password (credentials.py).  They
        are checked by signing in once; only a login USDB accepts is saved,
        and only then is the USDB list offered."""
        from tkinter import simpledialog

        from .credentials import load_login, save_login
        from .sources import usdb
        old = load_login("usdb")
        user = simpledialog.askstring("USDB login", USDB_HELP + "\n\nUsername:",
                                      parent=self.root, initialvalue=old[0] if old else "")
        if user is None:
            return False
        user = user.strip()
        if not user:
            save_login("usdb", "", "")
            self.status.config(text="USDB login removed.")
            self.usdb_login_changed()
            return False
        pw = simpledialog.askstring("USDB login", f"Password for {user}:\n\n(Stored only "
                                    "in your Windows Credential Manager, entry "
                                    "UltraStarSongManager:usdb - never in a file.)",
                                    show="*",
                                    parent=self.root)
        if not pw:
            return False
        self.status.config(text="Signing in to USDB...")
        self.usdb_btn.state(["disabled"])

        def done(_):
            self.usdb_btn.state(["!disabled"])
            try:
                save_login("usdb", user, pw, validated=True)
            except OSError as err:
                self.status.config(text=f"USDB login not saved: {err}")
                return
            self.status.config(text=f"Signed in to USDB as {user}: the list 'Charts on "
                                    "USDB' is now under List.")
            self.usdb_login_changed()

        def failed(err):
            self.usdb_btn.state(["!disabled"])
            self.status.config(text=f"USDB login not saved: {err}")
        self.app.run_bg(lambda report: usdb.Client((user, pw)).sign_in(), done, failed)
        return False

    def row(self, key):
        return next((r for r in self.rows if r["key"] == key), None)

    def selected(self):
        return [r for r in (self.row(int(i)) for i in self.tree.selection()) if r]

    def update_buttons(self):
        sel = self.selected()
        on = "normal" if sel else "disabled"
        one = "normal" if len(sel) == 1 else "disabled"
        self.add_btn.config(state=on)
        self.watch_btn.config(state="normal" if len(sel) == 1 and sel[0]["match"]
                              else "disabled")
        self.choose_btn.config(state=one)
        self.genq_btn.config(state="normal" if any(r["own"] in ("have", "maybe") for r in sel)
                             else "disabled")
        self.search_btn.config(state="disabled" if self.searching else "normal")

    # ------------------------------------------------------ library flags ---
    def refresh_library(self, top=False):
        """Re-read the library and the Downloads queue; re-flag every row.
        Listing the library folder runs off the Tk thread (app.run_bg); the
        rows are flagged when it is done."""
        lib = self.app.library()
        self.app.run_bg(lambda report: LibraryIndex.from_folder(lib),
                        lambda index: self._flag_rows(index, top),
                        lambda err: self.status.config(
                            text=f"Couldn't read the library: {err}"))

    def _flag_rows(self, index, top=False):
        self.index = index
        queued = getattr(self.app, "queued_songs", lambda: [])()
        qidx = LibraryIndex()
        for artist, title in queued:
            qidx.add(f"{artist} - {title}", artist, title)
        for r in self.rows:
            r["own"], r["own_name"] = self.index.lookup(r["artist"], r["title"])
            r["queued"] = bool(qidx.items) and qidx.lookup(r["artist"], r["title"])[0] == "have"
        self.refill(top=top)

    def library_text(self, r):
        if r["own"] == "have":
            return "✓ In library"
        if r["own"] == "maybe":
            return f"~ Maybe: {r['own_name']}"
        if r["queued"]:
            return "In Downloads queue"
        return ""

    def video_text(self, r):
        m = r["match"]
        if m:
            return m["title"] + (f"  ({m['channel']})" if m.get("channel") else "")
        return {"busy": "Looking...", "none": "No video found",
                "err": "Search failed (select to retry)"}.get(r["vstate"], "")

    def values(self, r):
        m = r["match"]
        return (r["rank"], r["artist"], r["title"], r["year"], self.library_text(r),
                self.video_text(r), fmt_len((m or {}).get("duration") or r["length"]),
                ("Picked" if r.get("chosen") else m["confidence"]) if m else "")

    def tags(self, r):
        if r["own"] == "have":
            return ("have",)
        if r["own"] == "maybe":
            return ("maybe",)
        if r["queued"]:
            return ("queued",)
        if r["vstate"] in ("none", "err"):
            return ("bad",)
        return ()

    def visible(self, r):
        if self.hide_owned.get() and r["own"] == "have":
            return False
        q = self.filter.get().strip()
        if not q:
            return True
        if getattr(self, "_filter", (None, None))[0] != q:
            self._filter = (q, Filter(q, {k: v[0] for k, v in FIELDS.items()}, _hay))
        return self._filter[1].match(r)

    def tooltip(self, iid, col):
        """Hover text: the library song a row matched (exact or maybe)."""
        r = self.row(int(iid)) if iid.isdigit() else None
        if not r:
            return ""
        if r["own"] in ("have", "maybe") and r["own_name"]:
            kind = "In your library as" if r["own"] == "have" else "Maybe in your library as"
            return f"{kind}:\n{r['own_name']}"
        if col == "video" and r["match"]:
            m = r["match"]
            return f"{m['title']}\n{m.get('channel', '')}  ({m.get('why', '')})".strip()
        return ""

    def refill(self, top=False):
        sel = set(self.tree.selection())
        self.tree.delete(*self.tree.get_children())
        for r in self.rows:
            if self.visible(r):
                iid = str(r["key"])
                self.tree.insert("", "end", iid=iid, values=self.values(r), tags=self.tags(r))
        keep = [i for i in sel if self.tree.exists(i)]
        if keep:
            self.tree.selection_set(keep)
        if top:                              # a new list: show its first song
            self.tree.yview_moveto(0)
            kids = self.tree.get_children()
            if kids:
                self.tree.see(kids[0])
        self.update_buttons()

    def show(self, r):
        iid = str(r["key"])
        if self.tree.exists(iid):
            self.tree.item(iid, values=self.values(r), tags=self.tags(r))
        if r in self.selected():
            self.update_buttons()

    # ----------------------------------------------------------- search ---
    def search(self):
        if self.searching:
            return
        source = self.source_key()
        needs_key = next(s[2] for s in SOURCES if s[1] == source)
        key = settings.get("lastfm_key") or ""
        if needs_key == "lastfm" and not key and not self.ask_key():
            self.status.config(text="That list needs a Last.fm key.")
            return
        if needs_key == "listenbrainz" and not self.lb_token():
            if not self.ask_lb_token(then_search=True):
                self.status.config(text="That list needs your ListenBrainz user token.")
            return
        if source == "usdb":
            from .credentials import has_valid_login
            if not has_valid_login("usdb"):
                self.status.config(text="Searching USDB needs your USDB login "
                                        "(USDB login...).")
                return
            if not self.param_value():
                self.status.config(text="Type an artist or a title to look for on USDB.")
                return
        key = self.lb_token() if needs_key == "listenbrainz" else settings.get("lastfm_key") or ""
        value, limit = self.param_value(), int(self.count.get() or 100)
        self.searching = True
        self.generation += 1
        gen = self.generation
        self.urgent, self.busy = [], None
        self.status.config(text="Searching...")
        self.update_buttons()

        def done(rows):
            self.searching = False
            if gen != self.generation:
                return
            self.set_rows(rows, charts.tag_genre(value) if source == "lf_tag" else "")
            self.status.config(text=f"{len(rows)} songs - {self.summary()}")

        def failed(err):
            self.searching = False
            self.status.config(text=f"Search failed: {charts.friendly(err)}")
            self.update_buttons()
        self.app.run_bg(lambda report: fetch_rows(source, value, limit, key, report),
                        done, failed, progress=lambda t: self.status.config(text=t))

    def set_rows(self, rows, genre=""):
        self.rows = []
        for r in rows:
            self.rows.append(dict(r, genre=r.get("genre") or genre, key=self.next_key, own="", own_name="", queued=False,
                                  match=None, cands=[], vstate="", chosen=False,
                                  add=False))
            self.next_key += 1
        self.tree.selection_remove(*self.tree.selection())   # the old list's rows are gone
        self.refresh_library(top=True)
        self.pump_matcher()

    def summary(self):
        have = sum(r["own"] == "have" for r in self.rows)
        maybe = sum(r["own"] == "maybe" for r in self.rows)
        return f"{have} in your library" + (f", {maybe} maybe" if maybe else "")

    # ---------------------------------------------------- video matching ---
    def selection_changed(self):
        sel = self.selected()
        want = [r for r in sel if r["match"] is None and r["vstate"] in ("", "err")]
        for r in reversed(want[:5]):         # clicked songs jump the queue
            if r in self.urgent:
                self.urgent.remove(r)
            self.urgent.insert(0, r)
            r["vstate"] = ""
        self.update_buttons()
        self.pump_matcher()

    def next_lookup(self):
        while self.urgent:
            r = self.urgent.pop(0)
            if r in self.rows and r["match"] is None and r["vstate"] != "busy":
                return r
        if not self.background.get():
            return None
        return next((r for r in self.rows if r["match"] is None and not r["vstate"]
                     and r["own"] != "have" and self.visible(r)), None)

    def pump_matcher(self):
        if self.busy is not None:
            return
        r = self.next_lookup()
        if r is None:
            return
        self.busy, gen = r, self.generation
        r["vstate"] = "busy"
        self.show(r)

        def done(m):
            self.busy = None
            try:
                if gen == self.generation and r in self.rows:
                    r["cands"], r["match"], r["chosen"] = (m["candidates"], m["best"],
                                                           m["chosen"])
                    r["vstate"] = "" if m["best"] else "none"
                    self.show(r)
                    if r["add"]:
                        r["add"] = False
                        name = f"{r['artist']} - {r['title']}"
                        if not m["best"]:
                            self.status.config(text=f"No video found for {name}: try "
                                               "Choose Video...")
                        elif self.queue([r]):
                            self.status.config(text=f"Added {name} to Song Downloads.")
            finally:                         # an error must never stop the lookups
                self.root.after(150, self.pump_matcher)

        def failed(err):
            from .sources.video import BOT_CHECK, BotCheck
            self.busy = None
            if r in self.rows:
                r["vstate"] = "err"
                r["add"] = False
                self.show(r)
                self.status.config(text=f"YouTube search failed: {charts.friendly(err)}")
            if isinstance(err, BotCheck):    # throttled: stop the background lookups
                self.background.set(False)
                self.urgent.clear()
                self.status.config(text="Video lookups stopped: " + BOT_CHECK)
                return
            self.root.after(2000, self.pump_matcher)    # wait a bit after an error
        self.app.run_bg(lambda report: ytmatch.find(r["artist"], r["title"], r["length"]),
                        done, failed)

    # ---------------------------------------------------------- actions ---
    def add_to_downloads(self):
        from tkinter import messagebox
        sel = self.selected()
        have = [r for r in sel if r["own"] == "have"]
        sel = [r for r in sel if r["own"] != "have" and not r["queued"]]
        maybe = [r for r in sel if r["own"] == "maybe"]
        if maybe:
            names = "\n".join(f"{r['artist']} - {r['title']}  (you have: {r['own_name']})"
                              for r in maybe[:10])
            if not messagebox.askyesno(
                    "Maybe in the library",
                    f"These look like songs you already have:\n\n{names}\n\n"
                    "Add them to Downloads anyway?", parent=self.root):
                sel = [r for r in sel if r["own"] != "maybe"]
        replaced = self.replace_videos(have)
        ready = [r for r in sel if r["match"]]
        later = [r for r in sel if not r["match"] and r["vstate"] != "none"]
        missing = [r for r in sel if not r["match"] and r["vstate"] == "none"]
        added = self.queue(ready)
        for r in later:                     # added as soon as a video is found
            r["add"] = True
            if r not in self.urgent:
                self.urgent.append(r)
            if r["vstate"] == "err":
                r["vstate"] = ""
        self.pump_matcher()
        bits = [f"Added {added} to Song Downloads"]
        if later:
            bits.append(f"{len(later)} more once their video is found")
        if replaced:
            bits.append(f"{replaced} library song(s) get the video chosen here")
        if len(have) > replaced:
            bits.append(f"{len(have) - replaced} already in the library (to give one a "
                        "new video: pick it with Choose Video..., then Add to Downloads)")
        if missing:
            bits.append(f"{len(missing)} without a video (Choose Video...)")
        self.status.config(text=", ".join(bits) + ".")

    def replace_videos(self, rows):
        """Songs already in the library: offer to swap their video for the one
        chosen here (Song Downloads keeps the music and chart and sets
        #VIDEOGAP).  -> how many were queued."""
        from tkinter import messagebox

        from . import library
        lib = self.app.library()
        rows = [r for r in rows if r["match"] and r["own_name"] and lib]
        if not rows or not hasattr(self.app, "queue_repair"):
            return 0
        names = "\n".join(f"{r['own_name']}:  {r['match'].get('title', '')}" for r in rows[:10])
        if len(rows) > 10:
            names += f"\n... and {len(rows) - 10} more"
        if not messagebox.askyesno(
                "Already in the library",
                f"These songs are already in your library:\n\n{names}\n\nReplace their "
                "video with the one chosen here? The music and UltraStar files stay as "
                "they are, #VIDEOGAP is set so the new video fits the music, and the old "
                "video goes to the Recycle Bin.", parent=self.root):
            return 0
        n = 0
        for r in rows:
            e = library.read_song(os.path.join(lib, r["own_name"]))
            n += bool(self.app.queue_repair(e, ["video"], r["match"]["url"]))
        return n

    def queue(self, rows):
        """Send rows that have a video to the Downloads queue. -> how many went."""
        n = 0
        for r in rows:
            if not r["match"]:
                continue
            extra = {"usdb_id": r["usdb_id"]} if r.get("usdb_id") else {}
            if not r.get("chosen"):
                extra["auto"] = True     # picked by the search: may give way to the next match
            if self.app.queue_download(r["match"]["url"], r["artist"], r["title"],
                                       r.get("year", ""), r.get("genre", ""), **extra):
                n += 1
            r["queued"] = True               # added now, or was in the queue already
            self.show(r)
        return n

    def watch(self):
        """Play the song's video in the app's own player window."""
        sel = self.selected()
        if len(sel) == 1 and sel[0]["match"]:
            r = sel[0]
            self.play(r["match"], f"{r['artist']} - {r['title']}")

    def play(self, cand, name):
        from .videoplayer import show_video
        try:
            show_video(self.app, cand["url"], name)
        except Exception as e:                  # noqa: BLE001 - shown to the user
            self.status.config(text=f"Can't play the video: {e}")

    def add_to_generator(self):
        """Songs already in the library -> the UltraStar Generator queue.
        The song folders are read (and the one-off .bak copies made) in
        app.run_bg, off the Tk thread."""
        from . import library
        from .fileio import keep_original
        lib = self.app.library()
        names = [r["own_name"] for r in self.selected()
                 if r["own"] in ("have", "maybe") and r["own_name"] and lib]

        def work(report):
            got, missing = [], 0
            for name in names:
                e = library.read_song(os.path.join(lib, name))
                if not e.mp3:
                    missing += 1
                    continue
                keep_original(e.chart)
                got.append(e)
            return got, missing

        def done(res):
            got, missing = res
            n = sum(bool(self.app.generate(e, show=False)) for e in got)
            msg = f"Added {n} library song(s) to the UltraStar Generator queue"
            if missing:
                msg += f"; {missing} have no music (Inventory > Repair)"
            self.status.config(text=msg + ". Songs not in the library need Add to Downloads.")
        self.app.run_bg(work, done, lambda err: self.status.config(
            text=f"Couldn't add them: {err}"))

    def choose(self):
        sel = self.selected()
        if len(sel) != 1:
            return
        r = sel[0]
        if not r["cands"] and r["vstate"] != "busy":
            self.status.config(text="Looking for videos first...")
            self.urgent.insert(0, r)
            self.pump_matcher()
            return
        VideoChooser(self, r)

    def use_video(self, r, cand):
        ytmatch.choose(r["artist"], r["title"], cand)
        r["match"], r["chosen"], r["vstate"] = cand, True, ""
        self.show(r)
        self.update_buttons()

    def popup(self, e):
        from .widgets import popup_target
        if not popup_target(self.tree, e):
            return
        self.menu.delete(0, "end")
        self.update_buttons()
        st = lambda b: "disabled" if str(b.cget("state")) == "disabled" else "normal"  # noqa
        self.menu.add_command(label="Select All", accelerator="Ctrl+A",
                              command=self.select_all)
        self.menu.add_separator()
        self.menu.add_command(label="Add to Downloads", command=self.add_to_downloads)
        self.menu.add_command(label="Add to Generator Queue", command=self.add_to_generator,
                              state=st(self.genq_btn))
        self.menu.add_separator()
        self.menu.add_command(label="Watch", command=self.watch, accelerator="Enter",
                              state=st(self.watch_btn))
        self.menu.add_command(label="Choose Video...", command=self.choose,
                              state=st(self.choose_btn))
        try:
            self.menu.tk_popup(e.x_root, e.y_root)
        finally:
            self.menu.grab_release()


class VideoChooser:
    """Pick another of the search results for one song."""

    def __init__(self, tab, r):
        import tkinter as tk
        from tkinter import ttk
        self.tab, self.r = tab, r
        w = self.win = tk.Toplevel(tab.root)
        w.title(f"Video for {r['artist']} - {r['title']}")
        w.transient(tab.root)
        f = ttk.Frame(w, padding=12)
        f.pack(fill="both", expand=True)
        cols = (("title", "Video", 340), ("channel", "Channel", 160),
                ("length", "Length", 60), ("score", "Score", 60), ("why", "Why", 260))
        self.tree = ttk.Treeview(f, columns=[c[0] for c in cols], show="headings",
                                 selectmode="browse", height=8)
        for key, title, width in cols:
            self.tree.heading(key, text=title)
            self.tree.column(key, width=width, stretch=key in ("title", "why"))
        from .widgets import align_headings
        align_headings(self.tree)
        self.tree.pack(fill="both", expand=True)
        for i, c in enumerate(r["cands"]):
            self.tree.insert("", "end", iid=str(i), values=(
                c["title"], c.get("channel", ""), fmt_len(c.get("duration") or 0),
                c.get("score", ""), c.get("why", "")))
        cur = next((i for i, c in enumerate(r["cands"])
                    if r["match"] and c["url"] == r["match"]["url"]), None)
        if cur is not None:
            self.tree.selection_set(str(cur))
        from .widgets import list_keys
        list_keys(self.tree, on_activate=self.use)          # Enter / double-click
        w.bind("<Escape>", lambda e: w.destroy())
        b = ttk.Frame(f)
        b.pack(fill="x", pady=(10, 0))
        ttk.Button(b, text="Use This Video", style="Accent.TButton",
                   command=self.use).pack(side="left")
        ttk.Button(b, text="Watch", command=self.watch).pack(side="left", padx=(8, 0))
        ttk.Button(b, text="Cancel", command=w.destroy).pack(side="right")

    def cand(self):
        sel = self.tree.selection()
        return self.r["cands"][int(sel[0])] if sel else None

    def watch(self):
        c = self.cand()
        if c:
            self.tab.play(c, f"{self.r['artist']} - {self.r['title']}")

    def use(self):
        c = self.cand()
        if c:
            self.tab.use_video(self.r, c)
            self.win.destroy()
