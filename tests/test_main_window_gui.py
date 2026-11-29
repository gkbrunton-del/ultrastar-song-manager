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

