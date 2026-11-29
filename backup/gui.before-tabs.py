"""Tkinter main window."""
import os
import re
import shutil
import time

from .core import DEFAULT_OUT, LANGS, Options
from .metadata import clean_title, guess_artist_title
from .player import show_song_preview
from .preview import find_reference, show_editor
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
    name = re.sub(r'[<>:"/\\|?*]', "_", f"{artist} - {title}")
    return os.path.join(out_dir.strip(), name, name + ".txt")


def run_gui():
    import tkinter as tk
    from tkinter import filedialog, ttk

    from . import theme
    root = tk.Tk()
    root.title("UltraStar Maker")
    root.geometry("980x760")
    root.minsize(820, 640)
    root.withdraw()              # shown once fully themed (see end of run_gui)
    theme.apply(root)
    job = Job()                  # generation runs in its own process
    run = {"t0": None, "out": None}
    v = {k: tk.StringVar() for k in ("mp3", "lyrics", "title", "artist", "out")}
    v["out"].set(DEFAULT_OUT)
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

    outer = ttk.Frame(root, padding=(18, 14, 18, 10))
    outer.pack(fill="both", expand=True)
    outer.columnconfigure(0, weight=1)

    # ---- header
    head = ttk.Frame(outer)
    head.grid(row=0, column=0, sticky="we", pady=(0, 10))
    ttk.Label(head, text="UltraStar Maker", style="Title.TLabel").pack(side="left")
    ttk.Label(head, text="   song in, UltraStar file out",
              style="Sub.TLabel").pack(side="left", pady=(6, 0))

    def toggle_theme():
        m = "light" if theme.mode() == "dark" else "dark"
        # Restyling ~60 widgets one by one is slow on Windows and shows as a
        # visible repaint wave; hide the content, restyle, then show it once.
        outer.pack_forget()
        root.update_idletasks()
        theme.apply(root, m)
        theme.save_mode(m)
        theme.style_text(logbox)
        theme_btn.config(text=theme_label())
        outer.pack(fill="both", expand=True)

    def theme_label():
        return "Light mode" if theme.mode() == "dark" else "Dark mode"

    theme_btn = ttk.Button(head, text=theme_label(), command=toggle_theme)
    theme_btn.pack(side="right")

    # ---- song card
    song_f = ttk.LabelFrame(outer, text=" Song ", style="Card.TLabelframe",
                            padding=(12, 6, 12, 10))
    song_f.grid(row=1, column=0, sticky="we")
    song_f.columnconfigure(1, weight=1)

    def row(r, label, var, browse=None, parent=song_f):
        ttk.Label(parent, text=label).grid(row=r, column=0, sticky="w", padx=(0, 12), pady=3)
        e = ttk.Entry(parent, textvariable=var)
        e.grid(row=r, column=1, sticky="we", pady=3)
        if browse:
            ttk.Button(parent, text="Browse...", command=browse).grid(
                row=r, column=2, padx=(8, 0), pady=3)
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
    row(2, "Artist", v["artist"])
    row(3, "Title", v["title"])
    row(4, "Output folder", v["out"], pick_out)
    ttk.Label(song_f, text="Artist and Title are filled in from the song file; "
              "edit them if they're wrong.", style="Sub.TLabel").grid(
        row=5, column=1, sticky="w", pady=(2, 0))

    # ---- settings + options side by side
    mid = ttk.Frame(outer)
    mid.grid(row=2, column=0, sticky="we", pady=10)
    mid.columnconfigure(1, weight=1)
    set_f = ttk.LabelFrame(mid, text=" Settings ", style="Card.TLabelframe",
                           padding=(12, 6, 12, 10))
    set_f.grid(row=0, column=0, sticky="nsw", padx=(0, 10))
    for r, (label, make) in enumerate((
            ("Language", lambda f: ttk.Combobox(f, textvariable=lang, width=10,
                                                values=["auto"] + list(LANGS))),
            ("Whisper model", lambda f: ttk.Combobox(
                f, textvariable=model, width=10,
                values=["tiny", "base", "small", "medium", "large-v3"])),
            ("Octave shift", lambda f: ttk.Spinbox(f, from_=-3, to=3,
                                                   textvariable=octv, width=7)),
            ("BPM (blank = auto)", lambda f: ttk.Entry(f, textvariable=bpmv, width=11)),
            ("Filler word", lambda f: ttk.Entry(f, textvariable=fillword, width=11)))):
        ttk.Label(set_f, text=label).grid(row=r, column=0, sticky="w", padx=(0, 12), pady=3)
        make(set_f).grid(row=r, column=1, sticky="w", pady=3)
    opts_f = ttk.LabelFrame(mid, text=" Options ", style="Card.TLabelframe",
                            padding=(12, 6, 12, 10))
    opts_f.grid(row=0, column=1, sticky="nsew")
    for i, (text, var) in enumerate((
            ("Isolate vocals (Demucs, slow but better)", demucs),
            ("Look up lyrics online (LRCLIB)", fetchv),
            ("Use time-synced lyrics when available", syncedv),
            ("Keep ad-libs not in the lyrics", extrasv),
            ("Fill wordless singing (ooh, la, nah...)", fillv),
            ("Keep (backing vocals) in lyrics", backingv),
            ("Mark golden notes", golden),
            ("Snap notes to the song's key", snapv))):
        ttk.Checkbutton(opts_f, text=text, variable=var).grid(
            row=i % 4, column=i // 4, sticky="w", padx=(0, 18), pady=2)

    # ---- actions
    btns = ttk.Frame(outer)
    btns.grid(row=3, column=0, sticky="we", pady=(0, 8))
    progress = ttk.Progressbar(outer, mode="indeterminate")

    # ---- log
    log_f = ttk.LabelFrame(outer, text=" Log ", style="Card.TLabelframe", padding=6)
    log_f.grid(row=5, column=0, sticky="nsew")
    outer.rowconfigure(5, weight=1)
    logbox = tk.Text(log_f, height=12, wrap="word")
    log_sb = ttk.Scrollbar(log_f, orient="vertical", command=logbox.yview)
    logbox.configure(yscrollcommand=log_sb.set)
    log_sb.pack(side="right", fill="y", padx=(4, 0))
    logbox.pack(side="left", fill="both", expand=True)
    theme.style_text(logbox)

    def log(msg):
        msg = str(msg)
        tag = ("err" if msg.startswith(("ERROR", "WARNING", "!!!!", "Chart Editor failed", "Song Preview failed",
                                        "Traceback", "  Demucs")) else
               "ok" if msg.startswith(("Finished", "Wrote")) else
               "muted" if msg.startswith("-" * 10) else ())
        logbox.insert("end", msg + "\n", tag)
        logbox.see("end")

    def open_preview(chart, ref=None):
        try:
            show_editor(chart, ref, master=root)
        except Exception as e:
            import traceback
            log(f"Chart Editor failed: {e}")
            log(traceback.format_exc())

    def editor_target():
        """-> (chart path or None, reference path or None)."""
        chart = expected_chart(v["out"].get(), v["mp3"].get(), v["artist"].get(),
                               v["title"].get())
        if not chart or not os.path.isfile(chart):
            return None, None
        return chart, find_reference(chart)

    def open_editor():
        chart, ref = editor_target()
        if chart:
            if ref:
                log(f"Chart Editor: outlining {os.path.basename(ref)} as the reference")
            open_preview(chart, ref)
        else:
            update_editor_btn()

    def open_song_preview():
        chart, _ref = editor_target()
        if not chart:
            return update_editor_btn()
        try:
            show_song_preview(chart, master=root)
        except Exception as e:
            import traceback
            log(f"Song Preview failed: {e}")
            log(traceback.format_exc())

    def update_editor_btn(*_):
        """Grey out the editor button until the chart exists where a run with
        the current Song/Artist/Title/Output folder writes it."""
        chart, ref = editor_target()
        if job.running():
            return
        for b in (edit_btn, play_btn):
            b.state(["!disabled"] if chart else ["disabled"])

    def start():
        if job.running() or not v["mp3"].get().strip():
            return
        try:
            bpm = float(bpmv.get().replace(",", ".") or 0)
        except ValueError:
            log(f"UltraStar BPM must be a number (or blank), not '{bpmv.get()}'")
            return
        o = Options(mp3=v["mp3"].get(), out_dir=v["out"].get(), lyrics=v["lyrics"].get(),
                    title=v["title"].get(), artist=v["artist"].get(), language=lang.get(),
                    model=model.get(), use_demucs=demucs.get(), golden=golden.get(),
                    octave_shift=octv.get(), bpm=bpm,
                    fetch_lyrics=fetchv.get(), include_extras=extrasv.get(),
                    use_synced=syncedv.get(), snap_key=snapv.get(),
                    keep_backing=backingv.get(),
                    fill_text=(fillword.get().strip() or "nah") if fillv.get() else "")
        o.mp3 = o.mp3.strip().strip('"')
        set_busy(True)
        run["t0"], run["out"] = time.time(), o.out_dir
        log("-" * 60)
        job.start(o)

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
        for w in walk(root):
            if w in (stop_btn, logbox) or not isinstance(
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

    ticks = {"n": 0}

    def poll():
        ticks["n"] += 1
        if ticks["n"] % 8 == 0:               # ~1 s: the file may appear or vanish
            update_editor_btn()
        for kind, text in job.poll():
            if kind == "log":
                log(text)
                continue
            if kind == "done":
                if text:
                    last["txt"] = text
                log(f"Finished in {fmt(time.time() - run['t0'])}.")
            elif kind == "stopped":
                log("Stopped.")
                # a killed run can't tidy up after itself: remove its scratch files
                shutil.rmtree(os.path.join(run["out"] or "", ".work"), ignore_errors=True)
            else:
                log("ERROR: " + text)
            set_busy(False)
        if job.running() and run["t0"]:
            status.config(text=f"Working... {fmt(time.time() - run['t0'])}")
        root.after(150, poll)

    def fmt(sec):
        return f"{int(sec) // 60}:{int(sec) % 60:02d}"

    def on_close():
        job.stop()
        root.destroy()

    root.protocol("WM_DELETE_WINDOW", on_close)
    # On Windows the theme is only half applied to widgets created right after
    # the first set_theme (grey label backgrounds); applying it again once the
    # window exists redraws everything, like the Dark/Light button does.
    def first_show():
        theme.refresh(root)
        theme.style_text(logbox)
        root.deiconify()
    root.after_idle(first_show)
    poll()
    root.mainloop()
