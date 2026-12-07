"""Tkinter main window."""
import os
import shutil
import time

from .core import DEFAULT_OUT, LANGS, Options
from .library import song_name
from .metadata import clean_title, guess_artist_title
from .player import show_song_preview
from .preview import find_reference, show_editor
from .widgets import trim_log
from .worker import Job


def expected_chart(out_dir, mp3, artist, title):
    """Where a run with these settings writes its chart (same naming as
    pipeline.generate): <out>/<Artist - Title>/<Artist - Title>.txt.
    -> path, or None when there isn't enough to name it."""
    artist, title = (artist or "").strip(), (title or "").strip()
    mp3 = (mp3 or "").strip().strip('"')
    if (not artist or not title) and mp3 and os.path.isfile(mp3):
        g_artist, g_title = guess_artist_title(mp3)
        artist, title = artist or g_artist, title or g_title
    title = clean_title(artist, title)
    if not artist or not title or not (out_dir or "").strip():
        return None
    name = song_name(artist, title)              # pipeline.song_folder's rule
    return os.path.join(out_dir.strip(), name, name + ".txt")


def build_editor(parent, root, app):
    """The UltraStar Generator tab: song fields, settings, Generate/Stop, Chart
    Editor and Preview Song, and the log (the whole window before the tabs).
    -> namespace the other tabs use (load_song, generate, running, ...)."""
    import tkinter as tk
    from types import SimpleNamespace
    from tkinter import filedialog, ttk

    from . import theme
    job = Job()                  # generation runs in its own process
    run = {"t0": None, "out": None}
    v = {k: tk.StringVar() for k in ("mp3", "lyrics", "title", "artist", "out")}
    v["out"].set(app.library() or DEFAULT_OUT)
    lang = tk.StringVar(value="en")
    model = tk.StringVar(value="medium")
    demucs = tk.BooleanVar(value=True)
    golden = tk.BooleanVar(value=True)
    fetchv = tk.BooleanVar(value=True)
    extrasv = tk.BooleanVar(value=True)
    syncedv = tk.BooleanVar(value=True)
    snapv = tk.BooleanVar(value=True)
    backingv = tk.BooleanVar(value=False)
    fillv = tk.BooleanVar(value=True)
    fillword = tk.StringVar(value="nah")
    last = {"txt": None}
    filled = {"path": None}
    octv = tk.IntVar(value=0)
    bpmv = tk.StringVar(value="")
    finev = tk.BooleanVar(value=True)
    forcev = tk.BooleanVar(value=True)
    freestylev = tk.BooleanVar(value=True)
    learnv = tk.BooleanVar(value=True)
    duetv = tk.BooleanVar(value=False)
    goldpct = tk.StringVar(value="7")
    maxwords = tk.IntVar(value=8)
    splitst = tk.StringVar(value="2")
    minstep = tk.StringVar(value="0.15")
    from .widgets import Tooltip

    outer = ttk.Frame(parent, padding=(2, 12, 2, 2))
    outer.pack(fill="both", expand=True)
    outer.columnconfigure(0, weight=1)

    # ---- song card
    song_f = ttk.LabelFrame(outer, text=" Song ", style="Card.TLabelframe",
                            padding=(12, 4, 12, 6))
    song_f.grid(row=1, column=0, sticky="we")
    song_f.columnconfigure(1, weight=1)

    def row(r, label, var, browse=None, parent=song_f):
        ttk.Label(parent, text=label).grid(row=r, column=0, sticky="w", padx=(0, 12), pady=2)
        e = ttk.Entry(parent, textvariable=var)
        e.grid(row=r, column=1, sticky="we", pady=2)
        if browse:
            ttk.Button(parent, text="Browse...", command=browse).grid(
                row=r, column=2, padx=(8, 0), pady=2)
        return e
    def pick_mp3():
        p = filedialog.askopenfilename(filetypes=[("Audio", "*.mp3 *.wav *.flac *.ogg *.m4a")])
        if p:
            v["mp3"].set(p)
            fill_names()

    def fill_names(*_):
        """Pre-fill Artist/Title from the song's tags or 'Artist - Title' name;
        they stay editable and whatever is in the boxes is used."""
        p = v["mp3"].get().strip().strip('"')
        if p and os.path.isfile(p) and p != filled["path"]:   # don't undo user edits
            filled["path"] = p
            artist, title = guess_artist_title(p)
            v["artist"].set(artist)
            v["title"].set(title)

    def pick_lyrics():
        p = filedialog.askopenfilename(filetypes=[("Lyrics", "*.txt *.lrc"), ("All", "*.*")])
        if p:
            v["lyrics"].set(p)

    def pick_out():
        p = filedialog.askdirectory()
        if p:
            v["out"].set(p)

    song_entry = row(0, "Song file", v["mp3"], pick_mp3)
    song_entry.bind("<FocusOut>", fill_names)      # also for a typed/pasted path
    song_entry.bind("<Return>", fill_names)
    row(1, "Lyrics Override (optional)", v["lyrics"], pick_lyrics)
    for e in (row(2, "Artist", v["artist"]), row(3, "Title", v["title"])):
        Tooltip(e, "Filled in from the song file's tags or name; edit it if "
                "it's wrong.\nIt names the song folder and is used to look up lyrics.")
    row(4, "Output folder", v["out"], pick_out)

    # ---- settings + options side by side
    mid = ttk.Frame(outer)
    mid.grid(row=2, column=0, sticky="we", pady=6)
    mid.columnconfigure(1, weight=1)
    set_f = ttk.LabelFrame(mid, text=" Settings ", style="Card.TLabelframe",
                           padding=(12, 4, 12, 6))
    set_f.grid(row=0, column=0, sticky="nsw", padx=(0, 10))
    for r, (label, make, tip) in enumerate((
            ("Language", lambda f: ttk.Combobox(f, textvariable=lang, width=8,
                                                values=["auto"] + list(LANGS)),
             "The language the song is sung in (for Whisper and syllables). "
             "auto lets Whisper guess.\nForced alignment only works for English."),
            ("Whisper model", lambda f: ttk.Combobox(
                f, textvariable=model, width=8,
                values=["tiny", "base", "small", "medium", "large-v3"]),
             "Speech recognition size. Bigger hears words better but is slower.\n"
             "medium is the default; try large-v3 for fast, mumbled or accented songs."),
            ("Octave shift", lambda f: ttk.Spinbox(f, from_=-3, to=3,
                                                   textvariable=octv, width=6),
             "Moves every note up or down by whole octaves, e.g. -1 when a female "
             "song comes out too high to sing. Doesn't change scoring."),
            ("BPM (blank = auto)", lambda f: ttk.Entry(f, textvariable=bpmv, width=9),
             "UltraStar beat speed. Blank = detected from the music.\nSet it to a hand "
             "chart's BPM to compare charts beat for beat."),
            ("Fallback filler", lambda f: ttk.Entry(f, textvariable=fillword, width=9),
             "Syllable for wordless singing when nothing better is heard or found "
             "in the lyrics (nah, ooh, la...)."),
            ("Golden notes %", lambda f: ttk.Spinbox(f, from_=0, to=30, increment=1,
                                                     textvariable=goldpct, width=6),
             "Share of the sung beats made golden (bonus points), as phrase-final "
             "notes.\nHand-made charts use about 7% (~13% of the points)."),
            ("Max words per line", lambda f: ttk.Spinbox(f, from_=3, to=16,
                                                         textvariable=maxwords, width=6),
             "Longer lyric lines are split. Hand-made charts keep to about 8;\n"
             "use fewer for fast songs so a line fits on screen."),
            ("Split above semitones", lambda f: ttk.Spinbox(f, from_=0, to=12, increment=1,
                                                            textvariable=splitst, width=6),
             "Fine notes: a held syllable gets a ~ pitch step only when the pitch moves\n"
             "by more than this many semitones. 0 = every step; higher = fewer ~ notes."),
            ("Shortest step (s)", lambda f: ttk.Spinbox(f, from_=0, to=1, increment=0.05,
                                                        textvariable=minstep, width=6),
             "Fine notes: pitch steps shorter than this many seconds join the note\n"
             "before. 0 = keep them all; higher = fewer, longer notes."))):
        lbl = ttk.Label(set_f, text=label)
        # 5 rows: two columns of settings, so the Options card beside them
        # keeps its room (4 rows made a third column that cut options off)
        lbl.grid(row=r % 5, column=(r // 5) * 2, sticky="w", padx=(0 if r < 5 else 14, 10),
                 pady=2)
        w = make(set_f)
        w.grid(row=r % 5, column=(r // 5) * 2 + 1, sticky="we", pady=2)   # equal widths
        for x in (lbl, w):
            Tooltip(x, tip)
    opts_f = ttk.LabelFrame(mid, text=" Options ", style="Card.TLabelframe",
                            padding=(12, 4, 12, 6))
    opts_f.grid(row=0, column=1, sticky="nsew")
    for i, (text, var, tip) in enumerate((
            ("Isolate vocals (Demucs)", demucs,
             "Separates the voice from the music before anything else. Much better "
             "pitch and timing,\nand needed for filling wordless singing and forced "
             "alignment. Slow (a few minutes on the GPU)."),
            ("Look up lyrics online", fetchv,
             "Fetches the lyrics from LRCLIB. Without them the words are what Whisper "
             "hears,\nwith more mistakes. A Lyrics Override file always wins."),
            ("Use time-synced lyrics", syncedv,
             "Uses LRCLIB's line times. They are ignored on their own when they don't "
             "fit the recording\n(another edit of the song). Turn off if whole lines "
             "land early or late."),
            ("Keep ad-libs", extrasv,
             "Keeps sung words Whisper heard that the lyrics leave out (yeah, oh, "
             "repeats)."),
            ("Ad-libs as freestyle", freestylev,
             "Words that aren't in the official lyrics become freestyle notes: shown "
             "and sung but not scored."),
            ("Fill wordless singing", fillv,
             "Adds notes for sung stretches with no words (ooh, la, nah), using what "
             "is heard there.\nNeeds Isolate vocals."),
            ("Keep (backing vocals)", backingv,
             "Keeps lyrics in (brackets). Hand-made charts leave backing vocals out."),
            ("Mark golden notes", golden,
             "Makes phrase-final notes golden (bonus points); how many is set by "
             "Golden notes %."),
            ("Snap notes to the key", snapv,
             "Rounds wobbly pitches to the song's detected key. Turn off for songs "
             "with key changes\nor many deliberate out-of-key (blue) notes."),
            ("Fine notes (pitch steps)", finev,
             "Splits long held syllables into their pitch steps, starts notes 50 ms "
             "early and holds line ends,\nlike hand charts. Off = one plain note per "
             "syllable (simpler; can suit fast songs)."),
            ("Line timing check", forcev,
             "Forced alignment (English, needs Isolate vocals): moves a line start "
             "later when the words were\nplaced too early. Turn off if lines now "
             "start late."),
            ("Learn from my edits", learnv,
             "Uses what you corrected in the UltraStar File Editor: line starts/ends you keep "
             "moving, how many golden\nnotes you like, and for a song you edited before, "
             "its offset and octave. Needs a few edited songs."),
            ("Duet (two singers)", duetv,
             "Splits the lines between two singers by their voice (a man and a woman "
             "work best) and writes\na duet chart (P1/P2). Stays solo when the voices "
             "don't separate; fix lines in the editor\nwith right-click > Singer."))):
        cb = ttk.Checkbutton(opts_f, text=text, variable=var)
        cb.grid(row=i % 5, column=i // 5, sticky="w", padx=(0, 18), pady=2)
        Tooltip(cb, tip)
    opt_cbs = opts_f.grid_slaves()[::-1]
    opt_cols = {"n": 3}

    def reflow_options(event):
        """Fewer option columns when the card is narrower than 3 of them (a
        1024 px screen, e.g. the GitHub test runner, cut the right column off),
        back to 3 (5 rows) when there is room."""
        colw = max(cb.winfo_reqwidth() for cb in opt_cbs) + 18
        cols = max(1, min(3, (event.width - 24) // colw))
        if cols == opt_cols["n"]:
            return
        opt_cols["n"] = cols
        rows = -(-len(opt_cbs) // cols)
        for i, cb in enumerate(opt_cbs):
            cb.grid(row=i % rows, column=i // rows)
    opts_f.bind("<Configure>", reflow_options)

    # ---- actions
    btns = ttk.Frame(outer)
    btns.grid(row=3, column=0, sticky="we", pady=(0, 8))
    progress = ttk.Progressbar(outer, mode="indeterminate")

    # ---- queue: songs waiting to be generated (Inventory, Music Search, Downloads)
    q_f = ttk.LabelFrame(outer, text=" Queue ", style="Card.TLabelframe", padding=6)
    q_f.grid(row=5, column=0, sticky="we", pady=(0, 8))
    q_f.columnconfigure(0, weight=1)
    qtree = ttk.Treeview(q_f, columns=("n", "song", "status"), show="headings",
                         selectmode="extended", height=4)
    for key, title, width, stretch in (("n", "#", 36, False), ("song", "Song", 420, True),
                                       ("status", "Status", 260, True)):
        qtree.heading(key, text=title)
        qtree.column(key, width=width, stretch=stretch, anchor="e" if key == "n" else "w")
    from .widgets import align_headings
    align_headings(qtree)
    q_sb = ttk.Scrollbar(q_f, orient="vertical", command=qtree.yview)
    qtree.configure(yscrollcommand=q_sb.set)
    qtree.grid(row=0, column=0, rowspan=3, sticky="nsew")
    q_sb.grid(row=0, column=1, rowspan=3, sticky="ns")
    q = {"items": [], "next": 1, "paused": False, "current": None, "wait_msg": False}

    # ---- log
    log_f = ttk.LabelFrame(outer, text=" Log ", style="Card.TLabelframe", padding=6)
    log_f.grid(row=6, column=0, sticky="nsew")
    outer.rowconfigure(6, weight=1, minsize=120)
    logbox = tk.Text(log_f, height=8, wrap="word")
    log_sb = ttk.Scrollbar(log_f, orient="vertical", command=logbox.yview)
    logbox.configure(yscrollcommand=log_sb.set)
    log_sb.pack(side="right", fill="y", padx=(4, 0))
    logbox.pack(side="left", fill="both", expand=True)
    theme.style_text(logbox)

    def log(msg):
        msg = str(msg)
        tag = ("err" if msg.startswith(("ERROR", "WARNING", "!!!!", "UltraStar File Editor failed", "Preview Song failed",
                                        "Traceback", "  Demucs")) else
               "ok" if msg.startswith(("Finished", "Wrote")) else
               "muted" if msg.startswith("-" * 10) else ())
        logbox.insert("end", msg + "\n", tag)
        trim_log(logbox)
        logbox.see("end")
        if job.running() and msg.strip() and not msg.startswith((" ", "-" * 10, "CUDA")):
            run["stage"] = msg.strip().splitlines()[0]
            show_activity()

    def show_activity():
        """Beside the locked buttons: what the run is doing, so it's clear why
        they are greyed out."""
        if not job.running():
            activity.config(text="")
            return
        stage = run.get("stage") or "starting"
        if len(stage) > 70:
            stage = stage[:67] + "..."
        name = run.get("name") or "the song"
        activity.config(text=f"Generating {name}: {stage}  (controls unlock when it "
                        "finishes; Stop ends it)")

    # the library song the fields were filled from (load_song): a run on its
    # mp3 replaces that song's chart in its own folder (M1)
    target = {"mp3": None, "folder": "", "chart": ""}

    def _key(path):
        p = (path or "").strip().strip('"')
        return os.path.normcase(os.path.abspath(p)) if p else ""

    def open_preview(chart, ref=None):
        try:
            return show_editor(chart, ref, master=root)
        except Exception as e:
            import traceback
            log(f"UltraStar File Editor failed: {e}")
            log(traceback.format_exc())

    def editor_target():
        """-> (chart path or None, reference path or None)."""
        chart = target_chart(_fields()) or expected_chart(
            v["out"].get(), v["mp3"].get(), v["artist"].get(), v["title"].get())
        if not chart or not os.path.isfile(chart):
            return None, None
        return chart, find_reference(chart)

    def open_editor():
        chart, ref = editor_target()
        if chart:
            if ref:
                log(f"UltraStar File Editor: outlining {os.path.basename(ref)} as the reference")
            open_preview(chart, ref)
        else:
            update_editor_btn()

    def _song_preview(chart):
        try:
            show_song_preview(chart, master=root)
        except Exception as e:
            import traceback
            log(f"Preview Song failed: {e}")
            log(traceback.format_exc())

    def open_song_preview():
        chart, _ref = editor_target()
        if not chart:
            return update_editor_btn()
        _song_preview(chart)

    # Whether the chart exists is looked up on a worker thread (expected_chart
    # may read the mp3's tags, and isfile can hang on a slow drive); poll()
    # shows the answer.  Only one lookup runs at a time.
    chart_check = {"fields": None, "ok": False, "running": False, "again": False}

    def _fields():
        return tuple(v[k].get() for k in ("out", "mp3", "artist", "title"))

    def update_editor_btn(*_):
        """Grey out the editor button until the chart exists where a run with
        the current Song/Artist/Title/Output folder writes it."""
        import threading
        if chart_check["running"]:
            chart_check["again"] = True
            show_editor_btn()
            return
        fields = _fields()
        chart_check["running"], chart_check["again"] = True, False

        own = target_chart(fields)

        def body():
            try:
                chart = own or expected_chart(*fields)
                ok = bool(chart) and os.path.isfile(chart)
            except Exception:                    # noqa: BLE001 - just greyed out
                ok = False
            chart_check["fields"], chart_check["ok"] = fields, ok
            chart_check["running"] = False
        threading.Thread(target=body, daemon=True).start()
        show_editor_btn()

    def show_editor_btn():
        """No disk: the last lookup's answer, if it was for these fields."""
        if job.running():
            return
        ok = chart_check["ok"] and chart_check["fields"] == _fields()
        for b in (edit_btn, play_btn):
            b.state(["!disabled"] if ok else ["disabled"])

    def options():
        """Options from the fields and settings.  Raises ValueError for a bad BPM."""
        try:
            bpm = float(bpmv.get().replace(",", ".") or 0)
        except ValueError:
            raise ValueError(f"UltraStar BPM must be a number (or blank), not '{bpmv.get()}'") \
                from None
        try:
            gold = max(0.0, min(0.5, float(goldpct.get().replace(",", ".") or 7) / 100))
            words = int(maxwords.get())
            semis = max(0.0, float(splitst.get().replace(",", ".") or 2))
            step = max(0.0, float(minstep.get().replace(",", ".") or 0.15))
        except (ValueError, tk.TclError):
            raise ValueError("Golden notes %, Max words per line, Split above semitones and "
                             "Shortest step must be numbers") from None
        o = Options(mp3=v["mp3"].get(), out_dir=v["out"].get(), lyrics=v["lyrics"].get(),
                    title=v["title"].get(), artist=v["artist"].get(), language=lang.get(),
                    model=model.get(), use_demucs=demucs.get(), golden=golden.get(),
                    octave_shift=octv.get(), bpm=bpm,
                    fetch_lyrics=fetchv.get(), include_extras=extrasv.get(),
                    use_synced=syncedv.get(), snap_key=snapv.get(),
                    keep_backing=backingv.get(), fine_notes=finev.get(),
                    force_align=forcev.get(), freestyle_adlibs=freestylev.get(),
                    learn_edits=learnv.get(), duet=duetv.get(),
                    golden_fraction=gold, max_line_words=max(3, words),
                    split_semitones=semis, min_step_s=step,
                    fill_text=(fillword.get().strip() or "nah") if fillv.get() else "")
        o.mp3 = o.mp3.strip().strip('"')
        if target["mp3"] and _key(o.mp3) == target["mp3"]:
            o.out_folder = target["folder"]
            if target["chart"]:
                o.chart_name = os.path.splitext(os.path.basename(target["chart"]))[0]
        return o

    def target_chart(fields):
        """The chart a run with these fields replaces when the song came from
        the library (load_song's folder/chart), else None."""
        if not (target["mp3"] and _key(fields[1]) == target["mp3"]):
            return None
        if target["chart"]:
            return target["chart"]
        return os.path.join(target["folder"], os.path.basename(target["folder"]) + ".txt")

    def start():
        if job.running() or not v["mp3"].get().strip():
            return False
        if app.downloads_running():
            log("The Song Downloads tab is busy; generate this song when it has finished.")
            return False
        try:
            o = options()
        except ValueError as e:
            log(str(e))
            return False
        run["t0"], run["out"], run["mp3"], run["stage"] = time.time(), o.out_dir, o.mp3, ""
        run["name"] = " - ".join(x for x in (o.artist.strip(), o.title.strip()) if x) or \
            os.path.splitext(os.path.basename(o.mp3))[0]
        log("-" * 60)
        job.start(o)
        set_busy(True)
        return True

    def stop():
        if job.running():
            status.config(text="Stopping...")
            root.update_idletasks()
            job.stop()

    def set_busy(busy):
        """Lock every control except Stop while a song is being generated."""
        def walk(w):
            for c in w.winfo_children():
                yield c
                yield from walk(c)
        for w in walk(outer):
            if w in (stop_btn, logbox) or w in queue_btns or not isinstance(
                    w, (ttk.Entry, ttk.Button, ttk.Checkbutton, ttk.Combobox, ttk.Spinbox)):
                continue
            if w in (edit_btn, play_btn) and not busy:
                update_editor_btn()
            else:
                w.state(["disabled"] if busy else ["!disabled"])
        stop_btn.state(["!disabled"] if busy else ["disabled"])
        if busy:
            progress.grid(row=4, column=0, sticky="we", pady=(0, 8))
            progress.start(12)
        else:
            progress.stop()
            progress.grid_remove()
            status.config(text="")
        show_activity()
        update_queue_btns()

    btn = ttk.Button(btns, text="Generate UltraStar File", command=start, style="Accent.TButton")
    btn.pack(side="left")
    stop_btn = ttk.Button(btns, text="Stop", command=stop, state="disabled")
    stop_btn.pack(side="left", padx=(8, 0))
    ttk.Separator(btns, orient="vertical").pack(side="left", fill="y", padx=14)
    edit_btn = ttk.Button(btns, text="UltraStar File Editor", command=open_editor,
                          state="disabled")
    edit_btn.pack(side="left")
    play_btn = ttk.Button(btns, text="Preview Song", command=open_song_preview,
                          state="disabled")
    play_btn.pack(side="left", padx=(8, 0))
    for k in ("mp3", "artist", "title", "out"):
        v[k].trace_add("write", update_editor_btn)
    update_editor_btn()
    status = ttk.Label(btns, text="", style="Status.TLabel")
    status.pack(side="right")
    activity = ttk.Label(btns, text="", style="Sub.TLabel", anchor="w")
    activity.pack(side="left", fill="x", expand=True, padx=(14, 8))

    # ---- the queue
    def q_label(it):
        e = it["entry"]
        return getattr(e, "name", "") or library_name(e)

    def library_name(e):
        return " - ".join(x for x in (e.artist, e.title) if x) or os.path.basename(e.mp3)

    def q_show(it):
        iid = str(it["key"])
        vals = (q["items"].index(it) + 1, q_label(it), it["status"])
        if qtree.exists(iid):
            qtree.item(iid, values=vals, tags=(it["state"],))
        else:
            qtree.insert("", "end", iid=iid, values=vals, tags=(it["state"],))
        q_changed()

    def q_changed():
        """The queue changed: run_gui saves it shortly (queuestate.py)."""
        getattr(app, "queues_changed", lambda: None)()

    def q_style():
        p = theme.palette()
        for tag, colour in (("done", "ok"), ("failed", "err"), ("stopped", "err"),
                            ("working", "accent")):
            qtree.tag_configure(tag, foreground=p[colour])

    def q_set(it, state, text):
        it["state"], it["status"] = state, text
        q_show(it)
        if state == "working":
            qtree.see(str(it["key"]))

    def q_waiting():
        return [i for i in q["items"] if i["state"] == "waiting"]

    def queue_add(e):
        """Add a song (SongEntry-like: mp3, artist, title) to the queue; it
        starts at once when nothing is running.  -> True."""
        mp3 = os.path.normcase(os.path.abspath(e.mp3 or ""))
        if not e.mp3:
            return False
        if any(os.path.normcase(os.path.abspath(i["entry"].mp3)) == mp3
               and i["state"] in ("waiting", "working") for i in q["items"]):
            return True                       # already queued
        it = {"key": q["next"], "entry": e, "state": "waiting", "status": "Waiting"}
        q["next"] += 1
        q["items"].append(it)
        q_show(it)
        update_queue_btns()
        root.after(50, queue_next)
        return True

    def queue_next():
        # q["current"]: its result may not be polled yet although the worker ended
        if job.running() or q["current"] is not None or q["paused"] or not q_waiting():
            update_queue_btns()
            return
        if app.downloads_running():
            if not q["wait_msg"]:
                q["wait_msg"] = True
                log("The Song Downloads tab is busy; the queue carries on when it has finished.")
            for it in q_waiting()[:1]:
                q_set(it, "waiting", "Waiting for Song Downloads to finish")
            return                            # poll() tries again
        q["wait_msg"] = False
        it = q_waiting()[0]
        e = it["entry"]
        load_song(e.mp3, e.artist, e.title, app.library() or v["out"].get(),
                  getattr(e, "folder", ""), getattr(e, "chart", ""))
        if start():
            q["current"] = it
            q_set(it, "working", "Generating...")
        else:
            q_set(it, "failed", "Couldn't start (see the log)")
            root.after(200, queue_next)
        update_queue_btns()

    def queue_finished(kind, text):
        it, q["current"] = q["current"], None
        if it is None:
            return
        if kind == "done":
            q_set(it, "done", f"Done in {fmt(time.time() - run['t0'])}")
        elif kind == "stopped":
            q_set(it, "stopped", "Stopped")
            if q_waiting():
                q["paused"] = True            # Stop pauses the rest
                log("Queue paused: press Start Queue to carry on.")
        else:
            first = (text or "").strip().splitlines()[:1]
            q_set(it, "failed", "Failed: " + (first[0] if first else "?")[:100])
        root.after(500, queue_next)

    def queue_start():
        q["paused"] = False
        q_changed()
        for it in q["items"]:
            if it["state"] == "stopped":
                q_set(it, "waiting", "Waiting")
        queue_next()

    def queue_remove():
        for iid in qtree.selection():
            it = next((i for i in q["items"] if str(i["key"]) == iid), None)
            if it and it["state"] != "working":
                q["items"].remove(it)
                qtree.delete(iid)
        for it in q["items"]:
            q_show(it)                        # renumber
        q_changed()
        update_queue_btns()

    def queue_clear():
        for it in [i for i in q["items"] if i["state"] in ("done", "failed")]:
            q["items"].remove(it)
            qtree.delete(str(it["key"]))
        for it in q["items"]:
            q_show(it)
        q_changed()
        update_queue_btns()

    def update_queue_btns(*_):
        waiting = bool(q_waiting()) or any(i["state"] == "stopped" for i in q["items"])
        qstart.state(["!disabled"] if waiting and not job.running() and
                     (q["paused"] or any(i["state"] == "stopped" for i in q["items"]))
                     else ["disabled"])
        sel = [i for i in q["items"] if str(i["key"]) in qtree.selection()]
        qremove.state(["!disabled"] if any(i["state"] != "working" for i in sel)
                      else ["disabled"])
        qclear.state(["!disabled"] if any(i["state"] in ("done", "failed")
                                          for i in q["items"]) else ["disabled"])
        n = len(q_waiting())
        q_f.config(text=f" Queue ({n} waiting) " if n else " Queue ")

    qstart = ttk.Button(q_f, text="Start Queue", command=queue_start)
    qstart.grid(row=0, column=2, sticky="new", padx=(8, 0))
    qremove = ttk.Button(q_f, text="Remove", command=queue_remove)
    qremove.grid(row=1, column=2, sticky="new", padx=(8, 0), pady=(2, 0))
    qclear = ttk.Button(q_f, text="Clear Finished", command=queue_clear)
    qclear.grid(row=2, column=2, sticky="new", padx=(8, 0), pady=(2, 0))
    queue_btns = (qstart, qremove, qclear)
    qtree.bind("<<TreeviewSelect>>", update_queue_btns)

    def queue_delete_key():
        if qremove.instate(["!disabled"]):
            queue_remove()

    # Ctrl+A selects the whole queue (then Remove acts on them all), Delete removes
    from .widgets import list_keys, popup_target
    queue_select_all = list_keys(qtree, on_change=update_queue_btns,
                                 on_delete=queue_delete_key)
    q_menu = tk.Menu(qtree, tearoff=0)

    def queue_popup(e):
        popup_target(qtree, e)
        update_queue_btns()
        q_menu.delete(0, "end")
        q_menu.add_command(label="Select All", accelerator="Ctrl+A",
                           command=queue_select_all,
                           state="normal" if qtree.get_children() else "disabled")
        for text, b, cmd, acc in (("Remove", qremove, queue_remove, "Del"),
                                  ("Clear Finished", qclear, queue_clear, "")):
            q_menu.add_command(label=text, command=cmd, accelerator=acc,
                               state="disabled" if b.instate(["disabled"]) else "normal")
        try:
            q_menu.tk_popup(e.x_root, e.y_root)
        finally:
            q_menu.grab_release()

    qtree.bind("<Button-3>", queue_popup)
    qtree.bind("<Button-2>", queue_popup)            # macOS
    q_style()
    update_queue_btns()

    ticks = {"n": 0}

    def poll():
        ticks["n"] += 1
        if ticks["n"] % 8 == 0 or chart_check["again"]:   # ~1 s: the file may come or go
            if not chart_check["running"]:
                update_editor_btn()
        show_editor_btn()
        for kind, text in job.poll():
            if kind == "log":
                log(text)
                continue
            if kind == "done":
                if text:
                    last["txt"] = text
                log(f"Finished in {fmt(time.time() - run['t0'])}.")
                app.library_changed()
            elif kind == "stopped":
                log("Stopped.")
                # a killed run can't tidy up after itself: remove its scratch files
                shutil.rmtree(os.path.join(run["out"] or "", ".work"), ignore_errors=True)
            else:
                log("ERROR: " + text)
                if "DamagedAudioError" in text or "is damaged" in text:
                    from . import library
                    folder = os.path.dirname(run.get("mp3") or "")
                    if folder:                # the Inventory flags it for Repair
                        library.set_issue(folder, "damaged mp3")
                        log("The Inventory now lists this song under 'Needs repair': "
                            "Repair downloads its music again.")
            set_busy(False)
            queue_finished(kind, text)
            app.generation_finished(kind)
        if ticks["n"] % 8 == 0 and q_waiting() and not q["paused"]:
            queue_next()                      # e.g. Song Downloads has finished
        if job.running() and run["t0"]:
            status.config(text=f"{fmt(time.time() - run['t0'])}")
        root.after(150, poll)

    def fmt(sec):
        return f"{int(sec) // 60}:{int(sec) % 60:02d}"

    def load_song(mp3, artist, title, out, folder="", chart=""):
        """Fill the song fields (from the Inventory tab).  folder/chart: the
        song is already in the library there, so a run replaces that chart
        (Options.out_folder/chart_name) instead of naming a new folder."""
        if job.running():
            return False
        filled["path"] = mp3              # keep the given Artist/Title
        target.update(mp3=_key(mp3) if folder else None, folder=folder or "",
                      chart=chart or "")
        v["mp3"].set(mp3 or "")
        v["lyrics"].set("")
        v["artist"].set(artist or "")
        v["title"].set(title or "")
        v["out"].set(out or "")
        return True

    def queue_state():
        """The queue as it is saved between runs (queuestate.py)."""
        items = []
        for it in q["items"]:
            e = it["entry"]
            items.append({"mp3": e.mp3 or "", "artist": e.artist or "",
                          "title": e.title or "", "name": getattr(e, "name", "") or "",
                          "folder": getattr(e, "folder", "") or "",
                          "chart": getattr(e, "chart", "") or "",
                          "state": it["state"], "status": it["status"]})
        return {"paused": q["paused"], "items": items}

    def queue_restore(state):
        """Put back the queue saved when the app last closed or crashed; the
        song that was being generated is queued again.  Waiting songs whose
        mp3 is gone are left out.  -> number of songs waiting."""
        from . import queuestate
        from types import SimpleNamespace as Entry
        if not isinstance(state, dict):
            return 0
        items, _n = queuestate.resumed(state.get("items"))
        again = 0
        for s in items:
            mp3 = s.get("mp3") or ""
            if not mp3 or s.get("state") not in ("waiting", "done", "failed", "stopped"):
                continue
            if s["state"] in ("waiting", "stopped") and not os.path.isfile(mp3):
                continue                      # deleted or renamed meanwhile
            if any(os.path.normcase(os.path.abspath(i["entry"].mp3)) ==
                   os.path.normcase(os.path.abspath(mp3)) for i in q["items"]):
                continue
            e = Entry(mp3=mp3, artist=s.get("artist") or "", title=s.get("title") or "",
                      name=s.get("name") or "", folder=s.get("folder") or "",
                      chart=s.get("chart") or "")
            it = {"key": q["next"], "entry": e, "state": s["state"],
                  "status": s.get("status") or "Waiting"}
            q["next"] += 1
            q["items"].append(it)
            again += it["status"] == queuestate.INTERRUPTED
            q_show(it)
        q["paused"] = bool(state.get("paused")) and bool(q_waiting())
        n = len(q_waiting())
        if n or any(i["state"] == "stopped" for i in q["items"]):
            log("-" * 60)
            log(f"Queue restored from last time: {n} song(s) waiting" +
                (", including the one that was being generated when the app closed"
                 if again else "") +
                (". It is paused: press Start Queue to carry on." if q["paused"] else
                 "; it carries on now (Stop pauses it)." if n else "."))
        update_queue_btns()
        return n

    poll()
    return SimpleNamespace(load_song=load_song, generate=start, stop=stop,
                           running=job.running, options=options, log=log,
                           logbox=logbox, out=v["out"], open_editor=open_preview,
                           song_preview=lambda chart: _song_preview(chart),
                           frame=outer, queue_add=queue_add, queue=q, queue_tree=qtree,
                           queue_start=queue_start, restyle=q_style,
                           queue_select_all=queue_select_all,
                           queue_state=queue_state, queue_restore=queue_restore,
                           activity=activity)


def user_guide():
    """The short user guide shipped beside the app (USER_GUIDE.html)."""
    from .core import ROOT
    return os.path.join(ROOT, "USER_GUIDE.html")


def open_user_guide(parent):
    """Show the user guide in a window of the app's own (not the web browser)."""
    from . import guide
    return guide.show(parent, user_guide())


def ask_library(root, current=""):
    from tkinter import filedialog
    return filedialog.askdirectory(
        parent=root, title="Pick the folder that holds your song folders",
        initialdir=current if current and os.path.isdir(current) else
        (DEFAULT_OUT if os.path.isdir(DEFAULT_OUT) else os.path.expanduser("~")))


def run_gui():
    import queue
    import threading
    import tkinter as tk
    from tkinter import ttk
    from types import SimpleNamespace

    from . import settings, theme
    from .downloads_tab import DownloadsTab
    from .inventory_tab import InventoryTab
    from .search_tab import SearchTab
    root = tk.Tk()
    root.title("UltraStar Song Manager")
    # wide enough for every Inventory button row, but never bigger than the screen
    w = min(1240, root.winfo_screenwidth() - 40)
    h = min(960, root.winfo_screenheight() - 80)
    root.geometry(f"{w}x{h}")
    root.minsize(min(1000, w), min(660, h))
    root.withdraw()              # shown once fully themed (see first_show)
    theme.apply(root)
    libv = tk.StringVar(value=settings.get("library") or "")
    app = SimpleNamespace(root=root, library=lambda: libv.get().strip())

    # ---- background work for the tabs (scans, searches): results come back
    # through a queue polled on the Tk thread (Tk isn't thread-safe)
    results = queue.Queue()

    def run_bg(fn, done, failed=None, progress=None):
        def report(text):
            if progress:
                results.put((progress, text))

        def body():
            try:
                results.put((done, fn(report)))
            except Exception as e:      # noqa: BLE001 - shown to the user
                results.put((failed or (lambda err: None), e))
        threading.Thread(target=body, daemon=True).start()

    def pump():
        while True:
            try:
                cb, val = results.get_nowait()
            except queue.Empty:
                break
            try:
                cb(val)
            except Exception:           # a closed dialog etc.
                import traceback
                traceback.print_exc()
        root.after(100, pump)
    app.run_bg = run_bg

    outer = ttk.Frame(root, padding=(18, 14, 18, 10))
    outer.pack(fill="both", expand=True)

    # ---- header: title, library folder, theme
    head = ttk.Frame(outer)
    head.pack(fill="x")
    ttk.Label(head, text="UltraStar Song Manager", style="Title.TLabel").pack(side="left")
    ttk.Label(head, text="   your karaoke library, from video to UltraStar file",
              style="Sub.TLabel").pack(side="left", pady=(6, 0))
    libbar = ttk.Frame(outer)
    libbar.pack(fill="x", pady=(10, 0))
    ttk.Label(libbar, text="Song library").pack(side="left", padx=(0, 10))
    lib_entry = ttk.Entry(libbar, textvariable=libv, state="readonly")
    lib_entry.pack(side="left", fill="x", expand=True)

    def change_library(first=False):
        p = ask_library(root, libv.get())
        if not p:
            if first and not libv.get() and os.path.isdir(DEFAULT_OUT):
                p = DEFAULT_OUT
            else:
                return
        p = os.path.normpath(p)
        libv.set(p)
        settings.put("library", p)
        if not editor.running():
            editor.out.set(p)
        inventory.rescan()
    ttk.Button(libbar, text="Change...", command=change_library).pack(side="left", padx=(8, 0))

    nb = ttk.Notebook(outer)
    nb.pack(fill="both", expand=True, pady=(10, 0))
    tabs = {}
    for key, text in (("inv", "UltraStar Inventory"), ("ed", "UltraStar Generator"),
                      ("ms", "Music Search"), ("dl", "Song Downloads")):
        tabs[key] = ttk.Frame(nb, padding=(12, 0, 12, 8))
        nb.add(tabs[key], text=f"  {text}  ")

    app.generation_finished = lambda kind: None
    app.library_changed = lambda: root.after(300, lambda: inventory.rescan(quiet=True))
    app.editor_running = lambda: editor.running()
    app.downloads_running = lambda: downloads.running_now()
    editor = build_editor(tabs["ed"], root, app)
    app.options = editor.options
    app.chart_editor = lambda chart: editor.open_editor(chart)
    app.song_preview = editor.song_preview

    def load_in_editor(e):
        if editor.running():
            editor.log("Can't load another song while one is being generated.")
        else:
            editor.load_song(e.mp3, e.artist, e.title, app.library(),
                             getattr(e, "folder", ""), getattr(e, "chart", ""))
        nb.select(tabs["ed"])
        return not editor.running()
    app.load_in_editor = load_in_editor

    def generate(e, show=True):
        """Queue a song on the UltraStar Generator tab (starts now if idle)."""
        ok = editor.queue_add(e)
        if ok and show:
            nb.select(tabs["ed"])
        return ok
    app.generate = generate
    inventory = InventoryTab(tabs["inv"], app)
    app.generation_finished = inventory.generation_finished
    downloads = DownloadsTab(tabs["dl"], app)

    def queue_download(url, artist, title, year="", genre="", usdb_id=None, auto=False):
        """Music Search -> the Downloads queue, named as the chart list names it
        (year/genre from the list; what's missing is looked up online; a USDB
        row brings its song id, so its chart is used)."""
        added = bool(downloads.add_entry({"url": url, "title": f"{artist} - {title}",
                                          "uploader": ""}, artist, title, year, genre,
                                         usdb_id=usdb_id, auto_video=auto))
        if added:
            downloads.log(f"Added from Music Search: {artist} - {title}")
            downloads.status.config(text="Press Start to download the queue.")
        downloads.update_buttons()
        return added
    app.queue_download = queue_download
    app.queued_songs = lambda: downloads.queued_songs()

    def queue_repair(entry, need, url=""):
        added = downloads.add_repair(entry, need, url)
        if added:
            downloads.status.config(text="Press Start to run the repairs.")
            nb.select(tabs["dl"])
        downloads.update_buttons()
        return added
    app.queue_repair = queue_repair

    def busy_folders():
        """Song folders queued or being worked on (Generator queue, Song
        Downloads repairs): the Inventory doesn't write to them meanwhile."""
        def key(p):
            return os.path.normcase(os.path.abspath(p))
        out = {key(os.path.dirname(i["entry"].mp3)) for i in editor.queue["items"]
               if i["state"] in ("waiting", "working") and i["entry"].mp3}
        if editor.running():
            try:
                mp3 = editor.options().mp3      # the fields are locked while it runs
                if mp3:
                    out.add(key(os.path.dirname(mp3)))
            except ValueError:
                pass
        out |= {key(i["repair"]) for i in downloads.items
                if i.get("repair") and i["state"] in ("waiting", "working")}
        return out
    app.busy_folders = busy_folders
    app.usdb_login_changed = downloads.usdb_login_changed
    search = SearchTab(tabs["ms"], app)

    # ---- the Generator and Downloads queues outlive a crash or an accidental
    # close: saved half a second after each change and on close, put back here
    from . import queuestate
    saving = {"id": None, "off": True}

    def save_queues():
        saving["id"] = None
        try:
            queuestate.save(editor.queue_state(), downloads.queue_state())
        except Exception:               # never let saving break the app
            import traceback
            traceback.print_exc()

    def queues_changed():
        if not saving["off"] and saving["id"] is None:
            saving["id"] = root.after(500, save_queues)
    app.queues_changed = queues_changed
    saved = queuestate.load()
    try:
        editor.queue_restore(saved.get("generator"))
        resume_downloads = downloads.restore(saved.get("downloads"))
    except Exception:                   # a damaged file: start with empty queues
        import traceback
        traceback.print_exc()
        resume_downloads = False
    saving["off"] = False

    def tab_changed(e):
        if nb.select() == str(tabs["inv"]):
            inventory.rescan(quiet=True)
        elif nb.select() == str(tabs["ms"]):
            search.refresh_library()
    nb.bind("<<NotebookTabChanged>>", tab_changed)

    def toggle_theme():
        m = "light" if theme.mode() == "dark" else "dark"
        # Restyling every widget one by one is slow on Windows and shows as a
        # visible repaint wave; hide the content, restyle, then show it once.
        outer.pack_forget()
        root.update_idletasks()
        theme.apply(root, m)
        theme.save_mode(m)
        theme.style_text(editor.logbox)
        editor.restyle()
        downloads.restyle()
        search.restyle()
        from . import guide
        guide.restyle()
        theme_btn.config(text=theme_label())
        outer.pack(fill="both", expand=True)
        inventory.table.redraw()

    def theme_label():
        return "Light mode" if theme.mode() == "dark" else "Dark mode"

    theme_btn = ttk.Button(head, text=theme_label(), command=toggle_theme)
    theme_btn.pack(side="right")
    if os.path.isfile(user_guide()):
        ttk.Button(head, text="User Guide", command=lambda: open_user_guide(root)).pack(
            side="right", padx=(0, 8))

    closed = []

    def on_close():
        if closed:
            return
        closed.append(1)
        if saving["id"] is not None:
            root.after_cancel(saving["id"])
        save_queues()                        # as it is now: a running song starts again next time
        saving["off"] = True
        editor.stop()
        downloads.close()
        root.destroy()

    root.protocol("WM_DELETE_WINDOW", on_close)
    # On Windows the theme is only half applied to widgets created right after
    # the first set_theme (grey label backgrounds); applying it again once the
    # window exists redraws everything, like the Dark/Light button does.
    def first_show():
        theme.refresh(root)
        theme.style_text(editor.logbox)
        downloads.restyle()
        root.deiconify()
        if not libv.get() or not os.path.isdir(libv.get()):
            change_library(first=True)       # first start: ask for the library
        else:
            inventory.rescan()
        if resume_downloads:
            downloads.resume()
    root.after_idle(first_show)
    pump()
    # Ctrl+C in the console window closes the app like the window's X (stops a
    # running generation/download first) instead of ending in a traceback.  The
    # pump above runs every 100 ms, which gives Python the chance to see it.
    import signal
    try:
        old_sigint = signal.signal(signal.SIGINT, lambda *a: root.after(0, on_close))
    except ValueError:                       # not the main thread (tests)
        old_sigint = None
    try:
        root.mainloop()
    except KeyboardInterrupt:
        on_close()
    finally:
        if old_sigint is not None:
            signal.signal(signal.SIGINT, old_sigint)
