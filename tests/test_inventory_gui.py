"""Inventory tab, table widget and the tabbed main window pieces.
Tk parts are skipped without a display."""
import os
import types

import pytest

from ultrastar import inventory_tab, library
from ultrastar.table import sort_key

tk = pytest.importorskip("tkinter")


def row(artist, title, year="", genre="", cover=True, chart=True, folder=None):
    e = library.SongEntry(folder=folder or f"/lib/{artist} - {title}", artist=artist,
                          title=title, year=year, genre=genre, cover="c" if cover else "",
                          video="v", mp3="m", chart="t" if chart else "")
    return inventory_tab.to_row(e)


def test_live_filter_matches_all_words_any_order():
    r = row("Oasis", "Champagne Supernova", "1995", "Britpop")
    assert inventory_tab.matches(r, ["super", "oasis"])
    assert inventory_tab.matches(r, ["britpop"]) and inventory_tab.matches(r, ["1995"])
    assert not inventory_tab.matches(r, ["blur"])
    assert inventory_tab.matches(r, [])


def test_show_missing_filters():
    full, nocover = row("A", "B"), row("C", "D", cover=False)
    assert not inventory_tab.matches(full, [], "Missing anything")
    assert inventory_tab.matches(nocover, [], "Missing cover")
    assert not inventory_tab.matches(nocover, [], "Missing UltraStar file")


def test_date_added_column_text_tip_and_filter():
    e = library.SongEntry(folder="/lib/A - B", artist="A", title="B",
                          added=1764930000.0)          # 2025-12-05, local time
    r = inventory_tab.to_row(e)
    assert r["added"] == inventory_tab.added_text(1764930000.0)
    assert len(r["added"]) == 10 and r["added"].startswith("2025-12-0")
    assert inventory_tab.cell_tip(r, "added").startswith("Added " + r["added"] + " ")
    assert inventory_tab.matches(r, ["added=2025-12"])
    assert not inventory_tab.matches(r, ["added=2026"])
    unknown = inventory_tab.to_row(library.SongEntry(folder="/lib/C - D"))
    assert unknown["added"] == "" and unknown["added_ts"] is None
    assert inventory_tab.cell_tip(unknown, "added") == ""
    assert inventory_tab.matches(unknown, ["added="])


def test_sort_key_numbers_text_blanks():
    assert sorted(["b", "", "10", "A", "9"], key=sort_key) == ["9", "10", "A", "b", ""]


@pytest.fixture
def root():
    try:
        r = tk.Tk()
    except tk.TclError as e:
        pytest.skip(f"no display: {e}")
    r.geometry("1000x600")
    yield r
    try:
        r.destroy()
    except tk.TclError:
        pass


def make_app(root, lib, **kw):
    def run_bg(fn, done, failed=None, progress=None):
        try:
            done(fn(progress or (lambda t: None)))
        except Exception as e:
            (failed or (lambda err: None))(e)
    app = types.SimpleNamespace(root=root, library=lambda: str(lib), run_bg=run_bg,
                                editor_running=lambda: False, downloads_running=lambda: False,
                                loaded=[], generated=[])
    app.load_in_editor = app.loaded.append
    app.generate = app.generated.append
    app.__dict__.update(kw)
    return app


def song(lib, name, chart=True, cover=True):
    d = lib / name
    d.mkdir()
    (d / f"{name}.mp3").write_bytes(b"x")
    if cover:
        (d / f"{name}.jpg").write_bytes(b"x")
    if chart:
        a, t = name.split(" - ")
        (d / f"{name}.txt").write_text(f"#TITLE:{t}\n#ARTIST:{a}\n#BPM:300\n: 0 1 1 x\nE\n")
    return d


def test_inventory_scan_filter_select_and_buttons(tmp_path, root):
    song(tmp_path, "Oasis - Wonderwall")
    song(tmp_path, "Oasis - Champagne Supernova", cover=False)
    song(tmp_path, "Blur - Song 2", chart=False)
    app = make_app(root, tmp_path)
    from tkinter import ttk
    f = ttk.Frame(root)
    f.pack(fill="both", expand=True)
    inv = inventory_tab.InventoryTab(f, app)
    root.update()
    inv.rescan()
    root.update()
    t = inv.table
    assert [r["title"] for r in t.rows] == ["Song 2", "Champagne Supernova", "Wonderwall"]
    assert inv.buttons["Load in Generator"].instate(["disabled"])     # nothing selected
    inv.query.set("oasis wonder")
    inv.refilter()
    assert [r["title"] for r in t.rows] == ["Wonderwall"]
    assert inv.count.cget("text") == "1 of 3 songs"
    inv.query.set("")
    inv.show.set("Missing cover")
    inv.refilter()
    assert [r["title"] for r in t.rows] == ["Champagne Supernova"]
    inv.show.set("All songs")
    inv.refilter()
    # clicking a row selects it (no action); buttons then work on it
    y = t.HEAD_H + t.ROW_H // 2
    t._click(types.SimpleNamespace(x=80, y=y))
    assert t.selected_row()["title"] == "Song 2" and not app.loaded
    assert inv.buttons["Preview Song"].instate(["disabled"])          # no chart
    assert not inv.buttons["Load in Generator"].instate(["disabled"])
    inv.buttons["Load in Generator"].invoke()
    assert app.loaded[0].title == "Song 2"
    t.move(1)
    assert t.selected_row()["title"] == "Champagne Supernova"
    t.sort("title")
    assert [r["title"] for r in t.rows][0] == "Champagne Supernova"
    t.redraw()


def test_destructive_actions_need_confirmation(tmp_path, root, monkeypatch):
    from tkinter import messagebox, ttk
    d = song(tmp_path, "Oasis - Wonderwall")
    app = make_app(root, tmp_path)
    f = ttk.Frame(root)
    f.pack(fill="both", expand=True)
    inv = inventory_tab.InventoryTab(f, app)
    inv.rescan()
    root.update()
    inv.table.select(str(d))
    answers = []
    monkeypatch.setattr(messagebox, "askyesno", lambda *a, **k: answers.pop(0))
    trashed = []
    monkeypatch.setattr(library, "send_to_trash", trashed.append)
    answers[:] = [False]
    inv.delete()
    assert trashed == [] and d.exists()
    answers[:] = [True]
    inv.delete()
    assert trashed == [str(d)]
    inv.table.select(str(d))
    answers[:] = [False]
    inv.generate()
    assert app.generated == []
    answers[:] = [True]
    inv.generate()
    assert app.generated and (d / "Oasis - Wonderwall.txt.bak").exists()
    monkeypatch.setattr(inventory_tab, "ask_artist_title", lambda *a: ("Oasis", "Wonderwall 2"))
    answers[:] = [False]
    inv.rename()
    assert d.exists()
    answers[:] = [True]
    inv.rename()
    assert (tmp_path / "Oasis - Wonderwall 2" / "Oasis - Wonderwall 2.txt").exists()


def test_accuracy_report_button(tmp_path, root, monkeypatch):
    from tkinter import messagebox, ttk

    from ultrastar import feedback
    song(tmp_path, "Oasis - Wonderwall")
    out = tmp_path / "fb"
    monkeypatch.setattr(feedback, "FEEDBACK_DIR", str(out))
    asked = []
    monkeypatch.setattr(messagebox, "askyesno", lambda *a, **k: asked.append(a) or False)
    app = make_app(root, tmp_path)
    f = ttk.Frame(root)
    f.pack(fill="both", expand=True)
    inv = inventory_tab.InventoryTab(f, app)
    inv.rescan()
    root.update()
    assert inv.report_btn.instate(["disabled"])          # nothing ticked yet
    inv.table.check_all(True)
    inv.report_btn.invoke()
    assert (out / "latest.md").exists() and asked
    assert "0 edited chart(s)" in inv.status.cget("text")
    assert not inv.report_btn.instate(["disabled"])


def test_ticks_all_none_and_filter_clear(tmp_path, root):
    from tkinter import ttk
    for n in ("Oasis - Wonderwall", "Oasis - Champagne Supernova", "Blur - Song 2"):
        song(tmp_path, n)
    app = make_app(root, tmp_path)
    f = ttk.Frame(root)
    f.pack(fill="both", expand=True)
    inv = inventory_tab.InventoryTab(f, app)
    inv.rescan()
    root.update()
    t = inv.table
    assert all(b.instate(["disabled"]) for b in inv.batch_buttons)
    # click the tick box of the first row: ticks it, doesn't select it
    t._click(types.SimpleNamespace(x=15, y=t.HEAD_H + t.ROW_H // 2))
    assert len(t.checked) == 1 and t.selected is None
    assert not inv.gen_btn.instate(["disabled"]) and inv.ticked.cget("text") == "1 selected"
    # filter + All ticks only what is shown; ticks survive clearing the filter
    inv.query.set("oasis")
    inv.refilter()
    root.update()
    assert inv.clear_btn.winfo_ismapped()
    t.check_all(True)
    assert len(t.checked) == 3
    inv.clear_btn.invoke()
    root.update()
    assert inv.query.get() == "" and not inv.clear_btn.winfo_ismapped()
    assert len(t.rows) == 3 and len(inv.checked()) == 3
    t._click(types.SimpleNamespace(x=15, y=5))           # header box: all ticked -> none
    assert not t.checked
    t.redraw()


def test_batch_generate_queues_the_ticked_songs_on_the_generator(tmp_path, root, monkeypatch):
    # the Generator tab's queue runs them one after another (test_main_window_gui)
    from tkinter import messagebox, ttk
    for n in ("A - One", "B - Two"):
        song(tmp_path, n)
    app = make_app(root, tmp_path)
    app.generate = lambda e: app.generated.append(e.name) or True
    f = ttk.Frame(root)
    f.pack(fill="both", expand=True)
    inv = inventory_tab.InventoryTab(f, app)
    inv.rescan()
    t = inv.table
    asked = []
    monkeypatch.setattr(messagebox, "askyesno", lambda *a, **k: asked.append(a) or True)
    t.check_all(True)
    inv.generate_checked()
    assert app.generated == ["A - One", "B - Two"] and "REPLACED" in asked[0][1]
    assert "Added 2 song(s)" in inv.status.cget("text")
    assert not inv.gen_btn.instate(["disabled"])          # more can be added any time
    assert (tmp_path / "A - One" / "A - One.txt.bak").exists()


def test_batch_generate_leaves_out_blank_mp3s_for_repair(tmp_path, root, monkeypatch):
    """A damaged mp3 (blank on disk) would only stop its run: it is left out,
    remembered and listed under Needs repair, instead of 120 failed runs."""
    from tkinter import messagebox, ttk
    for n in ("A - One", "B - Two"):
        song(tmp_path, n, chart=False)
    (tmp_path / "B - Two" / "B - Two.mp3").write_bytes(b"ID3\x04" + b"\0" * 400_000)
    app = make_app(root, tmp_path)
    app.generate = lambda e: app.generated.append(e.name) or True
    f = ttk.Frame(root)
    f.pack(fill="both", expand=True)
    inv = inventory_tab.InventoryTab(f, app)
    inv.rescan()
    warned = []
    monkeypatch.setattr(messagebox, "askyesno", lambda *a, **k: True)
    monkeypatch.setattr(messagebox, "showwarning", lambda *a, **k: warned.append(a))
    inv.table.check_all(True)
    inv.generate_checked()
    assert app.generated == ["A - One"]
    assert "B - Two" in warned[0][1] and "Needs repair" in warned[0][1]
    assert library.issue_of(str(tmp_path / "B - Two")) == "damaged on disk: mp3"
    rows = [r for r in inv.all_rows if inventory_tab.matches(r, [], "Needs repair")]
    assert [r["entry"].name for r in rows] == ["A - One", "B - Two"]   # A has no video
    assert inventory_tab.needs_repair(rows[1]["entry"]) == ["video", "mp3"]


def test_filter_fields_blanks_and_ranges():
    a = row("Oasis", "Wonderwall", "1995", "Britpop")
    b = row("Blur", "Song 2", "", "", cover=False)
    m = inventory_tab.matches
    assert m(a, "year=1995") and not m(b, "year=1995")
    assert m(b, "year=") and not m(a, "year=")            # blank year
    assert m(a, "genre!=") and m(b, "genre!=rock")
    assert m(a, "year=1990-1999") and m(a, "year>=1995") and not m(a, "year<1995")
    assert m(b, "cover=no") and not m(a, "cover=no") and m(a, "cover=yes")
    assert m(a, "art=oasis -live") and not m(a, "-wonder")
    assert m(a, "genre=rock|britpop") and m(a, '"wonder"')


def test_known_issue_counts_as_missing_music_and_needs_repair():
    e = library.SongEntry(folder="/lib/A - B", artist="A", title="B", video="v", mp3="m",
                          chart="t", cover="c", issue="damaged mp3")
    r = inventory_tab.to_row(e)
    assert r["mp3"] is False
    assert inventory_tab.matches(r, [], "Missing music")
    assert inventory_tab.matches(r, [], "Known issue") and inventory_tab.matches(r, "issue=dam")
    assert inventory_tab.needs_repair(e) == ["mp3"]
    ok = library.SongEntry(folder="/lib/C - D", artist="C", title="D", mp3="m")
    assert inventory_tab.needs_repair(ok) == ["video"]
    assert not inventory_tab.matches(inventory_tab.to_row(ok), [], "Known issue")


def test_damaged_files_on_disk_count_as_missing_and_need_repair():
    e = library.SongEntry(folder="/lib/A - B", artist="A", title="B", video="v", mp3="m",
                          chart="t", cover="c", issue=library.disk_damage_issue(["video"]))
    r = inventory_tab.to_row(e)
    assert r["mp3"] is True and r["video"] is False and r["cover"] is True
    assert inventory_tab.needs_repair(e) == ["video"]
    e.issue = library.disk_damage_issue(["mp3", "video", "cover"])
    r = inventory_tab.to_row(e)
    assert (r["mp3"], r["video"], r["cover"]) == (False, False, False)
    assert inventory_tab.needs_repair(e) == ["video", "mp3"]
    e.issue = library.disk_damage_issue(["cover"])           # Find Cover's job, not Repair's
    assert inventory_tab.needs_repair(e) == [] and inventory_tab.matches(
        inventory_tab.to_row(e), [], "Missing cover")


def test_health_check_remembers_and_forgets_damaged_files(tmp_path):
    from ultrastar import health
    a = library.SongEntry(folder=str(tmp_path / "A - B"), mp3="m", issue="damaged mp3")
    b = library.SongEntry(folder=str(tmp_path / "C - D"), mp3="m",
                          issue=library.disk_damage_issue(["mp3"]))
    c = library.SongEntry(folder=str(tmp_path / "E - F"), mp3="m", issue="damaged mp3")
    for e in (a, b, c):
        library.set_issue(e.folder, e.issue)
    report = {a.folder: [health.Problem(a.folder, "error", "x", damaged="mp3"),
                         health.Problem(a.folder, "error", "y", damaged="video")]}
    assert inventory_tab.sync_damage([a, b, c], report)
    assert library.issue_of(a.folder) == "damaged on disk: mp3, video"
    assert library.issue_of(b.folder) == ""             # replaced since: reads fine now
    assert library.issue_of(c.folder) == "damaged mp3"  # a run's finding stays
    a.issue = library.issue_of(a.folder)
    assert not inventory_tab.sync_damage([a], report)


def test_library_shows_loading_while_it_is_read(tmp_path, root):
    from tkinter import ttk
    song(tmp_path, "A - One")
    seen = []

    def run_bg(fn, done, failed=None, progress=None):
        seen.append((inv.table.empty_text, list(inv.table.rows), inv.count.cget("text")))
        done(fn(progress or (lambda t: None)))
    app = make_app(root, tmp_path, run_bg=run_bg)
    f = ttk.Frame(root)
    f.pack(fill="both", expand=True)
    inv = inventory_tab.InventoryTab(f, app)
    inv.rescan()
    assert seen[0] == (inventory_tab.LOADING, [], "Loading...")
    assert len(inv.table.rows) == 1 and inv.table.empty_text != inventory_tab.LOADING


def test_repair_queues_missing_video_and_music(tmp_path, root, monkeypatch):
    from tkinter import messagebox, ttk
    d = song(tmp_path, "A - One")                        # has music, no video
    song(tmp_path, "B - Two")
    (tmp_path / "B - Two" / "B - Two.mp4").write_bytes(b"v")
    queued = []
    app = make_app(root, tmp_path, queue_repair=lambda e, need: queued.append(
        (e.name, need)) or 1)
    f = ttk.Frame(root)
    f.pack(fill="both", expand=True)
    inv = inventory_tab.InventoryTab(f, app)
    inv.rescan()
    monkeypatch.setattr(messagebox, "askyesno", lambda *a, **k: True)
    inv.table.check_all(True)
    inv.repair_checked()
    assert queued == [("A - One", ["video"])]           # B - Two has everything
    library.set_issue(str(d), "damaged mp3")
    inv.rescan()
    queued.clear()
    inv.repair_checked()
    assert queued == [("A - One", ["video", "mp3"])]
    queued.clear()
    inv.table.check_all(False)
    inv.table.select(str(tmp_path / "B - Two"))
    inv.repair()                                         # on request, even when complete
    assert queued == [("B - Two", ["video", "mp3"])]


def test_batch_delete_confirms_and_trashes_ticked_only(tmp_path, root, monkeypatch):
    from tkinter import messagebox, ttk
    a, b = song(tmp_path, "A - One"), song(tmp_path, "B - Two")
    app = make_app(root, tmp_path)
    f = ttk.Frame(root)
    f.pack(fill="both", expand=True)
    inv = inventory_tab.InventoryTab(f, app)
    inv.rescan()
    trashed = []
    monkeypatch.setattr(library, "send_to_trash", trashed.append)
    inv.table.toggle(str(b))
    monkeypatch.setattr(messagebox, "askyesno", lambda *a, **k: False)
    inv.delete_checked()
    assert trashed == []
    monkeypatch.setattr(messagebox, "askyesno", lambda *a, **k: True)
    inv.delete_checked()
    assert trashed == [str(b)]


def test_one_selected_song_bar_and_busy_songs_are_protected(tmp_path, root, monkeypatch):
    # clicking a row selects just it; Ctrl/Shift add; one-song actions need one;
    # songs in the Generator queue can't be written to from the Inventory
    from tkinter import messagebox, ttk
    for n in ("A - One", "B - Two", "C - Three"):
        song(tmp_path, n)
    busy = set()
    app = make_app(root, tmp_path, busy_folders=lambda: busy)
    f = ttk.Frame(root)
    f.pack(fill="both", expand=True)
    inv = inventory_tab.InventoryTab(f, app)
    inv.rescan()
    root.update()
    t, b = inv.table, inv.buttons
    assert "UltraStar File Editor" not in b and "Load in Generator" in b
    y = lambda i: t.HEAD_H + t.ROW_H * i + t.ROW_H // 2       # noqa: E731
    t._click(types.SimpleNamespace(x=120, y=y(0), state=0))
    assert len(t.checked) == 1 and not b["Rename..."].instate(["disabled"])
    t._click(types.SimpleNamespace(x=120, y=y(2), state=0x1))   # Shift: range
    assert len(t.checked) == 3 and inv.ticked.cget("text") == "3 selected"
    assert b["Rename..."].instate(["disabled"]) and b["Load in Generator"].instate(["disabled"])
    assert not b["Find Cover(s)"].instate(["disabled"])
    t._click(types.SimpleNamespace(x=120, y=y(1), state=0x4))   # Ctrl: take one out
    assert len(t.checked) == 2
    t._click(types.SimpleNamespace(x=120, y=y(0), state=0))
    a = str(tmp_path / "A - One")
    busy.add(os.path.normcase(os.path.abspath(a)))
    inv.update_buttons()
    assert b["Rename..."].instate(["disabled"]) and b["Delete..."].instate(["disabled"])
    assert not b["Load in Generator"].instate(["disabled"])
    monkeypatch.setattr(messagebox, "askyesno", lambda *a, **k: True)
    trashed = []
    monkeypatch.setattr(library, "send_to_trash", trashed.append)
    t.check_all(True)
    inv.delete_any()
    assert len(trashed) == 2 and a not in trashed
    assert "left out" in inv.status.cget("text")


def _inventory(tmp_path, root, **kw):
    from tkinter import ttk
    app = make_app(root, tmp_path, **kw)
    f = ttk.Frame(root)
    f.pack(fill="both", expand=True)
    inv = inventory_tab.InventoryTab(f, app)
    root.update()
    inv.rescan()
    root.update()
    return app, inv


def test_health_check_lists_problems_selects_and_fixes(tmp_path, root, monkeypatch):
    from tkinter import messagebox
    song(tmp_path, "Oasis - Wonderwall")
    song(tmp_path, "Blur - Song 2", chart=False)
    app, inv = _inventory(tmp_path, root)
    inv.health_btn.invoke()
    root.update()
    dlg = [w for w in root.winfo_children() if isinstance(w, tk.Toplevel)][-1]
    assert dlg.title() == "Library Health Check"
    hd = inv._health_dialog
    probs = list(hd.problems.values())
    assert any(p.text == "no UltraStar file" for p in probs)
    assert any(p.fix == "preview" for p in probs)
    hd.tick_btn.invoke()                              # nothing picked: every listed song
    assert len(inv.table.checked) == 2
    inv.query.set("health=preview")
    inv.refilter()
    assert [r["title"] for r in inv.table.rows] == ["Wonderwall"]
    monkeypatch.setattr(messagebox, "askyesno", lambda *a, **k: True)
    hd.fix_btn.invoke()
    root.update()
    assert "#PREVIEWSTART" in open(tmp_path / "Oasis - Wonderwall" / "Oasis - Wonderwall.txt",
                                   encoding="utf-8").read()
    assert not any(p.fix for p in hd.problems.values())
    dlg.destroy()


def test_health_fix_runs_in_the_background(tmp_path, root, monkeypatch):
    """Fix works on a worker thread (run_bg): hundreds of chart rewrites on a
    USB drive used to leave the window "Not Responding"."""
    from tkinter import messagebox
    song(tmp_path, "Oasis - Wonderwall")
    app, inv = _inventory(tmp_path, root)
    inv.health_btn.invoke()
    root.update()
    hd = inv._health_dialog
    jobs = []
    app.run_bg = lambda fn, done, failed=None, progress=None: jobs.append(
        (fn, done, progress))
    monkeypatch.setattr(messagebox, "askyesno", lambda *a, **k: True)
    hd.fix_btn.invoke()
    chart = tmp_path / "Oasis - Wonderwall" / "Oasis - Wonderwall.txt"
    assert len(jobs) == 1 and "#PREVIEWSTART" not in chart.read_text(encoding="utf-8")
    assert hd.fix_btn.instate(["disabled"])              # not twice at once
    fn, done, progress = jobs.pop()
    said = []
    result = fn(said.append)                             # the worker's part
    assert said == ["Fixing 1 of 1: Oasis - Wonderwall"]
    done(result)                                         # back on the window's thread
    assert "#PREVIEWSTART" in chart.read_text(encoding="utf-8")
    assert not any(p.fix for p in hd.problems.values())
    assert hd.status.cget("text") == "Fixed 1"
    hd.win.destroy()


def press(root, widget, key):
    """Type a key into a widget (the window has to have focus)."""
    widget.focus_force()
    root.update()
    widget.event_generate(key, when="now")
    root.update()


def test_delete_key_asks_then_trashes_and_lists_answer_ctrl_a(tmp_path, root, monkeypatch):
    """The Delete key is the Delete... button (it asks first); Ctrl+A in the
    Health Check list selects every problem."""
    from tkinter import messagebox
    a = song(tmp_path, "A - One")
    song(tmp_path, "B - Two", chart=False)
    app, inv = _inventory(tmp_path, root)
    trashed, asked = [], []
    monkeypatch.setattr(library, "send_to_trash", trashed.append)
    monkeypatch.setattr(messagebox, "askyesno", lambda *a, **k: asked.append(1) or False)
    press(root, inv.table.canvas, "<Delete>")          # nothing selected: nothing asked
    assert asked == []
    inv.table.checked = {str(a)}
    inv.table.select(str(a))
    inv.update_buttons()
    press(root, inv.table.canvas, "<Delete>")
    assert asked == [1] and trashed == []              # "no": nothing goes
    monkeypatch.setattr(messagebox, "askyesno", lambda *a, **k: True)
    press(root, inv.table.canvas, "<Delete>")
    assert trashed == [str(a)]
    inv.health_btn.invoke()
    root.update()
    hd = inv._health_dialog
    press(root, hd.tree, "<Control-a>")
    assert len(hd.tree.selection()) == len(hd.problems) >= 2
    hd.win.destroy()


def test_confidence_column_and_backups_dialog(tmp_path, root, monkeypatch):
    from tkinter import messagebox

    from ultrastar import backups
    d = song(tmp_path, "Oasis - Wonderwall")
    chart = str(d / "Oasis - Wonderwall.txt")
    backups.make_backup(chart, "before Generate")
    open(chart, "w", encoding="utf-8").write("#TITLE:Wonderwall\n#ARTIST:Oasis\n#BPM:300\n"
                                             ": 0 1 1 new\nE\n")
    app, inv = _inventory(tmp_path, root)
    r = inv.table.rows[0]
    assert r["conf"] is None and inv.table.cell_tip(r, "conf") == ""
    assert "agreement" in inv.table.head_tips["conf"]
    inv.table.select(r["id"])
    inv.table.checked = {r["id"]}
    inv.update_buttons()
    assert not inv.buttons["Backups..."].instate(["disabled"])
    inv.buttons["Backups..."].invoke()
    root.update()
    bd = inv._backup_dialog
    assert bd.tree.get_children() == ("0",)
    bd.tree.selection_set("0")
    bd._buttons()
    monkeypatch.setattr(messagebox, "askyesno", lambda *a, **k: True)
    bd.restore_btn.invoke()
    assert ": 0 1 1 x" in open(chart, encoding="utf-8").read()


def test_scan_progress_says_how_long_and_why_when_slow():
    texts, now = [], [0.0]
    p = inventory_tab.scan_progress(texts.append, clock=lambda: now[0])
    p(0, 2230)
    assert texts[-1].endswith("0 of 2230 song folders read")
    now[0] = 30.0
    p(50, 2230)                              # 0.6 s a folder: a slow first read
    assert "50 of 2230" in texts[-1] and "min left" in texts[-1]
    assert "first time" in texts[-1]
    q = inventory_tab.scan_progress(texts.append, clock=lambda: now[0])
    now[0] = 0.0
    q(0, 2230)
    now[0] = 4.0
    q(1000, 2230)                            # quick: just the count and time left
    assert "s left" in texts[-1] and "first time" not in texts[-1]


def test_list_shows_before_the_mp3_tags_are_read(tmp_path, root, monkeypatch):
    from tkinter import ttk

    from ultrastar import library
    song(tmp_path, "A - One")                       # its chart has no year: mp3 tags
    monkeypatch.setattr(library, "read_tags", lambda p: {"year": "1999", "genre": "Pop"})
    jobs = []

    def run_bg(fn, done, failed=None, progress=None):  # run when the test says so
        jobs.append(lambda: done(fn(progress or (lambda t: None))))
    app = make_app(root, tmp_path, run_bg=run_bg)
    f = ttk.Frame(root)
    f.pack(fill="both", expand=True)
    inv = inventory_tab.InventoryTab(f, app)
    inv.rescan()
    jobs.pop(0)()                                   # the folders are read: rows show
    assert [(r["title"], r["year"]) for r in inv.table.rows] == [("One", "")]
    assert "year and genre" in inv.status.cget("text") and inv.scanning
    jobs.pop(0)()                                   # then the tags fill in
    assert [(r["title"], r["year"], r["genre"]) for r in inv.table.rows] == [
        ("One", "1999", "Pop")]
    assert not inv.scanning and inv.status.cget("text") == ""


def test_replace_video_dialog_queues_the_picked_or_pasted_video(tmp_path, root, monkeypatch):
    from tkinter import ttk

    from ultrastar.sources import ytmatch
    song(tmp_path, "A - One")
    cands = [{"url": "https://www.youtube.com/watch?v=a", "title": "A - One (Official)",
              "channel": "A", "duration": 200, "why": "official"},
             {"url": "https://www.youtube.com/watch?v=b", "title": "A - One (Live)",
              "channel": "x", "duration": 260, "why": "live"}]
    monkeypatch.setattr(ytmatch, "find", lambda a, t, length=0: {
        "best": cands[0], "candidates": cands, "chosen": False})
    queued = []
    app = make_app(root, tmp_path, queue_repair=lambda e, need, url="": queued.append(
        (e.name, need, url)) or 1)
    f = ttk.Frame(root)
    f.pack(fill="both", expand=True)
    inv = inventory_tab.InventoryTab(f, app)
    inv.rescan()
    inv.table.select(inv.table.rows[0]["id"])
    inv.update_buttons()
    assert inv.buttons["Replace Video..."].instate(["!disabled"])
    inv.replace_video()
    d = next(w for w in root.winfo_children() if w.winfo_class() == "Toplevel")
    assert d.title() == "Replace Video: A - One"
    d.destroy()
    dlg = inventory_tab.ReplaceVideoDialog(app, inv.entry(), lambda t: None)
    assert len(dlg.tree.get_children()) == 2
    dlg.use()                                          # nothing picked: stays open
    assert queued == [] and "Pick a video" in dlg.msg.cget("text")
    dlg.tree.selection_set("1")
    root.update()
    dlg.use()
    assert queued == [("A - One", ["video"], "https://www.youtube.com/watch?v=b")]
    dlg = inventory_tab.ReplaceVideoDialog(app, inv.entry(), lambda t: None)
    dlg.link.set("https://vimeo.com/12345")
    dlg.use()
    assert queued[-1] == ("A - One", ["video"], "https://vimeo.com/12345")
    assert not inventory_tab.video_url_ok("not a link") and \
        inventory_tab.video_url_ok("https://youtu.be/xyz")


def test_added_column_sorts_newest_first(tmp_path, root):
    from tkinter import ttk
    for n in ("A - Old", "B - New", "C - Middle"):
        song(tmp_path, n)
    app = make_app(root, tmp_path)
    f = ttk.Frame(root)
    f.pack(fill="both", expand=True)
    inv = inventory_tab.InventoryTab(f, app)
    inv.rescan()
    root.update()
    # same-day songs still sort by the time they came in, not by artist
    times = {"A - Old": 1000.0, "B - New": 3000.0, "C - Middle": 2000.0}
    for r in inv.all_rows:
        r["added_ts"] = times[r["entry"].name]
        r["added"] = "2026-12-05"
    inv.refilter()
    t = inv.table
    x0, x1 = t._xs[[c.key for c in t.columns].index("added")]
    t._click(types.SimpleNamespace(x=(x0 + x1) / 2, y=t.HEAD_H / 2))   # header click
    assert [r["title"] for r in t.rows] == ["New", "Middle", "Old"]
    t._click(types.SimpleNamespace(x=(x0 + x1) / 2, y=t.HEAD_H / 2))   # again: oldest first
    assert [r["title"] for r in t.rows] == ["Old", "Middle", "New"]


def multi_table(root, n=6):
    from ultrastar.table import Column, Table
    t = Table(root, [Column("tick", "", 30, kind="select"), Column("title", "Title", 200)])
    t.frame.pack(fill="both", expand=True)
    t.multi = True
    t.canvas.winfo_height = lambda: 600          # withdrawn root: no real size
    t.set_rows([{"id": f"r{i}", "title": f"Song {i}"} for i in range(n)])
    t.redraw()
    ids = [r["id"] for r in t.rows]
    y = lambda i: t.HEAD_H + t.ROW_H * i + t.ROW_H // 2       # noqa: E731
    ev = lambda i, state=0, x=120: types.SimpleNamespace(x=x, y=y(i), state=state)  # noqa
    return t, ids, ev


def test_ctrl_a_and_shift_ranges_like_a_file_manager(root):
    t, ids, ev = multi_table(root)
    assert t.select_all() == "break" and t.checked == set(ids)          # Ctrl+A
    t._click(ev(1))                                                     # plain click
    assert t.checked == {ids[1]}
    t._click(ev(4, state=0x1))                                          # Shift: 1..4
    assert t.checked == set(ids[1:5])
    t._click(ev(2, state=0x1))                     # Shift again: range from 1, shrinks
    assert t.checked == set(ids[1:3])
    t._click(ev(5, state=0x4))                     # Ctrl adds one and becomes the anchor
    t._click(ev(3, state=0x1))                     # Shift keeps the earlier picks
    assert t.checked == set(ids[1:6])
    t._click(ev(0))
    t.move(1, extend=True)                                              # Shift+Down
    t.move(1, extend=True)
    assert t.checked == set(ids[0:3]) and t.selected == ids[2]
    t.move(-1, extend=True)                                             # Shift+Up shrinks
    assert t.checked == set(ids[0:2])
    t.move("end", extend=True)                                          # Shift+End
    assert t.checked == set(ids)
    t.move(-1)                                    # a plain arrow: just that row again
    assert t.checked == {ids[4]}


def test_drag_over_rows_and_down_the_tick_column(root):
    t, ids, ev = multi_table(root)
    t._click(ev(1))
    t._drag_to(ev(3))                                                   # drag 1 -> 3
    assert t.checked == set(ids[1:4]) and t.selected == ids[3]
    t._drag_to(ev(2))                                                   # back up to 2
    assert t.checked == set(ids[1:3])
    t._drag = None                                                      # release
    t._click(ev(5, state=0x4))                                          # Ctrl+click 5
    t._drag_to(ev(4, state=0x4))                                        # Ctrl+drag adds
    assert t.checked == set(ids[1:3]) | {ids[4], ids[5]}
    t._drag = None
    t.check_all(False)
    t._click(ev(0, x=15))                                # tick column: tick row 0 ...
    t._drag_to(ev(2, x=15))                              # ... and every box crossed
    assert t.checked == set(ids[0:3])
    t._drag = None
    t._click(ev(1, x=15))                                # start on a ticked box: untick
    t._drag_to(ev(2, x=15))
    assert t.checked == {ids[0]}
    t._drag = None
    t._drag_to(ev(5))                                    # no button down: nothing
    assert t.checked == {ids[0]}


def test_ctrl_a_does_nothing_in_a_single_select_table(root):
    t, ids, ev = multi_table(root)
    t.multi = False
    t.select_all()
    assert not t.checked


def test_delete_on_a_drive_without_recycle_bin_asks_again(tmp_path, root, monkeypatch):
    """No Recycle Bin (USB stick): the files would be gone for good, so Delete
    asks a second time and only then deletes permanently."""
    from tkinter import messagebox, ttk
    d = song(tmp_path, "Oasis - Wonderwall")
    app = make_app(root, tmp_path)
    f = ttk.Frame(root)
    f.pack(fill="both", expand=True)
    inv = inventory_tab.InventoryTab(f, app)
    inv.rescan()
    root.update()
    inv.table.select(str(d))
    answers, asked, trashed = [], [], []
    monkeypatch.setattr(messagebox, "askyesno",
                        lambda title, msg, **k: asked.append(msg) or answers.pop(0))
    monkeypatch.setattr(library, "has_recycle_bin", lambda p: False)
    monkeypatch.setattr(library, "send_to_trash",
                        lambda p, permanent_ok=False: trashed.append((p, permanent_ok)))
    answers[:] = [True, False]                     # yes to the bin, no to "for good"
    inv.delete()
    assert trashed == [] and "no Recycle Bin" in asked[-1]
    answers[:] = [True, True]
    inv.delete()
    for _ in range(50):
        root.update()
        if trashed:
            break
    assert trashed == [(str(d), True)]


# ---- no disk work on the Tk thread (desk check v1.1.0: F2, F3, F4) ----------
def _deferred_app(root, tmp_path):
    jobs = []

    def run_bg(fn, done, failed=None, progress=None):  # run when the test says so
        def go():
            try:
                done(fn(progress or (lambda t: None)))
            except Exception as e:                     # noqa: BLE001
                (failed or (lambda err: None))(e)
        jobs.append(go)
    return make_app(root, tmp_path, run_bg=run_bg), jobs


def test_batch_generate_checks_and_copies_off_the_tk_thread(tmp_path, root, monkeypatch):
    from tkinter import messagebox, ttk

    from ultrastar import health
    a, b = song(tmp_path, "A - One"), song(tmp_path, "B - Two")
    app, jobs = _deferred_app(root, tmp_path)
    f = ttk.Frame(root)
    f.pack(fill="both", expand=True)
    inv = inventory_tab.InventoryTab(f, app)
    inv.rescan()
    while jobs:
        jobs.pop(0)()
    inv.table.checked = {str(a), str(b)}
    looked = []
    monkeypatch.setattr(health, "looks_blank", lambda p: looked.append(p) or "B - Two" in p)
    monkeypatch.setattr(messagebox, "askyesno", lambda *a, **k: True)
    warned = []
    monkeypatch.setattr(messagebox, "showwarning", lambda *a, **k: warned.append(a))
    inv.generate_checked()
    # asked, but nothing read or copied yet: that is the background job
    assert looked == [] and app.generated == [] and not (a / "A - One.txt.bak").exists()
    jobs.pop(0)()
    assert [e.name for e in app.generated] == ["A - One"] and (a / "A - One.txt.bak").exists()
    assert len(looked) == 2 and warned
    assert library.issue_kinds(library.issue_of(str(b))) == ["mp3"]


def test_rename_delete_and_refresh_run_in_the_background(tmp_path, root, monkeypatch):
    from tkinter import messagebox, ttk
    d = song(tmp_path, "A - One")
    app, jobs = _deferred_app(root, tmp_path)
    f = ttk.Frame(root)
    f.pack(fill="both", expand=True)
    inv = inventory_tab.InventoryTab(f, app)
    inv.rescan()
    while jobs:
        jobs.pop(0)()
    inv.table.select(str(d))
    monkeypatch.setattr(messagebox, "askyesno", lambda *a, **k: True)
    monkeypatch.setattr(inventory_tab, "ask_artist_title", lambda *a: ("A", "Two"))
    inv.rename()
    assert d.exists() and "Renaming" in inv.status.cget("text")
    jobs.pop(0)()                                   # the rename itself
    assert not d.exists() and (tmp_path / "A - Two").is_dir()
    read = []
    real = library.read_song
    monkeypatch.setattr(library, "read_song", lambda *a, **k: read.append(a) or real(*a, **k))
    assert read == []                               # the folder is re-read later...
    jobs.pop(0)()                                   # ...in the background
    assert read and [r["title"] for r in inv.table.rows] == ["Two"]
    trashed = []
    monkeypatch.setattr(library, "send_to_trash", trashed.append)
    inv.table.select(str(tmp_path / "A - Two"))
    inv.delete()
    assert trashed == []
    jobs.pop(0)()
    assert trashed == [str(tmp_path / "A - Two")]


def test_viewing_a_backup_points_at_the_real_mp3_and_tidies_up(tmp_path):
    """Backups > Open in Editor used to copy the whole mp3 to %TEMP%."""
    import shutil
    d = song(tmp_path, "A - One")
    chart = d / "A - One.txt"
    bak = tmp_path / "copy.bak"
    shutil.copyfile(chart, bak)
    mp3 = d / "A - One.mp3"
    folder, tmp = inventory_tab.backup_view_copy(str(bak), str(chart), str(mp3))
    try:
        assert os.listdir(folder) == ["A - One.txt"]           # no mp3 copy
        from ultrastar.chartdoc import ChartDoc
        assert os.path.samefile(ChartDoc(tmp).song()["mp3"], mp3)
        # a later view removes view folders older than a day
        old = os.path.getmtime(folder)
        f2, _ = inventory_tab.backup_view_copy(str(bak), str(chart), str(mp3), now=old + 90000)
        assert not os.path.exists(folder) and os.path.isdir(f2)
        shutil.rmtree(f2)
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def test_one_failed_song_does_not_stop_year_genre_or_covers(tmp_path, root, monkeypatch):
    """M6: each song is tried; the failures are listed once at the end."""
    from tkinter import messagebox, ttk

    from ultrastar.sources import cover, songinfo
    for n in ("A - One", "B - Two", "C - Three"):
        song(tmp_path, n, cover=False)
    app = make_app(root, tmp_path)
    f = ttk.Frame(root)
    f.pack(fill="both", expand=True)
    inv = inventory_tab.InventoryTab(f, app)
    inv.rescan()
    inv.table.checked = {r["id"] for r in inv.table.rows}
    monkeypatch.setattr(messagebox, "askyesno", lambda *a, **k: True)
    errors = []
    monkeypatch.setattr(messagebox, "showerror", lambda title, msg, **k: errors.append(msg))

    def lookup(artist, title, log=None):
        if title == "Two":
            raise OSError("offline")
        return {"year": "1999", "genre": "Pop", "source": "x"}
    monkeypatch.setattr(songinfo, "lookup", lookup)
    yd = inv.fill_missing_info()                # looks up, lists, writes on Save Ticked
    assert "1 failed" in yd.status.cget("text") and "B - Two: offline" in errors[-1]
    yd.save_btn.invoke()
    for n, t in (("A - One", "One"), ("C - Three", "Three")):
        assert "#YEAR:1999" in (tmp_path / n / f"{n}.txt").read_text()
    yd.win.destroy()

    def auto_cover(artist, title, dst):
        if title == "One":
            raise OSError("no network")
        open(dst, "wb").write(b"jpg")
        return dst, "x"
    monkeypatch.setattr(cover, "auto_cover", auto_cover)
    inv.table.checked = {r["id"] for r in inv.table.rows}
    inv.find_missing_covers()
    assert (tmp_path / "C - Three" / "C - Three.jpg").exists()
    assert (tmp_path / "B - Two" / "B - Two.jpg").exists() and "A - One: no network" in errors[-1]


def test_delete_forgets_the_known_issue_and_busy_list_is_built_once(tmp_path, root,
                                                                     monkeypatch):
    """L3: a later download into a folder of the same name starts clean.
    L6: app.busy_folders() is asked once per action, not once per song."""
    from tkinter import messagebox, ttk
    ds = [song(tmp_path, n) for n in ("A - One", "B - Two", "C - Three")]
    asked = []
    app = make_app(root, tmp_path, busy_folders=lambda: asked.append(1) or set())
    f = ttk.Frame(root)
    f.pack(fill="both", expand=True)
    inv = inventory_tab.InventoryTab(f, app)
    inv.rescan()
    library.set_issue(str(ds[0]), "damaged mp3")
    inv.table.checked = {str(d) for d in ds}
    asked.clear()
    inv._free(inv.checked(), "x")
    inv._ok("write", inv.checked())
    assert len(asked) == 2
    monkeypatch.setattr(messagebox, "askyesno", lambda *a, **k: True)
    monkeypatch.setattr(library, "send_to_trash", lambda p: __import__("shutil").rmtree(p))
    inv.delete_checked()
    assert library.issue_of(str(ds[0])) == ""


def test_log_boxes_keep_only_the_newest_lines(root):
    import tkinter as tk

    from ultrastar import widgets
    t = tk.Text(root)
    for i in range(130):
        t.insert("end", f"line {i}\n")
        widgets.trim_log(t, keep=100)
    lines = t.get("1.0", "end-1c").splitlines()
    assert len(lines) <= 110 and lines[-1] == "line 129"


def test_health_fix_column_key_filter_and_undo_last_run(tmp_path, root, monkeypatch):
    """The Fix column says what can be done; the key is in the row text (the
    Inventory's health= filter finds one kind, also after a rescan); Undo Last
    Fix Run puts the run's charts back."""
    from tkinter import messagebox
    d = song(tmp_path, "Oasis - Wonderwall")
    chart = d / "Oasis - Wonderwall.txt"
    chart.write_text("#TITLE:Wonderwall\n#ARTIST:Oasis\n#BPM:300\n#GAP:12 ms\n"
                     ": 0 8 1 x\n: 4 2 1 y\n", encoding="utf-8")
    before = chart.read_bytes()
    song(tmp_path, "Blur - Song 2", chart=False)
    app, inv = _inventory(tmp_path, root)
    inv.health_btn.invoke()
    root.update()
    hd = inv._health_dialog
    labels = {p.key: hd.tree.item(i, "values")[3] for i, p in hd.problems.items()}
    assert labels["overlap"] == "Auto" and labels["gap"] == "Auto"
    assert labels["noend"] == "Auto" and labels["nochart"] == "Generate"
    assert any(hd.tree.item(i, "values")[2].startswith("[overlap] ") for i in hd.problems)
    assert hd.undo_btn.instate(["disabled"])
    assert hd.fix_btn.cget("text") == "Fix (4)" and hd.queue_btn.cget("text") == "Queue Fixes (1)"
    inv.rescan()
    root.update()
    inv.query.set("health=overlap")
    inv.refilter()
    assert [r["title"] for r in inv.table.rows] == ["Wonderwall"]
    monkeypatch.setattr(messagebox, "askyesno", lambda *a, **k: True)
    hd.fix_btn.invoke()
    root.update()
    text = chart.read_text(encoding="utf-8")
    assert ": 0 4 1 x" in text and "#GAP:12\n" in text and text.endswith("E\n")
    assert not any(p.folder == str(d) for p in hd.problems.values())   # re-checked: all gone
    assert hd.status.cget("text") == "Fixed 4"
    assert inv.health_texts.get(str(d)) is None
    assert not hd.undo_btn.instate(["disabled"])
    hd.undo_btn.invoke()
    root.update()
    assert chart.read_bytes() == before
    assert hd.status.cget("text") == "Put back 1 UltraStar file(s)"
    assert any(p.key == "overlap" for p in hd.problems.values())
    assert hd.undo_btn.instate(["disabled"])
    hd.win.destroy()


def test_health_queue_fixes_sends_songs_to_their_queues(tmp_path, root, monkeypatch):
    from tkinter import messagebox

    from ultrastar import health
    song(tmp_path, "A - Nochart", chart=False)                     # Generate
    rep = song(tmp_path, "B - Broken")                             # Repair: music + video
    song(tmp_path, "C - Nocover", cover=False)
    (tmp_path / "C - Nocover" / "C - Nocover.txt").write_text(
        "#TITLE:Nocover\n#ARTIST:C\n#COVER:gone.jpg\n#BPM:300\n#PREVIEWSTART:1\n"
        ": 0 1 1 x\nE\n", encoding="utf-8")                        # Find Cover
    song(tmp_path, "D - Busy", chart=False)                        # left out: queued already
    library.set_issue(str(rep), "damaged on disk: mp3, video")
    repairs, asked = [], []
    app, inv = _inventory(tmp_path, root, queue_repair=lambda e, need: repairs.append(
        (e.name, need)) or 1, busy_folders=lambda: {os.path.normcase(os.path.abspath(
            str(tmp_path / "D - Busy")))})
    covers = []
    monkeypatch.setattr(inv, "find_covers", lambda todo: covers.extend(e.name for e in todo))
    monkeypatch.setattr(health, "looks_blank", lambda p: False)
    inv.health_btn.invoke()
    root.update()
    hd = inv._health_dialog
    assert hd.queue_btn.cget("text") == "Queue Fixes (4)"     # D counted, then left out
    monkeypatch.setattr(messagebox, "askyesno", lambda t, msg, **k: asked.append(msg) or True)
    hd.queue_btn.invoke()
    root.update()
    assert "Repair: 1 song(s)" in asked[0] and "Find Cover: 1 song(s)" in asked[0]
    assert "Generate: 1 song(s)" in asked[0]
    assert repairs == [("B - Broken", ["video", "mp3"])]
    assert covers == ["C - Nocover"]
    assert [e.name for e in app.generated] == ["A - Nochart"]
    left = {p.name for p in hd.problems.values() if p.kind in ("repair", "cover", "generate")}
    assert left == {"D - Busy"}
    assert hd.status.cget("text") == "Queued: 1 repair(s), 1 cover search(es), 1 to generate"
    hd.win.destroy()


def test_queue_plan_merges_repairs_and_skips_generate_for_new_music():
    from ultrastar.health import Problem
    a, b = (library.SongEntry(folder=f"/lib/{n}") for n in ("A - B", "C - D"))
    ps = [Problem(a.folder, "error", "x", queue="repair", need=("mp3",)),
          Problem(a.folder, "error", "y", queue="repair", need=("video",)),
          Problem(a.folder, "error", "z", queue="generate"),
          Problem(b.folder, "error", "z", queue="generate"),
          Problem(b.folder, "error", "c", queue="cover"),
          Problem("/lib/gone", "error", "c", queue="cover")]
    plan = inventory_tab.queue_plan(ps, {a.folder: a, b.folder: b})
    assert plan == {"repair": [(a, ["video", "mp3"])], "cover": [b], "generate": [b]}


def test_better_videos_lists_finds_and_queues_the_chosen(tmp_path, root, monkeypatch):
    """Inventory > Better Video(s)...: rows for songs with a sharper match;
    Replace Selected queues each on Song Downloads as Replace Video does."""
    from tkinter import messagebox

    from ultrastar import videocheck
    for n in ("A - One", "B - Two"):
        song(tmp_path, n)
        (tmp_path / n / f"{n}.mp4").write_bytes(b"x")
    song(tmp_path, "C - Novideo")
    queued, asked = [], []
    app, inv = _inventory(tmp_path, root, queue_repair=lambda e, need, url="": queued.append(
        (e.name, need, url)) or 1)

    def check(e):
        if e.name == "A - One":
            return videocheck.Result(e, height=360, better={
                "url": "https://www.youtube.com/watch?v=new", "title": "A - One (Official "
                "Video)", "channel": "A", "score": 90, "height": 1080})
        return videocheck.Result(e, height=720, score=80, note="no better video found")
    monkeypatch.setattr(videocheck, "check_song", check)
    inv.table.check_all(True)
    inv.update_buttons()
    inv.buttons["Better Video(s)..."].invoke()
    root.update()
    bd = inv._better_dialog
    assert [r.entry.name for r in bd.results.values()] == ["A - One"]
    assert bd.tree.item("0", "values")[1:2] == ("360p",)
    assert bd.tree.item("0", "values")[4:7] == ("1080p", "High (90)", "Not recorded")
    assert bd.status.cget("text") == ("Checked 2 song(s): 1 better video(s); 1 without a "
                                      "video left to Repair")
    assert bd.replace_btn.instate(["disabled"]) and bd.stop_btn.instate(["disabled"])
    bd.tree.selection_set("0")
    root.update()
    assert bd.replace_btn.cget("text") == "Replace Selected (1)"
    monkeypatch.setattr(messagebox, "askyesno", lambda t, msg, **k: asked.append(msg) or True)
    bd.replace_btn.invoke()
    assert "A - One: 360p -> 1080p" in asked[0]
    assert queued == [("A - One", ["video"], "https://www.youtube.com/watch?v=new")]
    assert bd.results == {} and bd.tree.get_children() == ()
    bd.win.destroy()


def test_better_videos_runs_in_the_background_and_stops(tmp_path, root, monkeypatch):
    from ultrastar import videocheck
    for n in ("A - One", "B - Two"):
        song(tmp_path, n)
        (tmp_path / n / f"{n}.mp4").write_bytes(b"x")
    app, inv = _inventory(tmp_path, root)
    jobs = []
    app.run_bg = lambda fn, done, failed=None, progress=None: jobs.append((fn, done, progress))
    monkeypatch.setattr(videocheck, "check_song", lambda e: videocheck.Result(e, height=480))
    inv.better_videos([r["entry"] for r in inv.all_rows])
    bd = inv._better_dialog
    assert len(jobs) == 1 and not bd.stop_btn.instate(["disabled"])
    fn, done, progress = jobs.pop()
    bd.stop_btn.invoke()                          # before the worker starts: nothing checked
    done(fn(progress))
    assert bd.status.cget("text") == "Stopped after 0 of 2: 0 better video(s)"
    bd.win.destroy()


def test_health_check_offers_better_videos_for_its_songs(tmp_path, root, monkeypatch):
    from ultrastar import videocheck
    song(tmp_path, "A - One")
    (tmp_path / "A - One" / "A - One.mp4").write_bytes(b"x")
    song(tmp_path, "B - Two", chart=False)
    app, inv = _inventory(tmp_path, root)
    seen = []
    monkeypatch.setattr(videocheck, "check_song",
                        lambda e: seen.append(e.name) or videocheck.Result(e, height=480))
    inv.health_btn.invoke()
    root.update()
    hd = inv._health_dialog
    hd.video_btn.invoke()
    root.update()
    assert seen == ["A - One"]                    # B has no video: left to Repair
    inv._better_dialog.win.destroy()
    hd.win.destroy()


def test_replace_video_dialog_greys_out_age_restricted_videos(tmp_path, root, monkeypatch):
    from ultrastar.sources import video, ytmatch
    song(tmp_path, "A - One")
    cands = [{"url": "https://www.youtube.com/watch?v=a", "title": "A - One", "channel": "A",
              "duration": 200, "why": "official", "age_restricted": True}]
    monkeypatch.setattr(ytmatch, "find", lambda a, t, length=0: {
        "best": None, "candidates": cands, "chosen": False})
    queued = []
    app, inv = _inventory(tmp_path, root, queue_repair=lambda *a: queued.append(a) or 1)
    inv.table.select(inv.table.rows[0]["id"])
    dlg = inventory_tab.ReplaceVideoDialog(app, inv.entry(), lambda t: None)
    assert dlg.tree.item("0", "values")[3] == "age-restricted: can't be downloaded"
    assert dlg.tree.item("0", "tags") == ("off",)
    dlg.tree.selection_set("0")
    root.update()
    dlg.use()
    assert queued == [] and dlg.msg.cget("text") == video.AGE_RESTRICTED
    dlg.win.destroy()


def test_health_check_columns_sort_by_clicking_their_headings(tmp_path, root, monkeypatch):
    song(tmp_path, "B - Song", chart=False)                     # error, Generate
    song(tmp_path, "A - Song")                                  # info, Auto (preview)
    app, inv = _inventory(tmp_path, root)
    inv.health_btn.invoke()
    root.update()
    hd = inv._health_dialog
    t = hd.tree

    def col(c):
        return [t.set(i, c) for i in t.get_children()]
    hd.sorter.sort("song")
    assert col("song") == sorted(col("song")) and t.heading("song", "text") == "Song  ▲"
    hd.sorter.sort("song")                                      # again: reversed
    assert col("song") == sorted(col("song"), reverse=True)
    assert t.heading("song", "text") == "Song  ▼"
    hd.sorter.sort("sev")
    ranks = [inventory_tab.SEVERITY_RANK[v] for v in col("sev")]
    assert ranks == sorted(ranks) and t.heading("song", "text") == "Song"
    hd.sorter.sort("fix")
    assert col("fix")[0] == "Auto"
    hd.fill()                                                   # a refill keeps the order
    assert col("fix")[0] == "Auto"
    hd.win.destroy()


def test_tree_sorter_numbers_blanks_and_custom_keys(root):
    from tkinter import ttk

    from ultrastar.widgets import TreeSorter, mmss, seconds_of
    t = ttk.Treeview(root, columns=("n", "len"), show="headings")
    for v in (("10", "1:05 → 3:19"), ("9", "? → 0:59"), ("", "2:00 → 2:01")):
        t.insert("", "end", values=v)
    s = TreeSorter(t, {"len": lambda v: seconds_of(v) or 0})
    s.sort("n")
    assert [t.set(i, "n") for i in t.get_children()] == ["9", "10", ""]
    s.sort("len")
    assert [t.set(i, "len")[-4:] for i in t.get_children()] == ["0:59", "2:01", "3:19"]
    assert mmss(197.4) == "3:17" and mmss(0) == "" and seconds_of("x") is None


def test_better_videos_show_and_sort_lengths(tmp_path, root, monkeypatch):
    from ultrastar import videocheck
    for n in ("A - One", "B - Two"):
        song(tmp_path, n)
        (tmp_path / n / f"{n}.mp4").write_bytes(b"x")
    app, inv = _inventory(tmp_path, root)
    lens = {"A - One": (197, 199, 196), "B - Two": (240, 230, 238)}

    def check(e):
        vlen, new, music = lens[e.name]
        return videocheck.Result(e, height=360, video_len=vlen, music_len=music, better={
            "url": "u" + e.name, "title": "t", "channel": "c", "score": 90, "height": 720,
            "duration": new})
    monkeypatch.setattr(videocheck, "check_song", check)
    bd = inv.better_videos([r["entry"] for r in inv.all_rows])
    t = bd.tree
    rows = {t.set(i, "song"): (t.set(i, "music"), t.set(i, "len")) for i in t.get_children()}
    assert rows["A - One"] == ("3:16", "3:17 → 3:19")
    assert rows["B - Two"] == ("3:58", "4:00 → 3:50")
    bd.sorter.sort("len")
    assert [t.set(i, "song") for i in t.get_children()] == ["A - One", "B - Two"]
    bd.sorter.sort("music", desc=True)
    assert [t.set(i, "song") for i in t.get_children()] == ["B - Two", "A - One"]
    bd.win.destroy()


def test_resolution_column_fills_in_sorts_and_filters(tmp_path, root, monkeypatch):
    from ultrastar.sources import audio_extract
    sizes = {"A - Small": 360, "B - Big": 1080, "C - Mid": 720}
    for n in sizes:
        song(tmp_path, n)
        (tmp_path / n / f"{n}.mp4").write_bytes(b"x")
    song(tmp_path, "D - Novideo")
    monkeypatch.setattr(audio_extract, "probe_video", lambda p: (
        sizes[os.path.basename(os.path.dirname(p))], 200.0))
    app, inv = _inventory(tmp_path, root)
    root.update()
    res = {r["title"]: r["res"] for r in inv.all_rows}
    assert res == {"Small": "360p", "Big": "1080p", "Mid": "720p", "Novideo": ""}
    inv.table.sort("res")                                   # high to low first
    assert [r["title"] for r in inv.table.rows] == ["Big", "Mid", "Small", "Novideo"]
    inv.table.sort("res")
    assert [r["title"] for r in inv.table.rows][:3] == ["Small", "Mid", "Big"]
    inv.query.set("res<720")
    inv.refilter()
    assert [r["title"] for r in inv.table.rows] == ["Small"]
    inv.query.set("res=")
    inv.refilter()
    assert [r["title"] for r in inv.table.rows] == ["Novideo"]


def test_better_videos_match_levels_tooltips_and_sorting(tmp_path, root, monkeypatch):
    """The match columns say High / Medium / Low with the score, the current
    video "Not recorded" when the app doesn't know it; tooltips explain."""
    from ultrastar import videocheck
    for n in ("A - One", "B - Two"):
        song(tmp_path, n)
        (tmp_path / n / f"{n}.mp4").write_bytes(b"x")
    app, inv = _inventory(tmp_path, root)
    scores = {"A - One": (123, None), "B - Two": (60, 50)}

    def check(e):
        new, cur = scores[e.name]
        return videocheck.Result(e, height=360, score=cur, source={"title": "Old", "how":
                                 "remembered download", "url": "o"} if cur else {},
                                 better={"url": "u", "title": "t", "channel": "c",
                                         "score": new, "height": 720, "why": "title matches"})
    monkeypatch.setattr(videocheck, "check_song", check)
    bd = inv.better_videos([r["entry"] for r in inv.all_rows])
    t = bd.tree
    vals = {t.set(i, "song"): (t.set(i, "score"), t.set(i, "cur")) for i in t.get_children()}
    assert vals == {"A - One": ("High (123)", "Not recorded"),
                    "B - Two": ("Medium (60)", "Medium (50)")}
    bd.sorter.sort("score")
    assert [t.set(i, "song") for i in t.get_children()] == ["B - Two", "A - One"]
    bd.sorter.sort("cur", desc=True)
    assert [t.set(i, "song") for i in t.get_children()] == ["B - Two", "A - One"]
    assert t.heading("cur", "text") == "Current match  ▼"
    iid = next(i for i in t.get_children() if t.set(i, "song") == "A - One")
    assert "didn't keep which YouTube video" in bd._cell_tip(iid, "cur", {"cur":
                                                             videocheck.CURRENT_HELP})
    tip = bd._cell_tip(iid, "score", {"score": videocheck.MATCH_HELP})
    assert tip.startswith("High (123): title matches") and "High = 70 or more" in tip
    assert videocheck.match_text(44) == "Low (44)" and videocheck.match_text(None) ==         "Not recorded"
    bd.win.destroy()


def test_hovering_the_cover_cell_shows_the_cover(tmp_path, root):
    pytest.importorskip("PIL")
    import time

    from PIL import Image
    d = song(tmp_path, "A - One")
    Image.new("RGB", (600, 400), "red").save(d / "A - One.jpg")
    song(tmp_path, "B - Two")
    library.set_issue(str(tmp_path / "B - Two"), "damaged on disk: cover")
    song(tmp_path, "C - Three", cover=False)
    app, inv = _inventory(tmp_path, root)
    rows = {r["title"]: r for r in inv.all_rows}
    assert inventory_tab.cover_image(rows["One"], "title") is None
    assert inventory_tab.cover_image(rows["Three"], "cover") is None
    assert inventory_tab.cover_image(rows["Two"], "cover") == ("", "damaged cover")
    got = inventory_tab.cover_image(rows["One"], "cover")
    assert got == (str(d / "A - One.jpg"), "")
    hover = inv.table.image_hover
    hover.key = got
    hover._load(got, 10, 10)                      # read on a thread, shown on Tk's
    for _ in range(100):
        root.update()
        if hover.tip is not None:
            break
        time.sleep(0.02)
    assert hover.tip is not None and (hover.photo.width(), hover.photo.height()) == (200, 133)
    inv.table.scroll(3)                           # scrolling hides it
    assert hover.tip is None
    hover.key = ("", "damaged cover")
    hover._load(hover.key, 10, 10)
    label = hover.tip.winfo_children()[0]
    assert label.cget("text") == "damaged cover"
    hover.hide()


def test_watch_shows_a_candidate_with_the_song_when_it_has_a_chart(monkeypatch):
    from ultrastar import player, videoplayer
    calls = []
    monkeypatch.setattr(player, "watch_with_chart",
                        lambda app, url, chart, label="", report=None, fallback=None:
                        calls.append(("chart", chart)))
    monkeypatch.setattr(videoplayer, "show_video", lambda app, url, title="":
                        calls.append(("plain", title)))
    full = library.SongEntry(folder="/lib/A - B", chart="/lib/A - B/A - B.txt", mp3="m")
    bare = library.SongEntry(folder="/lib/C - D", mp3="m")
    inventory_tab.watch(None, full, "u", lambda t: None)
    inventory_tab.watch(None, bare, "u", lambda t: None)
    assert calls == [("chart", "/lib/A - B/A - B.txt"), ("plain", "C - D")]


def test_better_videos_found_after_a_replace_get_rows_of_their_own(tmp_path, root,
                                                                     monkeypatch):
    """Rows were named by how many results there were: after Replace Selected
    took a row out, the next find reused a name still in the list
    (TclError: Item 1 already exists, over and over while a search ran)."""
    from tkinter import messagebox

    from ultrastar import videocheck
    names = ("A - One", "B - Two", "C - Three")
    for n in names:
        song(tmp_path, n)
        (tmp_path / n / f"{n}.mp4").write_bytes(b"x")
    app, inv = _inventory(tmp_path, root, queue_repair=lambda e, need, url="": 1)
    jobs = []
    app.run_bg = lambda fn, done, failed=None, progress=None: jobs.append((done, progress))
    entries = {r["entry"].name: r["entry"] for r in inv.all_rows}
    bd = inv.better_videos([entries[n] for n in names])
    done, got = jobs.pop()

    def found(name):
        return videocheck.Result(entries[name], height=360, better={
            "url": "u" + name, "title": name, "channel": "c", "score": 90, "height": 720})
    got(found("A - One"))
    got(found("B - Two"))
    bd.tree.selection_set(next(i for i, r in bd.results.items() if r.entry.name == "A - One"))
    monkeypatch.setattr(messagebox, "askyesno", lambda *a, **k: True)
    bd.replace()                                   # A's row goes
    got(found("C - Three"))                        # used to reuse B's row name
    assert sorted(r.entry.name for r in bd.results.values()) == ["B - Two", "C - Three"]
    assert len(bd.tree.get_children()) == 2
    bd.win.destroy()



def test_year_genre_rechecks_every_song_and_writes_only_the_ticked(tmp_path, root,
                                                                   monkeypatch):
    """Year/Genre with several songs looks every one up, also those that have
    both; only differences are listed (ticked); unticked rows and songs where
    nothing was found are left alone."""
    from ultrastar.sources import songinfo
    charts = {"A - Set": ["#YEAR:1990", "#GENRE:Rock"], "B - Same": ["#YEAR:2001", "#GENRE:Pop"],
              "C - Mine": ["#YEAR:1970", "#GENRE:Soul"], "D - Unknown": []}
    for n, extra in charts.items():
        d = song(tmp_path, n, chart=False)
        a, t = n.split(" - ")
        lines = [f"#TITLE:{t}", f"#ARTIST:{a}"] + extra + ["#BPM:300", ": 0 1 1 x", "E"]
        (d / f"{n}.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    found = {"Set": ("1994", "Rock"), "Same": ("2001", "Pop"), "Mine": ("1971", "Funk"),
             "Unknown": ("", "")}
    asked = []
    monkeypatch.setattr(songinfo, "lookup", lambda a, t, log=None: asked.append(t) or {
        "year": found[t][0], "genre": found[t][1], "source": "x"})
    app, inv = _inventory(tmp_path, root)
    inv.table.checked = {r["id"] for r in inv.all_rows}
    yd = inv.fill_missing_info()
    assert sorted(asked) == ["Mine", "Same", "Set", "Unknown"]          # every song
    rows = {yd.tree.set(i, "song"): (yd.tree.set(i, "year"), yd.tree.set(i, "genre"))
            for i in yd.tree.get_children()}
    assert rows == {"A - Set": ("1990 → 1994", "Rock"),
                    "C - Mine": ("1970 → 1971", "Soul → Funk")}
    assert len(yd.tree.selection()) == 2 and yd.save_btn.cget("text") == "Save Ticked (2)"
    assert "1 not found" in yd.status.cget("text")
    mine = next(i for i in yd.tree.get_children() if yd.tree.set(i, "song") == "C - Mine")
    yd.tree.selection_remove(mine)                # set by hand on purpose: keep it
    yd.save_btn.invoke()
    text = {n: (tmp_path / n / f"{n}.txt").read_text(encoding="utf-8") for n in charts}
    assert "#YEAR:1994" in text["A - Set"] and "#GENRE:Rock" in text["A - Set"]
    assert "#YEAR:1970" in text["C - Mine"] and "#GENRE:Soul" in text["C - Mine"]
    assert "#YEAR" not in text["D - Unknown"]
    assert yd.tree.get_children() == (mine,)
    assert yd.status.cget("text") == "Saved year/genre for 1 song(s)"
    yd.win.destroy()


def test_year_genre_lookups_run_in_the_background_and_stop(tmp_path, root, monkeypatch):
    from ultrastar.sources import songinfo
    for n in ("A - One", "B - Two"):
        song(tmp_path, n)
    app, inv = _inventory(tmp_path, root)
    jobs = []
    app.run_bg = lambda fn, done, failed=None, progress=None: jobs.append((fn, done, progress))
    monkeypatch.setattr(songinfo, "lookup", lambda *a, **k: pytest.fail("stopped first"))
    inv.table.checked = {r["id"] for r in inv.all_rows}
    yd = inv.fill_missing_info()
    fn, done, progress = jobs.pop()
    yd.stop_btn.invoke()
    done(fn(progress))
    assert yd.status.cget("text") == "Stopped after 0 of 2: 0 with changes"
    yd.win.destroy()
