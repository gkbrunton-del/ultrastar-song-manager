"""The Music Search tab (search_tab.py): a list comes in, songs in the
library are greyed out, videos are found (clicked songs first, the rest in
the background) and picked songs go to the Downloads queue.  No network:
the chart lists and the YouTube search are stood in for.  Skipped without
Tk or a display."""
import time
import types

import pytest

from ultrastar import search_tab, settings
from ultrastar.sources import charts, ytmatch

tk = pytest.importorskip("tkinter")
pytestmark = pytest.mark.gui

ROWS = [charts.row(1, "Oasis", "Wonderwall", 1995, 258, "test"),
        charts.row(2, "Blur", "Song 2", 1997, 0, "test"),
        charts.row(3, "Pulp", "Common People", 1995, 0, "test")]


def pump(root, until, timeout=5.0):
    end = time.time() + timeout
    while time.time() < end:
        root.update()
        if until():
            return True
        time.sleep(0.02)
    return False


@pytest.fixture
def ms(tmp_path, monkeypatch):
    try:
        root = tk.Tk()
    except tk.TclError as e:
        pytest.skip(f"no display: {e}")
    root.withdraw()
    lib = tmp_path / "lib"
    (lib / "Oasis - Wonderwall").mkdir(parents=True)
    queued, looked, extras = [], [], []

    def run_bg(fn, done, failed=None, progress=None):
        try:
            done(fn(progress or (lambda t: None)))
        except Exception as e:
            (failed or (lambda err: None))(e)

    def find(artist, title, length=0):
        looked.append(title)
        c = {"url": f"https://www.youtube.com/watch?v={title[:4]}", "title":
             f"{artist} - {title} (Official Video)", "channel": artist, "duration": 200,
             "score": 80, "confidence": "High", "why": ""}
        return {"best": c, "candidates": [c, dict(c, url=c["url"] + "2", title="Other")],
                "chosen": False}
    monkeypatch.setattr(ytmatch, "find", find)
    monkeypatch.setattr(search_tab, "fetch_rows",
                        lambda source, value, limit, key="", progress=None: list(ROWS))
    app = types.SimpleNamespace(
        root=root, library=lambda: str(lib), run_bg=run_bg,
        queue_download=lambda url, a, t, y="", g="", **k: (queued.append((url, a, t)),
                                                      extras.append((y, g)))[0] or True,
        queued_songs=lambda: [(a, t) for _u, a, t in queued])
    frame = tk.Frame(root)
    tab = search_tab.SearchTab(frame, app)
    yield types.SimpleNamespace(tab=tab, root=root, lib=lib, queued=queued, looked=looked,
                                extras=extras)
    root.destroy()


def shown(tab):
    return {tab.tree.set(i, "title"): (tab.tree.set(i, "library"), tab.tree.item(i, "tags"))
            for i in tab.tree.get_children()}


def test_list_greys_owned_songs_and_finds_videos_in_the_background(ms):
    t = ms.tab
    t.search()
    assert len(t.rows) == 3
    got = shown(t)
    assert got["Wonderwall"][0].startswith("✓ In library")
    assert tuple(got["Wonderwall"][1]) == ("have",)
    assert got["Song 2"][0] == ""
    assert pump(ms.root, lambda: all(r["match"] for r in t.rows if r["own"] != "have"))
    assert "Wonderwall" not in ms.looked            # songs you have aren't looked up
    assert t.tree.set(str(t.rows[1]["key"]), "match") == "High"
    assert "1 in your library" in t.status.cget("text")
    t.hide_owned.set(True)
    t.refill()
    assert "Wonderwall" not in shown(t)


def test_selected_songs_go_to_downloads_named_from_the_list(ms):
    t = ms.tab
    t.background.set(False)
    t.search()
    assert ms.looked == []                          # nothing looked up yet
    ids = [str(r["key"]) for r in t.rows]
    t.tree.selection_set(ids)                        # owned + two new songs
    ms.root.update()
    assert pump(ms.root, lambda: all(r["match"] for r in t.rows[1:]))
    t.add_to_downloads()
    assert ms.queued == [("https://www.youtube.com/watch?v=Song", "Blur", "Song 2"),
                         ("https://www.youtube.com/watch?v=Comm", "Pulp", "Common People")]
    assert "already in the library" in t.status.cget("text")
    assert shown(t)["Song 2"][0] == "In Downloads queue"
    t.add_to_downloads()                             # queued songs aren't added twice
    assert len(ms.queued) == 2


def test_a_song_without_a_video_yet_is_added_once_found(ms, monkeypatch):
    t = ms.tab
    t.background.set(False)
    t.search()
    r = t.rows[2]
    monkeypatch.setattr(t, "selection_changed", lambda: t.update_buttons())
    t.tree.selection_set(str(r["key"]))
    ms.root.update()
    assert r["match"] is None
    t.add_to_downloads()
    assert pump(ms.root, lambda: ms.queued)
    assert ms.queued[0][1:] == ("Pulp", "Common People")


def test_lastfm_lists_ask_for_the_key_first(ms, monkeypatch):
    t = ms.tab
    t.source.set(next(s[0] for s in search_tab.SOURCES if s[1] == "lf_tag"))
    t.source_changed()
    monkeypatch.setattr(t, "ask_key", lambda: False)
    t.search()
    assert t.rows == [] and "Last.fm key" in t.status.cget("text")
    settings.put("lastfm_key", "KEY")
    seen = []
    monkeypatch.setattr(search_tab, "fetch_rows",
                        lambda source, value, limit, key="", progress=None:
                        seen.append((source, value, key)) or list(ROWS))
    monkeypatch.setattr(charts, "lastfm_top_tags", lambda key: ["shoegaze"])
    t.search()
    assert seen == [("lf_tag", "britpop", "KEY")] and len(t.rows) == 3


def test_choosing_another_video_is_remembered(ms, monkeypatch):
    t = ms.tab
    t.search()
    assert pump(ms.root, lambda: t.rows[1]["match"])
    picked = []
    monkeypatch.setattr(ytmatch, "choose", lambda a, ti, c: picked.append((a, ti, c["title"])))
    r = t.rows[1]
    t.tree.selection_set(str(r["key"]))
    ms.root.update()
    dlg = search_tab.VideoChooser(t, r)
    dlg.tree.selection_set("1")
    dlg.use()
    assert picked == [("Blur", "Song 2", "Other")]
    assert r["match"]["title"] == "Other" and t.tree.set(str(r["key"]), "match") == "Picked"


def test_a_song_with_no_video_is_reported_and_lookups_carry_on(ms, monkeypatch):
    t = ms.tab
    t.background.set(False)
    t.search()
    found = []

    def find(artist, title, length=0):
        found.append(title)
        if title == "Song 2":
            return {"best": None, "candidates": [], "chosen": False}
        c = {"url": "https://www.youtube.com/watch?v=p", "title": "Pulp - Common People",
             "channel": "Pulp", "duration": 245, "score": 70, "confidence": "High",
             "why": ""}
        return {"best": c, "candidates": [c], "chosen": False}
    monkeypatch.setattr(ytmatch, "find", find)
    monkeypatch.setattr(t, "selection_changed", lambda: t.update_buttons())
    t.tree.selection_set([str(t.rows[1]["key"]), str(t.rows[2]["key"])])
    ms.root.update()
    t.add_to_downloads()
    assert pump(ms.root, lambda: len(found) == 2)
    assert ms.queued == [("https://www.youtube.com/watch?v=p", "Pulp", "Common People")]
    assert t.rows[1]["vstate"] == "none" and not t.rows[1]["add"]
    assert shown(t)["Common People"][0] == "In Downloads queue"


def test_year_and_a_genre_tag_go_with_the_song(ms, monkeypatch):
    t = ms.tab
    settings.put("lastfm_key", "KEY")
    monkeypatch.setattr(charts, "lastfm_top_tags", lambda key: [])
    t.source.set(next(s[0] for s in search_tab.SOURCES if s[1] == "lf_tag"))
    t.source_changed()
    t.tag.set("britpop")
    t.search()
    assert pump(ms.root, lambda: t.rows[1]["match"])
    t.tree.selection_set(str(t.rows[1]["key"]))
    ms.root.update()
    t.add_to_downloads()
    assert ms.queued[-1][1:] == ("Blur", "Song 2") and ms.extras[-1] == ("1997", "Britpop")
    t.tag.set("80s")                                 # a decade isn't a genre
    t.search()
    assert t.rows[0]["genre"] == ""



def test_a_new_list_shows_its_first_song_and_hover_names_the_library_song(ms):
    t = ms.tab
    t.background.set(False)
    t.search()
    t.tree.yview_moveto(1.0)
    t.search()                                         # another list
    assert t.tree.yview()[0] == 0.0
    owned = t.rows[0]
    assert t.tooltip(str(owned["key"]), "library") == "In your library as:\nOasis - Wonderwall"
    assert t.tooltip(str(t.rows[1]["key"]), "library") == ""


def test_filter_syntax_in_music_search(ms):
    t = ms.tab
    t.background.set(False)
    t.search()
    t.filter.set("library=no year=1995")
    assert list(shown(t)) == ["Common People"]
    t.filter.set("year>=1997")
    assert list(shown(t)) == ["Song 2"]


def test_watch_plays_in_the_app_and_library_songs_go_to_the_generator(ms, monkeypatch):
    from ultrastar import videoplayer
    t = ms.tab
    t.background.set(False)
    t.search()
    played = []
    monkeypatch.setattr(videoplayer, "show_video", lambda app, url, title="":
                        played.append((url, title)))
    r = t.rows[1]
    t.tree.selection_set(str(r["key"]))
    ms.root.update()
    assert pump(ms.root, lambda: r["match"] is not None)
    t.update_buttons()
    assert t.watch_btn.cget("text") == "Watch" and not hasattr(t, "yts_btn")
    t.watch()
    assert played == [("https://www.youtube.com/watch?v=Song", "Blur - Song 2")]
    # Oasis - Wonderwall is in the library: Add to Generator Queue sends it
    (ms.lib / "Oasis - Wonderwall" / "Oasis - Wonderwall.mp3").write_bytes(b"m")
    gen = []
    t.app.generate = lambda e, show=True: gen.append(e.name) or True
    t.tree.selection_set(str(t.rows[0]["key"]))
    ms.root.update()
    t.update_buttons()
    assert str(t.genq_btn.cget("state")) == "normal"
    t.add_to_generator()
    assert gen == ["Oasis - Wonderwall"]


def test_add_to_downloads_offers_a_new_video_for_a_song_you_have(ms, monkeypatch):
    from tkinter import messagebox
    t = ms.tab
    repairs = []
    t.app.queue_repair = lambda e, need, url="": repairs.append((e.name, need, url)) or 1
    t.search()
    have = next(r for r in t.rows if r["own"] == "have")
    t.tree.selection_set(str(have["key"]))
    t.selection_changed()
    assert pump(ms.root, lambda: have["match"])
    asked = []
    monkeypatch.setattr(messagebox, "askyesno", lambda *a, **k: asked.append(a) or True)
    t.add_to_downloads()
    assert asked and "Replace their video" in asked[0][1]
    assert repairs == [("Oasis - Wonderwall", ["video"], have["match"]["url"])]
    assert ms.queued == []                              # not downloaded as a new song
    assert "get the video chosen here" in t.status.cget("text")


def test_listenbrainz_asks_for_a_token_checks_it_and_then_searches(ms, monkeypatch):
    from tkinter import simpledialog

    from ultrastar import credentials
    t = ms.tab
    t.source.set(next(s[0] for s in search_tab.SOURCES if s[1] == "lb_artist"))
    t.source_changed()
    assert t.key_btn.cget("text") == "ListenBrainz token..."
    t.artist.set("Oasis")
    fetched, checked = [], []
    monkeypatch.setattr(search_tab, "fetch_rows",
                        lambda source, value, limit, key="", progress=None:
                        fetched.append((source, key)) or list(ROWS))
    monkeypatch.setattr(search_tab.charts, "lb_check_token",
                        lambda tok: checked.append(tok) or "gordon")
    monkeypatch.setattr(simpledialog, "askstring", lambda *a, **k: None)
    t.search()                                          # no token, dialog cancelled
    assert fetched == [] and "ListenBrainz user token" in t.status.cget("text")
    monkeypatch.setattr(simpledialog, "askstring", lambda *a, **k: " TOK ")
    t.search()                                          # token given: checked, kept, used
    assert checked == ["TOK"] and fetched == [("lb_artist", "TOK")]
    assert credentials.load_login("listenbrainz") == ("gordon", "TOK")
    t.search()                                          # next time: no question
    assert fetched[-1] == ("lb_artist", "TOK") and len(checked) == 1
    t.source.set(next(s[0] for s in search_tab.SOURCES if s[1] == "lf_tag"))
    t.source_changed()
    assert t.key_btn.cget("text") == "Last.fm key..."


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


def test_ctrl_a_selects_the_whole_list_and_enter_watches(ms, monkeypatch):
    t = ms.tab
    t.background.set(False)
    t.search()
    press(ms.root, t.tree, "<Control-a>")
    assert len(t.tree.selection()) == len(t.rows) == 3
    assert str(t.add_btn.cget("state")) == "normal"
    played = []
    monkeypatch.setattr(t, "play", lambda cand, name: played.append(name))
    r = t.rows[1]
    t.tree.selection_set(str(r["key"]))
    assert pump(ms.root, lambda: r["match"])
    press(ms.root, t.tree, "<Return>")
    assert played == ["Blur - Song 2"]


def test_switching_to_music_search_lists_the_library_in_the_background(ms):
    """Every switch to the tab re-reads the library folder: off the Tk thread (F6)."""
    ms.tab.set_rows(list(ROWS))
    assert ms.tab.rows[0]["own"] == "have"
    for r in ms.tab.rows:
        r["own"] = ""
    jobs = []
    ms.tab.app.run_bg = lambda fn, done, failed=None, progress=None: jobs.append((fn, done))
    ms.tab.refresh_library()
    assert len(jobs) == 1 and ms.tab.rows[0]["own"] == ""
    fn, done = jobs[0]
    done(fn(lambda m: None))
    assert [r["own"] for r in ms.tab.rows] == ["have", "", ""]


def test_a_youtube_bot_check_stops_the_video_lookups(ms, monkeypatch):
    from ultrastar.sources import video
    t = ms.tab
    t.search()
    asked = []

    def find(artist, title, length=0):
        asked.append(title)
        raise video.BotCheck()
    monkeypatch.setattr(ytmatch, "find", find)
    t.background.set(True)
    t.pump_matcher()
    ms.root.update()
    assert asked and len(asked) == 1 and not t.background.get()
    assert "isn't a bot" in t.status.cget("text")
