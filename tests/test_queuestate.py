"""The Generator and Song Downloads queues are remembered between app runs
(queuestate.py), so a crash or an accidental close doesn't lose them: the song
that was being worked on is queued again and a running queue carries on."""
import json
import os
import time
import types

import pytest

from ultrastar import downloads_tab, gui, queuestate, settings
from ultrastar.sources import video

tk = pytest.importorskip("tkinter")


# ---------------------------------------------------------------- file ---
def test_saved_queues_round_trip_beside_the_settings_file():
    assert os.path.dirname(queuestate.path()) == os.path.dirname(settings.SETTINGS)
    assert queuestate.load() == {}                        # nothing saved yet
    gen = {"paused": False, "items": [{"mp3": "a.mp3", "state": "waiting"}]}
    assert queuestate.save(gen, {"running": True, "items": []})
    got = queuestate.load()
    assert got["generator"] == gen and got["downloads"]["running"] is True
    assert not os.path.exists(queuestate.path() + ".tmp")


@pytest.mark.parametrize("text", ["", "{not json", "[]", '{"version": 99}'])
def test_a_damaged_or_unknown_file_means_empty_queues(text):
    with open(queuestate.path(), "w", encoding="utf-8") as f:
        f.write(text)
    assert queuestate.load() == {}


def test_unsaveable_items_leave_the_old_file_alone():
    assert queuestate.save({"items": [1]}, {})
    assert not queuestate.save({"items": [object()]}, {})
    assert queuestate.load()["generator"] == {"items": [1]}
    assert not os.path.exists(queuestate.path() + ".tmp")


def test_the_interrupted_item_is_queued_again_in_its_place():
    items, n = queuestate.resumed([
        {"k": 1, "state": "done", "status": "Done"},
        {"k": 2, "state": "working", "status": "Downloading 40%"},
        {"k": 3, "state": "waiting", "status": "Waiting"}, "junk"])
    assert n == 1 and [i["k"] for i in items] == [1, 2, 3]
    assert items[1]["state"] == "waiting" and items[1]["status"] == queuestate.INTERRUPTED
    assert queuestate.resumed(None) == ([], 0)


# ------------------------------------------------------ downloads tab ---
from test_main_window_gui import (FakeGenJob, FakeJob, dl, entries,  # noqa: E402,F401
                                        make_song, no_display_check, pump,
                                        run_main_window, widgets)


def test_downloads_queue_is_restored_and_carries_on(dl, monkeypatch):
    t = dl.tab
    monkeypatch.setattr(video, "list_entries",
                        lambda u, playlist=False: entries("A - One", "B - Two", "C - Three"))
    t.links.insert("1.0", "https://youtu.be/x")
    t.add_links()
    t.add_repair(types.SimpleNamespace(folder=str(dl.lib / "D - Four"), artist="D",
                                       title="Four", year="1999", genre="Rock"), ["video"])
    t.gen.set(False)
    t.start()                                            # A is being downloaded
    assert t.items[0]["state"] == "working"
    state = json.loads(json.dumps(t.queue_state()))      # as written to the file
    assert state["running"] and state["generate"] is False

    frame = tk.Frame(dl.root)
    app = types.SimpleNamespace(**{**vars(t.app), "editor_running": lambda: False})
    t2 = downloads_tab.DownloadsTab(frame, app)
    t2.job = FakeJob()
    assert t2.restore(state) is True                     # it was running
    assert [(i["artist"], i["state"]) for i in t2.items] == [
        ("A", "waiting"), ("B", "waiting"), ("C", "waiting"), ("D", "waiting")]
    assert t2.items[0]["status"] == queuestate.INTERRUPTED
    assert t2.items[3]["repair"] == str(dl.lib / "D - Four")
    assert t2.gen.get() is False
    assert t2.next_key > max(i["key"] for i in t2.items)
    assert len(t2.tree.get_children()) == 4
    t2.resume()
    assert t2.job.started[0]["url"] == t.items[0]["url"]  # the interrupted one first
    assert "from last time" in t2.logbox.get("1.0", "end")


def test_a_queue_that_wasnt_running_waits_for_start(dl):
    t = dl.tab
    state = {"running": False, "items": [
        {"key": 4, "url": "https://youtu.be/a", "artist": "A", "title": "One",
         "state": "waiting", "status": "Waiting"},
        {"key": 7, "url": "https://youtu.be/b", "artist": "B", "title": "Two",
         "state": "done", "status": "Done"},
        {"key": "bad", "url": "x", "state": "waiting"}]}
    assert t.restore(state) is False
    t.resume()
    assert t.job.started == [] and len(t.items) == 2 and t.next_key == 8
    assert t.start_btn.instate(["!disabled"])


# --------------------------------------------------------- main window ---
def test_generator_and_downloads_queues_survive_closing_the_app(
        tmp_path, monkeypatch, no_display_check):
    lib = tmp_path / "lib"
    for n in ("A - One", "B - Two", "C - Three"):
        make_song(lib, n)
    settings.put("library", str(lib))
    FakeGenJob.made = []
    monkeypatch.setattr(gui, "Job", FakeGenJob)
    dl_jobs = []
    monkeypatch.setattr(downloads_tab, "Job",
                        lambda *a, **k: dl_jobs.append(FakeJob()) or dl_jobs[-1])
    from tkinter import ttk
    monkeypatch.setattr(ttk.Progressbar, "start", lambda self, interval=None: None)
    seen = {}

    def first_run(root, made):
        app, inv = made["app"], made["InventoryTab"]
        assert pump(root, lambda: len(inv.all_rows) == 3)
        for r in sorted(inv.all_rows, key=lambda r: r["entry"].name):
            app.generate(r["entry"], show=False)
        job = FakeGenJob.made[0]
        assert pump(root, lambda: len(job.started) == 1)   # A is being generated
        made["DownloadsTab"].add_entry(entries("X - Song")[0])
        # saved shortly after each change, so a crash loses nothing
        assert pump(root, lambda: (queuestate.load().get("generator") or {}).get(
            "items", [{}])[0].get("state") == "working", timeout=5)
        seen["dl_saved"] = [i["artist"] for i in queuestate.load()["downloads"]["items"]]

    run_main_window(monkeypatch, first_run)              # then the window closes
    assert seen["dl_saved"] == ["X"]
    FakeGenJob.made = []

    def second_run(root, made):
        job = FakeGenJob.made[0]
        assert pump(root, lambda: len(job.started) == 1), "the queue didn't carry on"
        seen["started"] = job.started[0].mp3
        tree = next(w for w in widgets(root) if w.winfo_class() == "Treeview"
                    and tuple(w["columns"]) == ("n", "song", "status"))
        seen["rows"] = [tuple(tree.item(i, "values")[1:]) for i in tree.get_children()]
        seen["busy"] = made["app"].busy_folders()
        d = made["DownloadsTab"]
        seen["dl"] = [(i["artist"], i["state"]) for i in d.items]
        job.finish("done", "")

    run_main_window(monkeypatch, second_run)
    assert seen["started"].endswith("A - One.mp3")
    assert [r[0] for r in seen["rows"]] == ["A - One", "B - Two", "C - Three"]
    assert seen["rows"][0][1] == "Generating..."
    assert os.path.normcase(str(lib / "B - Two")) in {os.path.normcase(p)
                                                     for p in seen["busy"]}
    assert seen["dl"] == [("X", "waiting")]


def test_a_paused_generator_queue_stays_paused(tmp_path, monkeypatch, no_display_check):
    lib = tmp_path / "lib"
    a = make_song(lib, "A - One")
    settings.put("library", str(lib))
    queuestate.save({"paused": True, "items": [
        {"mp3": str(a / "A - One.mp3"), "artist": "A", "title": "One", "name": "A - One",
         "state": "waiting", "status": "Waiting"},
        {"mp3": str(lib / "Gone - Song" / "Gone - Song.mp3"), "artist": "Gone",
         "title": "Song", "state": "waiting", "status": "Waiting"}]}, {})
    FakeGenJob.made = []
    monkeypatch.setattr(gui, "Job", FakeGenJob)
    seen = {}

    def check(root, made):
        end = time.time() + 1.5
        while time.time() < end:
            root.update()
            time.sleep(0.02)
        seen["started"] = FakeGenJob.made[0].started
        start = next(w for w in widgets(root) if w.winfo_class() == "TButton"
                     and w.cget("text") == "Start Queue")
        seen["start_on"] = start.instate(["!disabled"])
        tree = next(w for w in widgets(root) if w.winfo_class() == "Treeview"
                    and tuple(w["columns"]) == ("n", "song", "status"))
        seen["rows"] = [tree.item(i, "values")[1] for i in tree.get_children()]

    run_main_window(monkeypatch, check)
    assert seen["started"] == [] and seen["start_on"]
    assert seen["rows"] == ["A - One"]                   # a song that's gone is left out
