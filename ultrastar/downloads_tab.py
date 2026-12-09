"""The "Song Downloads" tab: a queue of YouTube links, each made into a song
folder (video, MP3, silent MP4, cover) and, optionally, an UltraStar chart
with the UltraStar Generator tab's settings.  Songs run one at a time in a
worker process (batch.process_item); an existing song folder is skipped."""
import os
import shutil

from . import batch
from .library import song_name
from .sources import songinfo, video
from .widgets import trim_log
from .worker import Job

COLS = (("artist", "Artist", 170), ("title", "Title", 220), ("year", "Year", 54),
        ("genre", "Genre", 100), ("status", "Status", 230), ("url", "Link", 260))
FINISHED = ("done", "skipped")


class DownloadsTab:
    def __init__(self, parent, app):
        import tkinter as tk
        from tkinter import ttk

        from . import theme
        self.app, self.root, self.theme = app, app.root, theme
        self.items = []            # dicts: key, url, artist, title, state, status
        self.next_key = 1
        self.job = Job(target=batch.TARGET)
        self.current = None
        self.running = False
        self.adding = False

        f = ttk.Frame(parent, padding=(2, 12, 2, 2))
        f.pack(fill="both", expand=True)
        add = ttk.LabelFrame(f, text=" YouTube links (one per line) ",
                             style="Card.TLabelframe", padding=(12, 6, 12, 10))
        add.pack(fill="x")
        add.columnconfigure(0, weight=1)
        self.links = tk.Text(add, height=4, wrap="none")
        theme.style_text(self.links)
        self.links.grid(row=0, column=0, rowspan=2, sticky="nsew")
        self.add_btn = ttk.Button(add, text="Add to Queue", style="Accent.TButton",
                                  command=self.add_links)
        self.add_btn.grid(row=0, column=1, sticky="new", padx=(10, 0))
        ttk.Button(add, text="Paste", command=self.paste).grid(
            row=1, column=1, sticky="new", padx=(10, 0), pady=(6, 0))
        self.gen = tk.BooleanVar(value=True)
        ttk.Checkbutton(add, text="Generate UltraStar File after downloading "
                        "(uses the UltraStar Generator tab's settings)",
                        variable=self.gen).grid(row=2, column=0, sticky="w", pady=(8, 0))
        self.use_usdb = tk.BooleanVar(value=True)
        usdb_cb = ttk.Checkbutton(add, text="Use the USDB chart when USDB has the song "
                                  "(needs your USDB login)", variable=self.use_usdb)
        usdb_cb.grid(row=3, column=0, sticky="w", pady=(4, 0))
        self.usdb_cb = usdb_cb
        self.usdb_login_changed()
        login = ttk.Frame(add)
        login.grid(row=4, column=0, sticky="w", pady=(4, 0))
        ttk.Label(login, text="Use my YouTube login from").pack(side="left")
        self.cookie_choice = tk.StringVar(value=self.cookie_label())
        cb = ttk.Combobox(login, textvariable=self.cookie_choice, state="readonly", width=9,
                          values=["Off"] + list(video.COOKIE_BROWSERS.values()))
        cb.pack(side="left", padx=(6, 0))
        cb.bind("<<ComboboxSelected>>", lambda e: self.cookie_changed())
        self.cookie_cb = cb
        from .widgets import Tooltip
        Tooltip(cb, "Only when YouTube says \"Sign in to confirm you're not a bot\":\n"
                    "the app then asks YouTube with the login of the browser you pick here\n"
                    "(your Google account; nothing is stored by the app). Firefox works best:\n"
                    "Chrome and Edge lock and encrypt their login on Windows while they run.\n"
                    "Sign in to YouTube in that browser first.")
        from .widgets import Tooltip
        Tooltip(usdb_cb, "Looks the song up on usdb.animux.de with your own login (Music "
                         "Search > USDB login...).\nWhen it is there, its hand-made chart is "
                         "used and the video it was timed to is downloaded;\notherwise the "
                         "UltraStar file is generated as before.")

        qf = ttk.LabelFrame(f, text=" Queue ", style="Card.TLabelframe", padding=6)
        qf.pack(fill="both", expand=True, pady=(10, 0))
        self.tree = ttk.Treeview(qf, columns=[c[0] for c in COLS], show="headings",
                                 selectmode="extended", height=8)
        for key, title, width in COLS:
            self.tree.heading(key, text=title)
            self.tree.column(key, width=width, stretch=key != "status")
        from .widgets import align_headings
        align_headings(self.tree)
        sb = ttk.Scrollbar(qf, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.tree.pack(side="left", fill="both", expand=True)
        self.tree.bind("<<TreeviewSelect>>", lambda e: self.update_buttons())
        self.tree.bind("<Button-3>", self.popup)
        self.tree.bind("<Button-2>", self.popup)            # macOS
        self.style_tags()

        btns = ttk.Frame(f)
        btns.pack(fill="x", pady=(8, 8))
        self.start_btn = ttk.Button(btns, text="Start", style="Accent.TButton",
                                    command=self.start)
        self.start_btn.pack(side="left")
        self.stop_btn = ttk.Button(btns, text="Stop", command=self.stop, state="disabled")
        self.stop_btn.pack(side="left", padx=(8, 0))
        ttk.Separator(btns, orient="vertical").pack(side="left", fill="y", padx=14)
        self.edit_btn = ttk.Button(btns, text="Edit Artist/Title...", command=self.edit)
        self.edit_btn.pack(side="left")
        self.remove_btn = ttk.Button(btns, text="Remove", command=self.remove)
        self.remove_btn.pack(side="left", padx=(8, 0))
        self.retry_btn = ttk.Button(btns, text="Retry Failed", command=self.retry)
        self.retry_btn.pack(side="left", padx=(8, 0))
        self.clear_btn = ttk.Button(btns, text="Clear Finished", command=self.clear_finished)
        self.clear_btn.pack(side="left", padx=(8, 0))
        self.genq_btn = ttk.Button(btns, text="Add to Generator Queue",
                                   command=self.add_to_generator)
        self.genq_btn.pack(side="left", padx=(8, 0))
        self.status = ttk.Label(btns, text="", style="Status.TLabel")
        self.status.pack(side="right")

        lf = ttk.LabelFrame(f, text=" Log ", style="Card.TLabelframe", padding=6)
        lf.pack(fill="both", expand=True)
        self.logbox = tk.Text(lf, height=8, wrap="word")
        lsb = ttk.Scrollbar(lf, orient="vertical", command=self.logbox.yview)
        self.logbox.configure(yscrollcommand=lsb.set)
        lsb.pack(side="right", fill="y", padx=(4, 0))
        self.logbox.pack(side="left", fill="both", expand=True)
        theme.style_text(self.logbox)
        self.menu = tk.Menu(self.root, tearoff=0)
        # Ctrl+A all, Delete removes, Enter / double-click edits the artist/title
        from .widgets import list_keys
        self.select_all = list_keys(
            self.tree, on_change=self.update_buttons,
            on_delete=lambda: self.when_enabled(self.remove_btn, self.remove),
            on_activate=lambda: self.when_enabled(self.edit_btn, self.edit))
        self.update_buttons()
        self.root.after(200, self.poll)

    # ---------------------------------------------------------- helpers ---
    def style_tags(self):
        p = self.theme.palette()
        self.tree.tag_configure("done", foreground=p["ok"])
        self.tree.tag_configure("failed", foreground=p["err"])
        self.tree.tag_configure("stopped", foreground=p["err"])
        self.tree.tag_configure("skipped", foreground=p["gold"])
        self.tree.tag_configure("working", foreground=p["accent"])

    def restyle(self):
        self.theme.style_text(self.logbox)
        self.theme.style_text(self.links)
        self.style_tags()

    def log(self, msg):
        msg = str(msg)
        tag = ("err" if msg.startswith(("ERROR", "WARNING", "Traceback")) else
               "ok" if msg.startswith(("Finished", "Wrote", "Done")) else
               "muted" if msg.startswith("-" * 10) else ())
        self.logbox.insert("end", msg + "\n", tag)
        trim_log(self.logbox)
        self.logbox.see("end")

    def item(self, key):
        return next((i for i in self.items if i["key"] == key), None)

    def show(self, it):
        values = (it["artist"], it["title"], it.get("year", ""), it.get("genre", ""),
                  it["status"], it["url"])
        iid = str(it["key"])
        if self.tree.exists(iid):
            self.tree.item(iid, values=values, tags=(it["state"],))
        else:
            self.tree.insert("", "end", iid=iid, values=values, tags=(it["state"],))
        self.changed()

    def changed(self):
        """The queue changed: the main window saves it shortly (queuestate.py)."""
        f = getattr(self.app, "queues_changed", None)
        if f:
            f()

    def set_state(self, it, state, status):
        it["state"], it["status"] = state, status
        self.show(it)

    def selected(self):
        return [self.item(int(i)) for i in self.tree.selection() if self.item(int(i))]

    def running_now(self):
        return self.running or self.job.running()

    def update_buttons(self):
        self.changed()                     # removals, Start/Stop...
        sel = self.selected()
        busy = self.running_now()
        idle_sel = [i for i in sel if i["state"] != "working"]
        self.start_btn.state(["disabled"] if busy or not any(
            i["state"] == "waiting" for i in self.items) else ["!disabled"])
        self.stop_btn.state(["!disabled"] if busy else ["disabled"])
        self.edit_btn.state(["!disabled"] if len(idle_sel) == 1 and
                            idle_sel[0]["state"] != "done" else ["disabled"])
        self.remove_btn.state(["!disabled"] if idle_sel else ["disabled"])
        self.retry_btn.state(["!disabled"] if any(
            i["state"] in ("failed", "stopped", "skipped") for i in self.items)
            else ["disabled"])
        self.clear_btn.state(["!disabled"] if any(
            i["state"] in FINISHED for i in self.items) else ["disabled"])
        self.add_btn.state(["disabled"] if self.adding else ["!disabled"])
        # no disk here (this runs on every selection change): whether the
        # song still has its music is checked when the button is pressed
        self.genq_btn.state(["!disabled"] if any(i["state"] in FINISHED for i in sel)
                            else ["disabled"])

    def song_entry(self, it):
        """The library song a finished item made (or repaired), or None."""
        from .library import read_song
        lib = self.app.library()
        folder = it.get("repair") or (lib and os.path.join(lib, song_name(it["artist"],
                                                                          it["title"])))
        if not folder or not os.path.isdir(folder):
            return None
        e = read_song(folder)
        return e if e.mp3 else None

    def add_to_generator(self):
        """Generate the selected finished songs (again) on the Generator tab.
        Reading the song folders and the one-off .bak copies run off the Tk
        thread (app.run_bg)."""
        from .fileio import keep_original
        items = [it for it in self.selected() if it["state"] in FINISHED]

        def work(report):
            got = []
            for it in items:
                e = self.song_entry(it)
                if e is not None:
                    keep_original(e.chart)
                    got.append(e)
            return got

        def done(entries):
            n = sum(bool(self.app.generate(e, show=False)) for e in entries)
            self.status.config(text=f"Added {n} song(s) to the UltraStar Generator queue"
                               if n else "None of the selected songs has its music in the "
                               "library.")
        if not items:
            self.status.config(text="Select finished songs to generate them.")
            return
        self.app.run_bg(work, done, lambda err: self.status.config(
            text=f"Couldn't add them: {err}"))

    def when_enabled(self, btn, fn):
        """A key that does what a button does, only when the button would."""
        self.update_buttons()
        if btn.instate(["!disabled"]):
            fn()

    def popup(self, e):
        from .widgets import popup_target
        if not popup_target(self.tree, e):
            return
        self.update_buttons()
        m = self.menu
        m.delete(0, "end")
        m.add_command(label="Select All", accelerator="Ctrl+A", command=self.select_all)
        m.add_separator()
        for text, btn, cmd, acc in (
                ("Edit Artist/Title...", self.edit_btn, self.edit, "Enter"),
                ("Remove", self.remove_btn, self.remove, "Del"),
                ("Retry Failed", self.retry_btn, self.retry, ""),
                ("Add to Generator Queue", self.genq_btn, self.add_to_generator, "")):
            m.add_command(label=text, command=cmd, accelerator=acc,
                          state="disabled" if btn.instate(["disabled"]) else "normal")
        try:
            m.tk_popup(e.x_root, e.y_root)
        finally:
            m.grab_release()

    # ------------------------------------------------------------- add ---
    def paste(self):
        try:
            text = self.root.clipboard_get()
        except Exception:
            return
        cur = self.links.get("1.0", "end").strip()
        self.links.insert("end", ("\n" if cur else "") + text.strip())

    def add_links(self):
        from tkinter import messagebox
        urls = [u.strip() for u in self.links.get("1.0", "end").split() if u.strip()]
        urls = [u for u in urls if u.startswith(("http://", "https://"))]
        if not urls:
            self.status.config(text="Paste one or more YouTube links first.")
            return
        jobs = []
        for u in urls:
            whole = False
            if video.has_playlist(u):
                if video.is_playlist_only(u):
                    whole = True
                else:
                    ans = messagebox.askyesnocancel(
                        "Playlist link", f"This link is part of a playlist:\n\n{u}\n\n"
                        "Yes: add every video in the playlist\nNo: add just this video",
                        parent=self.root)
                    if ans is None:
                        continue
                    whole = ans
            jobs.append((u, whole))
        if not jobs:
            return
        self.links.delete("1.0", "end")
        self.adding = True
        self.update_buttons()
        self.status.config(text="Reading the links...")
        errors = []

        def work(report):
            found = []
            for n, (u, whole) in enumerate(jobs, 1):
                report(f"Reading link {n}/{len(jobs)}...")
                try:
                    found += video.list_entries(u, playlist=whole)
                except Exception as e:
                    errors.append(f"{u}: {e}")
            return found

        def done(found):
            self.adding = False
            for err in errors:
                self.log(f"ERROR: couldn't read {err}")
            added = sum(self.add_entry(e) for e in found)
            self.status.config(text=f"Added {added} video(s)" +
                               (f", {len(errors)} link(s) failed" if errors else ""))
            self.update_buttons()

        def failed(err):
            self.adding = False
            self.log(f"ERROR: {err}")
            self.status.config(text="Couldn't read the links")
            self.update_buttons()
        self.app.run_bg(work, done, failed, progress=lambda t: self.status.config(text=t))

    @staticmethod
    def cookie_label():
        return video.COOKIE_BROWSERS.get(video.cookie_browser(), "Off")

    def cookie_changed(self):
        """Remember which browser's YouTube login to use ("" = none)."""
        from . import settings
        label = self.cookie_choice.get()
        key = next((k for k, v in video.COOKIE_BROWSERS.items() if v == label), "")
        settings.put(video.COOKIE_SETTING, key)
        self.log("YouTube login: " + (f"from {label} (your Google account) from now on"
                                      if key else "off"))

    def usdb_login_changed(self):
        """The USDB tick box works only once a USDB login has signed in."""
        from .credentials import has_valid_login
        self.usdb_cb.state(["!disabled"] if has_valid_login("usdb") else ["disabled"])

    def add_entry(self, e, artist=None, title=None, year="", genre="", usdb_id=None,
                  auto_video=False):
        """Queue one video ({"url", "title", "uploader"}). -> 1 if added.
        artist/title name the song (Music Search knows them); else they are
        guessed from the video's title.  Year/genre not given are looked up
        online in the background (shown in the queue, written to the MP3)."""
        if any(i["url"] == e["url"] and i["state"] != "done" for i in self.items):
            return 0
        if not (artist and title):
            artist, title = video.artist_title_from_video(e.get("title", ""),
                                                          e.get("uploader", ""))
        it = {"key": self.next_key, "url": e["url"], "artist": artist, "title": title,
              "year": str(year or ""), "genre": genre or "",
              "video_title": e.get("title", ""), "state": "waiting", "status": "Waiting",
              "usdb_id": usdb_id}
        if auto_video:          # found by a search, not picked: batch may try the next match
            it["auto_video"] = True
        self.next_key += 1
        self.items.append(it)
        self.check_exists(it)
        if not artist or not title:
            self.set_state(it, "failed", "Needs Artist/Title (Edit...)")
        else:
            self.show(it)
            self.fill_year_genre(it)
        return 1

    def fill_year_genre(self, it):
        """Look up a queued song's missing year/genre (iTunes / MusicBrainz)."""
        if (it["year"] and it["genre"]) or it["state"] != "waiting":
            return
        artist, title = it["artist"], it["title"]

        def done(info):
            if (it["artist"], it["title"]) != (artist, title):
                return                       # renamed meanwhile
            it["year"] = it["year"] or info.get("year", "")
            it["genre"] = it["genre"] or info.get("genre", "")
            if it in self.items:
                self.show(it)
        self.app.run_bg(lambda report: songinfo.lookup(artist, title), done,
                        lambda err: None)

    def add_repair(self, entry, need, url=""):
        """Queue a library song to have its video and/or music ("video", "mp3")
        downloaded again (Inventory > Repair / Replace Video, Music Search).
        url: the video to use; blank = the one Music Search would pick
        (sources/ytmatch.py), found when the item runs.  -> 1 if added."""
        if any(i.get("repair") == entry.folder and i["state"] not in FINISHED + ("failed",)
               for i in self.items):
            return 0
        what = " + ".join({"video": "video", "mp3": "music"}[n] for n in need)
        if url and list(need) == ["video"]:
            what = "new video"
        it = {"key": self.next_key, "url": url or "(finds the video)", "artist": entry.artist,
              "title": entry.title, "year": entry.year, "genre": entry.genre,
              "repair": entry.folder, "need": list(need), "repair_url": url,
              "state": "waiting", "status": f"Waiting (repair: {what})"}
        self.next_key += 1
        self.items.append(it)
        self.show(it)
        self.log(f"Repair queued: {os.path.basename(entry.folder)} ({what})")
        return 1

    def queued_songs(self):
        """(artist, title) of every song in the queue that isn't finished."""
        return [(i["artist"], i["title"]) for i in self.items if i["state"] != "done"]

    def check_exists(self, it):
        if it.get("repair"):
            return False                     # a repair works on the existing folder
        lib = self.app.library()
        if lib and it["artist"] and it["title"] and \
                os.path.exists(os.path.join(lib, song_name(it["artist"], it["title"]))):
            self.set_state(it, "skipped", "Skipped: already in the library")
            self.log(f"WARNING: {song_name(it['artist'], it['title'])} is already in the "
                     "library; it won't be downloaded again. To use this video instead, "
                     "select the song on the UltraStar Inventory tab and press Replace "
                     "Video... (or Add to Downloads on Music Search).")
            return True
        return False

    # ----------------------------------------------------------- queue ---
    def edit(self):
        from .inventory_tab import ask_artist_title
        sel = [i for i in self.selected() if i["state"] not in ("working", "done")]
        if len(sel) != 1:
            return
        it = sel[0]
        got = ask_artist_title(self.root, "Edit Artist/Title", it["artist"], it["title"])
        if not got:
            return
        if tuple(got) != (it["artist"], it["title"]):
            it["year"] = it["genre"] = ""        # another song: look them up again
        it["artist"], it["title"] = got
        if not self.check_exists(it):
            self.set_state(it, "waiting", "Waiting")
            self.fill_year_genre(it)
        self.update_buttons()

    def remove(self):
        for it in self.selected():
            if it["state"] != "working":
                self.items.remove(it)
                self.tree.delete(str(it["key"]))
        self.update_buttons()

    def retry(self):
        for it in self.items:
            if it["state"] in ("failed", "stopped", "skipped") and it["artist"] and it["title"]:
                if not self.check_exists(it):
                    self.set_state(it, "waiting", "Waiting")
        self.update_buttons()

    def clear_finished(self):
        for it in [i for i in self.items if i["state"] in FINISHED]:
            self.items.remove(it)
            self.tree.delete(str(it["key"]))
        self.update_buttons()

    def start(self):
        from tkinter import messagebox
        if self.running_now():
            return
        if self.app.editor_running():
            messagebox.showinfo("UltraStar Song Manager", "A song is being generated on the "
                                "UltraStar Generator tab. Start the downloads when it has "
                                "finished.", parent=self.root)
            return
        if not self.app.library():
            self.status.config(text="Pick the song library folder first.")
            return
        self.running = True
        self.log("-" * 60)
        self.next_item()

    def next_item(self):
        it = next((i for i in self.items if i["state"] == "waiting"), None)
        if it is None or not self.running:
            self.running, self.current = False, None
            self.status.config(text="Queue finished")
            self.update_buttons()
            return
        if self.check_exists(it):
            return self.root.after(10, self.next_item)
        opts = None
        if self.gen.get():
            try:
                opts = self.app.options()
            except ValueError as e:
                self.log(f"ERROR: {e}")
                self.running = False
                self.update_buttons()
                return
        self.current = it
        self.set_state(it, "working", "Starting")
        job = {"url": it["url"], "artist": it["artist"], "title": it["title"],
               "year": it.get("year", ""), "genre": it.get("genre", ""),
               "library": self.app.library(), "key": it["key"],
               "generate": self.gen.get(), "opts": opts,
               "use_usdb": self.use_usdb.get() and self.usdb_cb.instate(["!disabled"]),
               "usdb_id": it.get("usdb_id")}
        if it.get("repair"):
            job.update(url=it.get("repair_url") or "", repair=it["repair"], need=it["need"])
        self.job.start(job)
        self.status.config(text=f"Working on {song_name(it['artist'], it['title'])}")
        self.update_buttons()

    def stop(self):
        self.running = False
        if self.job.running():
            self.status.config(text="Stopping...")
            self.root.update_idletasks()
            self.job.stop()
        self.update_buttons()

    def poll(self):
        try:
            for kind, text in self.job.poll():
                it = self.current
                if kind == "log":
                    if text.startswith(batch.STATUS):
                        if it:
                            self.set_state(it, "working", text[len(batch.STATUS):])
                    else:
                        if it and text.startswith(batch.LYRICS_WARN):
                            it["lyrics_warn"] = True
                        self.log(text)
                    continue
                if it is None:
                    continue
                if kind == "done":
                    res = str(text or "")
                    if res.startswith(batch.SKIPPED):
                        self.set_state(it, "skipped", "Skipped: " + res[len(batch.SKIPPED):])
                    elif it.get("repair"):
                        from .library import clear_issue
                        clear_issue(it["repair"])
                        self.set_state(it, "done", "Repaired" + (
                            " + new UltraStar file" if res.endswith(".txt") else ""))
                        self.log(f"Done: repaired {os.path.basename(it['repair'])}")
                    else:
                        self.set_state(it, "done", ("Done" if res.endswith(".txt")
                                                    else "Done (no UltraStar file)")
                                       + (" - lyrics may not fit this video"
                                          if it.get("lyrics_warn") else ""))
                        self.log(f"Done: {song_name(it['artist'], it['title'])}")
                elif kind == "stopped":
                    self.set_state(it, "stopped", "Stopped")
                    self.log("Stopped.")
                    lib = self.app.library()
                    shutil.rmtree(batch.work_dir(lib, it["key"]), ignore_errors=True)
                elif video.is_bot_check(text):
                    # YouTube is throttling this PC: more downloads now only make it
                    # last longer.  The song waits again; the queue pauses.
                    self.running = False
                    self.set_state(it, "waiting", "Waiting (YouTube bot check: try later)")
                    self.log("PAUSED: " + video.bot_check_text())
                    self.status.config(text="Paused: YouTube asked this PC to prove it isn't "
                                       "a bot. Press Start again in an hour or two.")
                else:
                    first = (text or "").strip().splitlines()[:1]
                    self.set_state(it, "failed", "Failed: " + (first[0] if first else "?")[:120])
                    self.log("ERROR: " + str(text))
                self.app.library_changed()
                self.current = None
                if self.running:
                    self.root.after(10, self.next_item)
                else:
                    if not video.is_bot_check(text if kind == "error" else ""):
                        self.status.config(text="")
                    self.update_buttons()
        except Exception as e:                  # never let the poll loop die
            self.log(f"ERROR: {e}")
        self.root.after(200, self.poll)

    def close(self):
        self.running = False
        self.job.stop()

    # ------------------------------------------ saved between app runs ---
    def queue_state(self):
        """The queue as it is saved between runs (queuestate.py)."""
        return {"running": bool(self.running), "generate": bool(self.gen.get()),
                "use_usdb": bool(self.use_usdb.get()),
                "items": [{k: v for k, v in i.items() if k != "opts"} for i in self.items]}

    def restore(self, state):
        """Put back the queue saved when the app last closed or crashed; the
        song that was being downloaded is queued again.  -> True when the
        queue was running then (resume() carries on with it)."""
        from . import queuestate
        if not isinstance(state, dict):
            return False
        self.gen.set(bool(state.get("generate", True)))
        self.use_usdb.set(bool(state.get("use_usdb", True)))
        items, again = queuestate.resumed(state.get("items"))
        for it in items:
            if not (it.get("url") and isinstance(it.get("key"), int)) or it.get(
                    "state") not in ("waiting", "done", "skipped", "failed", "stopped"):
                continue
            if self.item(it["key"]):
                continue
            it.setdefault("artist", "")
            it.setdefault("title", "")
            it.setdefault("status", "Waiting")
            self.items.append(it)
            self.next_key = max(self.next_key, it["key"] + 1)
            self.show(it)
        waiting = sum(i["state"] == "waiting" for i in self.items)
        self.resume_pending = bool(state.get("running")) and waiting > 0
        if waiting:
            self.log(f"Queue restored from last time: {waiting} song(s) waiting" +
                     (", including the one that was being downloaded when the app closed"
                      if again else "") + ".")
            if not self.resume_pending:
                self.status.config(text="Press Start to download the queue.")
        self.update_buttons()
        return self.resume_pending

    def resume(self):
        """Carry on with a restored queue that was running when the app closed."""
        if not getattr(self, "resume_pending", False):
            return
        self.resume_pending = False
        if self.running_now() or self.app.editor_running():
            self.status.config(text="Press Start to download the queue.")
            return
        self.log("Carrying on with the queue from last time (Stop pauses it).")
        self.start()
