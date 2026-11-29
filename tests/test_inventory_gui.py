"""Inventory tab, table widget and the tabbed main window pieces.
Tk parts are skipped without a display."""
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
    assert inv.buttons["Load into Editor"].instate(["disabled"])     # nothing selected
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
    assert not inv.buttons["Load into Editor"].instate(["disabled"])
    inv.buttons["Load into Editor"].invoke()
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
    assert not inv.gen_btn.instate(["disabled"]) and inv.ticked.cget("text") == "1 ticked"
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


def test_batch_generate_runs_ticked_songs_in_turn(tmp_path, root, monkeypatch):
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
    assert app.generated == ["A - One"] and "REPLACED" in asked[0][1]
    assert inv.gen_btn.instate(["disabled"])              # busy while the batch runs
    inv.generation_finished("done")
    root.after(600, root.quit)
    root.mainloop()
    assert app.generated == ["A - One", "B - Two"]
    inv.generation_finished("done")
    assert not inv.gen_btn.instate(["disabled"])
    assert (tmp_path / "A - One" / "A - One.txt.bak").exists()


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
