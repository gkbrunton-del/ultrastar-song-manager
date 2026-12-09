"""Smoke tests for the tabbed main window (gui.run_gui) and the Song Downloads
tab's queue.  No network, yt-dlp, ffmpeg or worker process: those are stood in
for.  Skipped without Tk or a display."""
import os
import time
import types

import pytest

from ultrastar import batch, downloads_tab, gui, inventory_tab, settings, theme
from ultrastar.sources import video

tk = pytest.importorskip("tkinter")
pytestmark = pytest.mark.gui


def make_song(lib, name, chart=True):
    d = lib / name
    d.mkdir(parents=True)
    (d / f"{name}.mp3").write_bytes(b"m")
    if chart:
        a, t = name.split(" - ", 1)
        (d / f"{name}.txt").write_text(f"#ARTIST:{a}\n#TITLE:{t}\n#MP3:{name}.mp3\n"
                                       "#BPM:300\n#GAP:0\n: 0 2 1 la\nE\n", encoding="utf-8")
    return d


def widgets(w):
    yield w
    for c in w.winfo_children():
        yield from widgets(c)


def pump(root, until, timeout=10.0):
    end = time.time() + timeout
    while time.time() < end:
        root.update()
        if until():
            return True
        time.sleep(0.02)
    return False


@pytest.fixture
def no_display_check():
    try:
        r = tk.Tk()
    except tk.TclError as e:
        pytest.skip(f"no display: {e}")
    r.destroy()


# --------------------------------------------------------- main window ---
def run_main_window(monkeypatch, check):
    """Start gui.run_gui with mainloop replaced by `check(root, made)`."""
    made = {}
    for mod, cls in ((inventory_tab, "InventoryTab"), (downloads_tab, "DownloadsTab")):
        base = getattr(mod, cls)

        class Spy(base):
            def __init__(self, parent, app, _cls=cls):
                super().__init__(parent, app)
                made[_cls], made["app"] = self, app
        monkeypatch.setattr(mod, cls, Spy)
    errors = []

    def fake_mainloop(self, n=0):
        try:
            check(self, made)
        except BaseException as e:          # report after the window is gone
            errors.append(e)
        finally:
            cmd = self.protocol("WM_DELETE_WINDOW")
            if cmd:
                self.tk.call(cmd)           # the window's own close handler
    monkeypatch.setattr(tk.Tk, "mainloop", fake_mainloop)
    gui.run_gui()
    if errors:
        raise errors[0]
    return made


def test_main_window_opens_scans_library_switches_theme_and_closes(
        tmp_path, monkeypatch, no_display_check):
    lib = tmp_path / "lib"
    make_song(lib, "Oasis - Wonderwall")
    make_song(lib, "Blur - Song 2", chart=False)
    settings.put("library", str(lib))
    monkeypatch.setattr(gui, "ask_library", lambda *a, **k: pytest.fail("library is set"))
    seen = {}

    def check(root, made):
        inv = made["InventoryTab"]
        assert pump(root, lambda: len(inv.all_rows) == 2), "inventory scan didn't finish"
        assert root.title() == "UltraStar Song Manager" and root.state() == "normal"
        nb = next(w for w in widgets(root) if w.winfo_class() == "TNotebook")
        seen["tabs"] = [nb.tab(t, "text").strip() for t in nb.tabs()]
        app = made["app"]
        assert app.library() == str(lib)
        assert not app.editor_running() and not app.downloads_running()
        # Inventory -> Editor: loading a song switches tabs
        entry = types.SimpleNamespace(mp3=str(lib / "Oasis - Wonderwall" /
                                              "Oasis - Wonderwall.mp3"),
                                      artist="Oasis", title="Wonderwall")
        assert app.load_in_editor(entry) is True
        root.update()
        assert nb.index(nb.select()) == 1
        opts = app.options()
        assert opts.mp3 == entry.mp3 and opts.artist == "Oasis"
        # per-song tuning options reach the pipeline
        assert opts.fine_notes and opts.force_align and opts.freestyle_adlibs
        assert opts.golden_fraction == pytest.approx(0.07) and opts.max_line_words == 8
        assert opts.split_semitones == 2.0 and opts.min_step_s == pytest.approx(0.15)
        # Dark/Light toggle restyles everything and is remembered
        before = theme.mode()
        btn = next(w for w in widgets(root) if w.winfo_class() == "TButton"
                   and w.cget("text") in ("Light mode", "Dark mode"))
        btn.invoke()
        root.update()
        seen["mode"] = (before, theme.mode(), theme.load_mode())

    run_main_window(monkeypatch, check)
    assert seen["tabs"] == ["UltraStar Inventory", "UltraStar Generator", "Music Search",
                            "Song Downloads"]
    before, after, saved = seen["mode"]
    assert after != before and saved == after


def test_first_start_asks_for_the_library_and_remembers_it(
        tmp_path, monkeypatch, no_display_check):
    lib = tmp_path / "songs"
    make_song(lib, "A - B")
    asked = []
    monkeypatch.setattr(gui, "ask_library", lambda root, cur="": asked.append(cur) or str(lib))

    def check(root, made):
        assert pump(root, lambda: len(made["InventoryTab"].all_rows) == 1)

    run_main_window(monkeypatch, check)
    assert asked == [""] and settings.get("library") == os.path.normpath(str(lib))


# ------------------------------------------------------- downloads tab ---
class FakeJob:
    """worker.Job stand-in: start() records, poll() hands out queued events."""

    def __init__(self):
        self.started, self.events, self.stopped = [], [], False

    def start(self, item):
        self.started.append(item)

    def running(self):
        return bool(self.events)

    def poll(self):
        out, self.events = self.events, []
        return out

    def stop(self):
        self.stopped = True


@pytest.fixture
def dl(tmp_path, monkeypatch):
    try:
        root = tk.Tk()
    except tk.TclError as e:
        pytest.skip(f"no display: {e}")
    root.withdraw()
    lib = tmp_path / "lib"
    lib.mkdir()
    changed = []

    def run_bg(fn, done, failed=None, progress=None):
        try:
            done(fn(progress or (lambda t: None)))
        except Exception as e:
            (failed or (lambda err: None))(e)
    app = types.SimpleNamespace(root=root, library=lambda: str(lib), run_bg=run_bg,
                                editor_running=lambda: False,
                                options=lambda: "OPTS",
                                library_changed=lambda: changed.append(1))
    frame = tk.Frame(root)
    tab = downloads_tab.DownloadsTab(frame, app)
    tab.job = FakeJob()
    yield types.SimpleNamespace(tab=tab, root=root, lib=lib, changed=changed)
    root.destroy()


def entries(*titles):
    return [{"url": f"https://www.youtube.com/watch?v=id{i}", "title": t, "uploader": "Chan"}
            for i, t in enumerate(titles)]


def test_links_are_read_named_and_existing_songs_skipped(dl, monkeypatch):
    make_song(dl.lib, "Oasis - Wonderwall")
    monkeypatch.setattr(video, "list_entries", lambda u, playlist=False: entries(
        "Oasis - Wonderwall (Official Video)", "Blur - Song 2 [HD]", "no dash here"))
    t = dl.tab
    t.links.insert("1.0", "not a link\nhttps://www.youtube.com/watch?v=x\n")
    t.add_links()
    assert [(i["artist"], i["title"], i["state"]) for i in t.items] == [
        ("Oasis", "Wonderwall", "skipped"), ("Blur", "Song 2", "waiting"),
        ("Chan", "no dash here", "waiting")]
    assert t.links.get("1.0", "end").strip() == ""
    assert "already in the library" in t.logbox.get("1.0", "end")
    assert "Added 3 video(s)" in t.status.cget("text")
    # the same link again is not queued twice
    t.links.insert("1.0", "https://www.youtube.com/watch?v=x")
    t.add_links()
    assert len(t.items) == 3


def test_queue_runs_items_one_at_a_time(dl, monkeypatch):
    monkeypatch.setattr(video, "list_entries", lambda u, playlist=False: entries(
        "Blur - Song 2", "Pulp - Common People"))
    t = dl.tab
    t.links.insert("1.0", "https://www.youtube.com/watch?v=x")
    t.add_links()
    t.start()
    assert len(t.job.started) == 1
    first = t.job.started[0]
    assert (first["artist"], first["title"], first["opts"]) == ("Blur", "Song 2", "OPTS")
    assert first["library"] == str(dl.lib) and first["generate"] is True
    t.job.events = [("log", batch.STATUS + "Downloading 40%"), ("log", "plain log line")]
    t.poll()
    assert t.items[0]["status"] == "Downloading 40%"
    t.job.events = [("done", str(dl.lib / "Blur - Song 2" / "Blur - Song 2.txt"))]
    t.poll()
    assert t.items[0]["state"] == "done" and dl.changed
    assert pump(dl.root, lambda: len(t.job.started) == 2, timeout=3)
    t.job.events = [("error", "Traceback...\nboom")]
    t.poll()
    assert t.items[1]["state"] == "failed" and t.items[1]["status"].startswith("Failed:")
    assert pump(dl.root, lambda: not t.running, timeout=3)
    assert t.status.cget("text") == "Queue finished"
    # Retry puts the failed one back; Clear Finished drops the done one
    t.retry()
    assert t.items[1]["state"] == "waiting"
    t.clear_finished()
    assert [i["title"] for i in t.items] == ["Common People"]


def press(root, widget, key):
    """Type a key into a widget (the window has to be shown to take focus)."""
    top = widget
    while top.master is not root:
        top = top.master
    if not top.winfo_manager():
        top.pack(fill="both", expand=True)
    root.deiconify()
    widget.focus_force()
    root.update()
    widget.event_generate(key, when="now")
    root.update()


def test_downloads_queue_keys_select_all_remove_and_edit(dl, monkeypatch):
    """Ctrl+A selects the whole queue, Delete removes the selection (not the
    song being downloaded), Enter edits the artist/title of one song."""
    monkeypatch.setattr(video, "list_entries", lambda u, playlist=False: entries(
        "Blur - Song 2", "Pulp - Common People", "Oasis - Wonderwall"))
    t = dl.tab
    t.links.insert("1.0", "https://www.youtube.com/watch?v=x")
    t.add_links()
    t.start()                                          # Song 2 is downloading
    press(dl.root, t.tree, "<Control-a>")
    assert len(t.tree.selection()) == 3
    edited = []
    monkeypatch.setattr(t, "edit", lambda: edited.append(1))
    press(dl.root, t.tree, "<Return>")                 # three songs: nothing to edit
    assert edited == []
    press(dl.root, t.tree, "<Delete>")
    assert [i["title"] for i in t.items] == ["Song 2"]
    t.links.insert("1.0", "https://www.youtube.com/watch?v=y")
    monkeypatch.setattr(video, "list_entries", lambda u, playlist=False: [
        {"url": "https://www.youtube.com/watch?v=babies", "title": "Pulp - Babies",
         "uploader": "Chan"}])
    t.add_links()
    t.tree.selection_set(t.tree.get_children()[-1])
    press(dl.root, t.tree, "<Return>")
    assert edited == [1]


def test_skipped_and_stopped_results(dl, monkeypatch):
    monkeypatch.setattr(video, "list_entries", lambda u, playlist=False: entries("A - B"))
    t = dl.tab
    t.links.insert("1.0", "https://www.youtube.com/watch?v=x")
    t.add_links()
    t.start()
    t.job.events = [("done", batch.SKIPPED + "folder exists")]
    t.poll()
    assert t.items[0]["state"] == "skipped"
    assert pump(dl.root, lambda: not t.running, timeout=3)
    t.retry()                                   # folder doesn't exist -> waiting again
    t.start()
    assert t.items[0]["state"] == "working"
    work = batch.work_dir(str(dl.lib), t.items[0]["key"])
    os.makedirs(work)
    t.job.running = lambda: True                # mid-download
    t.stop()
    t.job.running = lambda: False
    assert t.job.stopped
    t.job.events = [("stopped", "stopped")]
    t.poll()
    assert t.items[0]["state"] == "stopped" and not os.path.exists(work)


def test_start_waits_for_a_running_editor_job(dl, monkeypatch):
    from tkinter import messagebox
    shown = []
    monkeypatch.setattr(messagebox, "showinfo", lambda *a, **k: shown.append(a))
    monkeypatch.setattr(video, "list_entries", lambda u, playlist=False: entries("A - B"))
    dl.tab.app.editor_running = lambda: True
    dl.tab.links.insert("1.0", "https://www.youtube.com/watch?v=x")
    dl.tab.add_links()
    dl.tab.start()
    assert shown and not dl.tab.job.started


def test_playlist_link_asks_whole_list_or_one_video(dl, monkeypatch):
    from tkinter import messagebox
    calls = []
    monkeypatch.setattr(video, "list_entries",
                        lambda u, playlist=False: calls.append(playlist) or entries("A - B"))
    monkeypatch.setattr(messagebox, "askyesnocancel", lambda *a, **k: True)
    dl.tab.links.insert("1.0", "https://www.youtube.com/watch?v=x&list=PL1\n"
                               "https://www.youtube.com/playlist?list=PL2")
    dl.tab.add_links()
    assert calls == [True, True]
    monkeypatch.setattr(messagebox, "askyesnocancel", lambda *a, **k: None)   # Cancel
    dl.tab.links.insert("1.0", "https://www.youtube.com/watch?v=y&list=PL1")
    dl.tab.add_links()
    assert calls == [True, True]


def test_failed_link_is_reported(dl, monkeypatch):
    def boom(u, playlist=False):
        raise RuntimeError("Video unavailable")
    monkeypatch.setattr(video, "list_entries", boom)
    dl.tab.links.insert("1.0", "https://www.youtube.com/watch?v=x")
    dl.tab.add_links()
    assert "Video unavailable" in dl.tab.logbox.get("1.0", "end")
    assert "1 link(s) failed" in dl.tab.status.cget("text")


def test_music_search_names_the_song_and_the_queue_reports_it(dl):
    t = dl.tab
    assert t.add_entry({"url": "https://www.youtube.com/watch?v=q", "title": "Some Video Title",
                        "uploader": "Chan"}, "Pulp", "Common People") == 1
    assert [(i["artist"], i["title"], i["state"]) for i in t.items] == [
        ("Pulp", "Common People", "waiting")]
    assert t.queued_songs() == [("Pulp", "Common People")]


def test_music_search_adds_show_up_in_the_downloads_queue(
        tmp_path, monkeypatch, no_display_check):
    lib = tmp_path / "lib"
    make_song(lib, "Oasis - Wonderwall")
    settings.put("library", str(lib))
    seen = {}

    def check(root, made):
        app, dl = made["app"], made["DownloadsTab"]
        assert app.queue_download("https://www.youtube.com/watch?v=cp", "Pulp",
                                  "Common People") is True
        assert app.queue_download("https://www.youtube.com/watch?v=cp", "Pulp",
                                  "Common People") is False      # already queued
        root.update()
        rows = [dl.tree.item(i, "values") for i in dl.tree.get_children()]
        seen["rows"] = [(r[0], r[1], r[4]) for r in rows]
        seen["start"] = dl.start_btn.instate(["!disabled"])
        seen["queued"] = app.queued_songs()

    run_main_window(monkeypatch, check)
    assert seen["rows"] == [("Pulp", "Common People", "Waiting")]
    assert seen["start"] and seen["queued"] == [("Pulp", "Common People")]


def test_ctrl_c_in_the_console_closes_the_window_cleanly(
        tmp_path, monkeypatch, no_display_check):
    import signal
    lib = tmp_path / "lib"
    make_song(lib, "A - B")
    settings.put("library", str(lib))
    before = signal.getsignal(signal.SIGINT)
    seen = {}

    def fake_mainloop(self, n=0):
        handler = signal.getsignal(signal.SIGINT)
        seen["ours"] = handler is not before
        handler(signal.SIGINT, None)                 # what Ctrl+C does
        end = time.time() + 5
        while time.time() < end:
            try:
                self.update()
                self.winfo_exists()
            except tk.TclError:                      # window gone: closed
                seen["closed"] = True
                return
            time.sleep(0.02)
    monkeypatch.setattr(tk.Tk, "mainloop", fake_mainloop)
    gui.run_gui()
    assert seen == {"ours": True, "closed": True}
    assert signal.getsignal(signal.SIGINT) is before


def test_keyboard_interrupt_from_mainloop_is_not_a_traceback(
        tmp_path, monkeypatch, no_display_check):
    lib = tmp_path / "lib"
    make_song(lib, "A - B")
    settings.put("library", str(lib))

    def fake_mainloop(self, n=0):
        raise KeyboardInterrupt
    monkeypatch.setattr(tk.Tk, "mainloop", fake_mainloop)
    gui.run_gui()                                    # returns quietly


def test_queue_shows_year_and_genre_and_looks_up_the_missing_ones(dl, monkeypatch):
    asked = []
    monkeypatch.setattr(downloads_tab.songinfo, "lookup", lambda a, t, log=None:
                        asked.append(t) or {"year": "1995", "genre": "Britpop",
                                            "source": "x"})
    t = dl.tab
    t.add_entry({"url": "https://www.youtube.com/watch?v=a", "title": "x"},
                "Pulp", "Common People", "1995", "Indie")
    t.add_entry({"url": "https://www.youtube.com/watch?v=b", "title": "x"},
                "Blur", "Country House", "1995", "")
    vals = [t.tree.item(i, "values") for i in t.tree.get_children()]
    assert [v[:4] for v in vals] == [("Pulp", "Common People", "1995", "Indie"),
                                     ("Blur", "Country House", "1995", "Britpop")]
    assert asked == ["Country House"]                # only the one missing a genre
    t.start()
    assert t.job.started[0]["year"] == "1995" and t.job.started[0]["genre"] == "Indie"



# ------------------------------------------------------ generator queue ---
class FakeGenJob:
    """worker.Job stand-in for the Generator tab: runs until finish()."""
    made = []

    def __init__(self, *a, **k):
        self.started, self.events, self.alive = [], [], False
        FakeGenJob.made.append(self)

    def start(self, opts):
        self.started.append(opts)
        self.alive = True

    def running(self):
        return self.alive

    def finish(self, kind="done", text=""):
        self.alive = False
        self.events.append((kind, text))

    def poll(self):
        out, self.events = self.events, []
        return out

    def stop(self):
        if self.alive:
            self.finish("stopped", "stopped")


def test_generator_queue_runs_songs_in_turn_and_flags_a_damaged_mp3(
        tmp_path, monkeypatch, no_display_check):
    from ultrastar import library
    lib = tmp_path / "lib"
    a, b = make_song(lib, "A - One"), make_song(lib, "B - Two")
    c = make_song(lib, "C - Three")
    settings.put("library", str(lib))
    FakeGenJob.made = []
    monkeypatch.setattr(gui, "Job", FakeGenJob)
    # the busy bar's 12 ms animation keeps root.update() (pump) from ever
    # returning here; mainloop doesn't mind it
    from tkinter import ttk
    monkeypatch.setattr(ttk.Progressbar, "start", lambda self, interval=None: None)
    seen = {}

    def check(root, made):
        app, inv = made["app"], made["InventoryTab"]
        assert pump(root, lambda: len(inv.all_rows) == 3)
        job = FakeGenJob.made[0]
        entries = {e.name: e for e in (r["entry"] for r in inv.all_rows)}
        for n in ("A - One", "B - Two", "C - Three"):
            assert app.generate(entries[n]) is True
        app.generate(entries["B - Two"])                   # already queued: once only
        assert pump(root, lambda: len(job.started) == 1)
        assert job.started[0].mp3.endswith("A - One.mp3")
        texts = [w.cget("text") for w in widgets(root) if w.winfo_class() == "TLabel"]
        seen["activity"] = any(t.startswith("Generating A - One") for t in texts)
        job.finish("done", str(a / "A - One.txt"))
        assert pump(root, lambda: len(job.started) == 2)
        assert job.started[1].mp3.endswith("B - Two.mp3")
        job.finish("error", "DamagedAudioError: Stopped: B - Two.mp3 is damaged")
        assert pump(root, lambda: len(job.started) == 3)
        seen["issue"] = library.issue_of(str(b))
        job.stop()                                          # Stop: the queue pauses
        tree = next(w for w in widgets(root) if w.winfo_class() == "Treeview"
                    and tuple(w["columns"]) == ("n", "song", "status"))

        def rows():
            return [tree.item(i, "values")[1:] for i in tree.get_children()]
        pump(root, lambda: rows()[2][1] == "Stopped", timeout=3)
        seen["rows"] = rows()

    run_main_window(monkeypatch, check)
    assert seen["activity"]
    assert seen["issue"] == "damaged mp3"
    assert [r[0] for r in seen["rows"]] == ["A - One", "B - Two", "C - Three"]
    assert seen["rows"][0][1].startswith("Done") and seen["rows"][1][1].startswith("Failed")
    assert seen["rows"][2][1] == "Stopped"
    assert c.exists()


def test_generator_queue_ctrl_a_selects_all_and_delete_removes_them(
        tmp_path, monkeypatch, no_display_check):
    """Ctrl+A in the queue selects every song; Remove (or Delete) then takes out
    all of them but the one being generated."""
    lib = tmp_path / "lib"
    for n in ("A - One", "B - Two", "C - Three"):
        make_song(lib, n)
    settings.put("library", str(lib))
    FakeGenJob.made = []
    monkeypatch.setattr(gui, "Job", FakeGenJob)
    from tkinter import ttk
    monkeypatch.setattr(ttk.Progressbar, "start", lambda self, interval=None: None)
    seen = {}

    def check(root, made):
        app, inv = made["app"], made["InventoryTab"]
        assert pump(root, lambda: len(inv.all_rows) == 3)
        job = FakeGenJob.made[0]
        for r in inv.all_rows:
            app.generate(r["entry"])
        assert pump(root, lambda: len(job.started) == 1)   # A is being generated
        tree = next(w for w in widgets(root) if w.winfo_class() == "Treeview"
                    and tuple(w["columns"]) == ("n", "song", "status"))
        remove = next(w for w in widgets(root) if w.winfo_class() == "TButton"
                      and w.cget("text") == "Remove")
        nb = next(w for w in widgets(root) if w.winfo_class() == "TNotebook")
        nb.select(1)                                         # the Generator tab
        tree.focus_force()
        root.update()
        tree.event_generate("<Control-a>", when="now")
        root.update()
        seen["selected"] = len(tree.selection())
        seen["remove_on"] = remove.instate(["!disabled"])
        tree.event_generate("<Delete>", when="now")
        root.update()
        seen["left"] = [tree.item(i, "values")[1] for i in tree.get_children()]
        job.finish("done", "")

    run_main_window(monkeypatch, check)
    assert seen["selected"] == 3
    assert seen["remove_on"]
    assert seen["left"] == ["A - One"]               # the running song stays


def test_repairs_and_finished_downloads_feed_the_queues(dl, monkeypatch):
    from ultrastar import library
    t = dl.tab
    d = make_song(dl.lib, "A - One")
    e = library.read_song(str(d))
    assert t.add_repair(e, ["video", "mp3"]) == 1
    assert t.add_repair(e, ["video", "mp3"]) == 0             # once
    t.start()
    job = t.job.started[0]
    assert job["repair"] == str(d) and job["need"] == ["video", "mp3"] and job["url"] == ""
    # a finished song can be sent to the Generator queue
    generated = []
    t.app.generate = lambda entry, show=True: generated.append(entry.name) or True
    t.items[0]["state"] = "done"
    t.tree.selection_set(str(t.items[0]["key"]))
    dl.root.update()
    t.update_buttons()
    assert t.genq_btn.instate(["!disabled"])
    t.add_to_generator()
    assert generated == ["A - One"] and (d / "A - One.txt.bak").exists()


def test_replacing_a_video_queues_just_the_video_with_the_chosen_link(dl):
    from ultrastar import library
    t = dl.tab
    d = make_song(dl.lib, "A - One")
    e = library.read_song(str(d))
    assert t.add_repair(e, ["video"], "https://youtu.be/better") == 1
    it = t.items[-1]
    assert it["url"] == "https://youtu.be/better" and "new video" in it["status"]
    t.start()
    job = t.job.started[0]
    assert job["repair"] == str(d) and job["need"] == ["video"]
    assert job["url"] == "https://youtu.be/better"


@pytest.mark.parametrize("screen", [None, (1024, 768), (1366, 768)])
def test_generator_tab_shows_every_setting_and_option(tmp_path, monkeypatch,
                                                      no_display_check, screen):
    """Two more settings (pitch steps) made a third settings column that pushed
    options off the right edge of the window at its usual size.  On a 1024 px
    screen (the GitHub test runner's) the options now wrap into fewer columns."""
    if screen:
        import tkinter
        monkeypatch.setattr(tkinter.Misc, "winfo_screenwidth", lambda self: screen[0])
        monkeypatch.setattr(tkinter.Misc, "winfo_screenheight", lambda self: screen[1])
    settings.put("library", str(tmp_path))
    monkeypatch.setattr(gui, "ask_library", lambda *a, **k: None)
    out = {}

    def check(root, made):
        nb = next(w for w in widgets(root) if w.winfo_class() == "TNotebook")
        nb.select(1)
        root.update()
        right = root.winfo_rootx() + root.winfo_width()
        cut = [w.cget("text") for w in widgets(nb.nametowidget(nb.tabs()[1]))
               if w.winfo_class() in ("TCheckbutton", "TLabel", "TSpinbox", "TEntry")
               and w.winfo_ismapped() and w.winfo_rootx() + w.winfo_width() > right + 1]
        out["cut"] = cut
    run_main_window(monkeypatch, check)
    assert out["cut"] == []


def test_selecting_finished_downloads_reads_no_song_folders(dl, monkeypatch):
    """update_buttons runs on every selection change and queue update: it must
    not open charts or mp3 tags (F1); Add to Generator reads them in run_bg."""
    from ultrastar import library
    t = dl.tab
    d = make_song(dl.lib, "A - One")
    t.add_repair(library.read_song(str(d)), ["video"])
    t.items[0]["state"] = "done"
    t.tree.selection_set(str(t.items[0]["key"]))
    dl.root.update()
    reads = []
    real = library.read_song
    monkeypatch.setattr(library, "read_song", lambda *a, **k: reads.append(a) or real(*a, **k))
    t.update_buttons()
    assert t.genq_btn.instate(["!disabled"]) and reads == []
    jobs = []
    t.app.run_bg = lambda fn, done, failed=None, progress=None: jobs.append((fn, done))
    t.app.generate = lambda entry, show=True: True
    t.add_to_generator()
    assert reads == [] and len(jobs) == 1
    fn, done = jobs[0]
    done(fn(lambda m: None))
    assert reads and "Added 1 song" in t.status.cget("text")


def test_editor_button_looks_for_the_chart_off_the_tk_thread(
        tmp_path, monkeypatch, no_display_check):
    """The Generator tab checks every ~1 s and on each keystroke whether the
    chart exists; that lookup (mp3 tags, isfile) runs on a worker thread (F5)."""
    import threading
    lib = tmp_path / "lib"
    make_song(lib, "Oasis - Wonderwall")
    settings.put("library", str(lib))
    threads = []
    real = gui.expected_chart

    def spy(*a):
        threads.append(threading.current_thread() is threading.main_thread())
        return real(*a)
    monkeypatch.setattr(gui, "expected_chart", spy)
    seen = {}

    def check(root, made):
        app = made["app"]
        entry = types.SimpleNamespace(mp3=str(lib / "Oasis - Wonderwall" /
                                              "Oasis - Wonderwall.mp3"),
                                      artist="Oasis", title="Wonderwall")
        app.load_in_editor(entry)
        btn = next(w for w in widgets(root) if w.winfo_class() == "TButton"
                   and w.cget("text") == "UltraStar File Editor")
        seen["on"] = pump(root, lambda: btn.instate(["!disabled"]))

    run_main_window(monkeypatch, check)
    assert seen["on"] and threads and not any(threads)


def test_generating_a_library_song_targets_its_own_folder(
        tmp_path, monkeypatch, no_display_check):
    """Load in Generator / the queue carry the song's folder and chart, so the
    run replaces that chart (M1); a hand-picked mp3 elsewhere names a new one."""
    lib = tmp_path / "lib"
    d = make_song(lib, "Beatles - Help (Remastered)")
    settings.put("library", str(lib))
    seen = {}

    def check(root, made):
        app = made["app"]
        mp3 = str(d / "Beatles - Help (Remastered).mp3")
        entry = types.SimpleNamespace(mp3=mp3, artist="Beatles", title="Help",
                                      folder=str(d),
                                      chart=str(d / "Beatles - Help (Remastered).txt"))
        app.load_in_editor(entry)
        o = app.options()
        seen["own"] = (o.out_folder, o.chart_name)
        other = types.SimpleNamespace(mp3=str(tmp_path / "x.mp3"), artist="A", title="B")
        app.load_in_editor(other)
        o = app.options()
        seen["new"] = (o.out_folder, o.chart_name)

    run_main_window(monkeypatch, check)
    assert seen["own"] == (str(d), "Beatles - Help (Remastered)")
    assert seen["new"] == ("", "")


def test_youtube_bot_check_pauses_the_queue_and_keeps_the_song(dl, monkeypatch):
    """"Sign in to confirm you're not a bot": more downloads right away only
    keep YouTube throttling this PC, so the queue pauses and the song waits."""
    monkeypatch.setattr(video, "list_entries", lambda u, playlist=False: entries(
        "Blur - Song 2", "Pulp - Common People"))
    t = dl.tab
    t.links.insert("1.0", "https://www.youtube.com/watch?v=x")
    t.add_links()
    t.start()
    t.job.events = [("error", video.BOT_CHECK)]
    t.poll()
    dl.root.update()
    assert not t.running and len(t.job.started) == 1          # the next one isn't started
    assert t.items[0]["state"] == "waiting" and "bot check" in t.items[0]["status"]
    assert "Press Start again" in t.status.cget("text")
    assert "PAUSED: YouTube wants this PC" in t.logbox.get("1.0", "end")


def test_youtube_login_choice_is_remembered(dl):
    from ultrastar import settings
    t = dl.tab
    assert t.cookie_choice.get() == "Off" and t.cookie_cb.cget("values")[0] == "Off"
    t.cookie_choice.set("Firefox")
    t.cookie_changed()
    assert settings.get(video.COOKIE_SETTING) == "firefox"
    assert "YouTube login: from Firefox" in t.logbox.get("1.0", "end")
    t.cookie_choice.set("Off")
    t.cookie_changed()
    assert settings.get(video.COOKIE_SETTING) == "" and video.cookie_browser() == ""
