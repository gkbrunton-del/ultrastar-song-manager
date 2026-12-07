"""Chart Editor window: mouse and keyboard editing on the piano roll.
Skipped without Tk or a display."""
import os

import pytest

from ultrastar import preview
from ultrastar.chartdoc import ChartDoc

tk = pytest.importorskip("tkinter")

CHART = ["#TITLE:T", "#ARTIST:A", "#BPM:300", "#GAP:1000",
         ": 0 8 10 Hel", ": 8 8 12 lo", "- 20", "* 24 16 14  world", ": 40 8 14 ~", "E"]


@pytest.fixture
def root():
    try:
        r = tk.Tk()
    except tk.TclError as e:
        pytest.skip(f"no display: {e}")
    r.withdraw()
    yield r
    try:
        r.destroy()
    except tk.TclError:
        pass


@pytest.fixture
def ed(tmp_path, root):
    p = tmp_path / "c.txt"
    p.write_text("\n".join(CHART) + "\n", encoding="utf-8")
    e = preview.ChartEditor(root, str(p))
    root.update()
    yield e
    if e.alive:
        e.win.destroy()
        root.update()


def rect(ed, i):
    """Canvas rectangle of the i-th note (in beat order)."""
    nid = ed.doc.notes[i]["id"]
    return next(r for r in ed._rects if r[4] == nid)


def mid(r):
    return (r[0] + r[2]) / 2, (r[1] + r[3]) / 2


def drag(ed, start, end, **kw):
    ed.press(*start, **kw)
    steps = 4
    for k in range(1, steps + 1):
        ed.drag(start[0] + (end[0] - start[0]) * k / steps,
                start[1] + (end[1] - start[1]) * k / steps)
    ed.release(*end)


def ppb(ed):
    return ed.pps * ed.doc.beat_len()


def test_title_and_click_selects(ed):
    assert ed.win.title().startswith("UltraStar File Editor - c.txt")
    ed.press(*mid(rect(ed, 1)))
    ed.release(*mid(rect(ed, 1)))
    assert ed.sel == {ed.doc.notes[1]["id"]}
    assert ed.v["text"].get() == "lo" and ed.v["beat"].get() == "8"
    assert ed.cv.itemcget(f"n{ed.doc.notes[1]['id']}", "outline") != ""
    x, y = mid(rect(ed, 1))
    ed.press(x, ed.roll_bottom() - 1)              # empty roll: deselect + seek
    ed.release(x, ed.roll_bottom() - 1)
    assert ed.sel == set() and ed.position() == pytest.approx(x / ed.pps)


def test_drag_body_moves_in_time_and_pitch(ed):
    nid = ed.doc.notes[0]["id"]
    x, y = mid(rect(ed, 0))
    drag(ed, (x, y), (x + 2 * ppb(ed), y - 2 * ed.row_h))
    n = ed.doc.by_id(nid)
    assert (n["beat"], n["pitch"]) == (2, 12)
    assert ed.doc.dirty and ed.win.title().endswith("*")
    ed.undo()
    n = ed.doc.by_id(nid)
    assert (n["beat"], n["pitch"]) == (0, 10) and not ed.doc.dirty


def test_drag_edges_resize(ed):
    r = rect(ed, 2)
    nid = r[4]
    drag(ed, (r[2] - 1, mid(r)[1]), (r[2] - 1 - 4 * ppb(ed), mid(r)[1]))   # right edge
    assert ed.doc.by_id(nid)["length"] == 12 and ed.doc.by_id(nid)["beat"] == 24
    r = rect(ed, 2)
    drag(ed, (r[0] + 1, mid(r)[1]), (r[0] + 1 + 2 * ppb(ed), mid(r)[1]))   # left edge
    n = ed.doc.by_id(nid)
    assert (n["beat"], n["length"]) == (26, 10)


def test_snap_to_4_beats(ed):
    ed.snap.set("4 beats")
    nid = ed.doc.notes[0]["id"]
    x, y = mid(rect(ed, 0))
    drag(ed, (x, y), (x + 3 * ppb(ed), y))         # 3 beats rounds to one 4-beat step
    assert ed.doc.by_id(nid)["beat"] == 4


def test_box_select_and_group_move(ed):
    a, b = rect(ed, 0), rect(ed, 1)
    drag(ed, (a[0] - 3, ed.TOP + 1), (b[2] + 1, ed.roll_bottom() - 1))
    assert ed.sel == {a[4], b[4]}
    assert "2 notes" in ed.sel_lbl.cget("text")
    x, y = mid(rect(ed, 1))
    drag(ed, (x, y), (x + 4 * ppb(ed), y))
    assert [ed.doc.by_id(i)["beat"] for i in (a[4], b[4])] == [4, 12]


def test_double_click_adds_and_delete_removes(ed):
    n0 = len(ed.doc.notes)
    x = ed.doc.to_sec(60) * ed.pps + 1
    y = ed.TOP + (ed.pmax - 11) * ed.row_h + 2
    ed.double(x, y)
    assert len(ed.doc.notes) == n0 + 1
    new = ed.doc.notes[-1]
    assert (new["beat"], new["pitch"]) == (60, 11) and ed.sel == {new["id"]}
    ed.delete_selected()
    assert len(ed.doc.notes) == n0 and ed.sel == set()
    ed.undo()
    assert len(ed.doc.notes) == n0 + 1


def test_panel_edits_attributes(ed):
    ed.select([ed.doc.notes[3]["id"]])
    ed.v["text"].set("yeah")
    ed.v_word.set(True)
    ed.v["kind"].set("Rap (R)")
    ed.v["pitch"].set("7")
    ed.v["length"].set("3")
    ed.v_line.set(True)
    ed.commit_panel()
    n = ed.doc.notes[3]
    assert (n["text"], n["kind"], n["pitch"], n["length"]) == (" yeah", "R", 7, 3)
    assert n["br"] is not None and len(ed.song["lines"]) == 3
    assert ed.pitch_lbl.cget("text") == "G3"       # 7 + 48 = MIDI 55
    ed.undo()                                      # one panel apply = one undo step
    assert ed.doc.notes[3]["text"] == "~"


def test_keyboard_nudges_types_and_tab(ed):
    ed.select([ed.doc.notes[0]["id"]])
    nid = ed.doc.notes[0]["id"]
    ed.nudge(dpitch=1)
    ed.nudge(dbeat=1)
    ed.stretch(-2)
    ed.set_kind("*")
    n = ed.doc.by_id(nid)
    assert (n["pitch"], n["beat"], n["length"], n["kind"]) == (11, 1, 6, "*")
    ed.step_selection(1)
    assert ed.sel == {ed.doc.notes[1]["id"]}
    ed.split_selected()
    assert len(ed.doc.notes) == 5
    ed.select([ed.doc.notes[1]["id"], ed.doc.notes[2]["id"]])
    ed.merge_selected()
    assert len(ed.doc.notes) == 4 and ed.doc.notes[1]["length"] == 8


def test_space_in_text_field_does_not_toggle_playback(ed):
    called = []
    ed.toggle = lambda: called.append(1)
    ev = type("E", (), {"widget": ed.fields["text"]})()
    assert ed._space(ev) is None and not called
    ev.widget = ed.cv
    assert ed._space(ev) == "break" and called


def test_save_writes_chart_and_backup(ed):
    ed.select([ed.doc.notes[0]["id"]])
    ed.nudge(dpitch=2)
    assert ed.save()
    assert "original kept as c.txt.bak" in ed.info_lbl.cget("text")
    assert not ed.win.title().endswith("*")
    assert ChartDoc(ed.doc.path).notes[0]["pitch"] == 12
    assert ": 0 8 10 Hel" in open(ed.doc.path + ".bak", encoding="utf-8").read()


# ------------------------------------------- main-window editor button (no Tk) ---
def test_find_reference_orig_variants(tmp_path):
    chart = tmp_path / "A - T.txt"
    chart.write_text("x")
    assert preview.find_reference(str(chart)) is None
    (tmp_path / "A - T.txt.orig").write_text("x")
    assert preview.find_reference(str(chart)).endswith("A - T.txt.orig")
    (tmp_path / "a - t.ORIG.txt").write_text("x")          # preferred, any case
    assert preview.find_reference(str(chart)).endswith("a - t.ORIG.txt")


def test_expected_chart_matches_pipeline_naming(tmp_path):
    from ultrastar.gui import expected_chart
    p = expected_chart(str(tmp_path), "", "AC/DC", "AC/DC - Back: In Black")
    assert p == str(tmp_path / "AC_DC - Back_ In Black" / "AC_DC - Back_ In Black.txt")
    assert expected_chart(str(tmp_path), "", "", "") is None
    mp3 = tmp_path / "Oasis - Wonderwall.mp3"
    mp3.write_bytes(b"")
    assert expected_chart(str(tmp_path), str(mp3), "", "").endswith(
        os.path.join("Oasis - Wonderwall", "Oasis - Wonderwall.txt"))


def test_ctrl_drag_drags_out_a_copy(ed):
    n0 = len(ed.doc.notes)
    src = ed.doc.notes[0]["id"]
    x, y = mid(rect(ed, 0))
    drag(ed, (x, y), (x + 60 * ppb(ed), y - ed.row_h), ctrl=True)
    assert len(ed.doc.notes) == n0 + 1
    assert ed.doc.by_id(src)["beat"] == 0                  # original stays
    copy = ed.doc.by_id(next(iter(ed.sel)))
    assert (copy["beat"], copy["pitch"], copy["text"]) == (60, 11, "Hel")
    ed.undo()
    assert len(ed.doc.notes) == n0
    x, y = mid(rect(ed, 0))                                # the roll may have grown
    ed.press(x, y, ctrl=True)                              # Ctrl-click still toggles
    ed.release(x, y)
    assert ed.sel == {src}
    drag(ed, (x, y), (x + 1, y), ctrl=True)                # copy dropped on itself
    assert len(ed.doc.notes) == n0


def test_copy_paste_at_cursor_and_duplicate(ed):
    ed.select([ed.doc.notes[0]["id"], ed.doc.notes[1]["id"]])
    ed.copy_selected()
    ed.seek(ed.doc.to_sec(80))
    ed.paste_at_cursor()
    beats = sorted(ed.doc.by_id(i)["beat"] for i in ed.sel)
    assert beats == [80, 88] and len(ed.doc.notes) == 6
    ed.duplicate_selected()
    assert sorted(ed.doc.by_id(i)["beat"] for i in ed.sel) == [96, 104]
    ed.cut_selected()
    assert len(ed.doc.notes) == 6 and len(preview.ChartEditor.clipboard) == 2


def test_drag_left_edge_before_song_start_moves_gap(ed):
    r = rect(ed, 0)
    others = [ed.doc.to_sec(n["beat"]) for n in ed.doc.notes[1:]]
    drag(ed, (r[0] + 1, mid(r)[1]), (r[0] + 1 - 4 * ppb(ed), mid(r)[1]))
    assert ed.doc.gap_ms == pytest.approx(800)
    assert ed.doc.notes[0]["beat"] == 0 and ed.doc.notes[0]["length"] == 12
    assert [ed.doc.to_sec(n["beat"]) for n in ed.doc.notes[1:]] == pytest.approx(others)
    assert ed.v_gap.get() == "800"


def test_replace_filler_dialog(ed):
    ed.doc.replace_text("lo", "nah")
    ed.after_edit()
    d = ed.replace_dialog()
    assert "nah" in ed.common_fillers()
    assert ed.replace_filler("nah", "ooh") == 1
    assert [n["text"] for n in ed.doc.notes][1] == "ooh" and ed.doc.dirty
    d.destroy()


def test_lyrics_panel_lays_lines_out_like_the_preview_and_follows_edits(ed):
    # "Hel" "lo" | " world" "~": two lines, the held note adds no text
    assert ed.lyric_lines() == [[(ed.doc.notes[0]["id"], "Hel"), (ed.doc.notes[1]["id"], "lo")],
                                [(ed.doc.notes[2]["id"], "world"), (ed.doc.notes[3]["id"], "")]]
    assert ed.lyr.get("1.0", "end").strip() == "Hello\nworld"
    ed.select([ed.doc.notes[1]["id"]])
    ed.v_word.set(True)                                # "lo" starts a new word
    ed.commit_panel()
    assert ed.lyr.get("1.0", "end").strip() == "Hel lo\nworld"
    ed.select([ed.doc.notes[2]["id"]])
    ed.v_line.set(False)                               # join the two lines
    ed.commit_panel()
    assert ed.lyr.get("1.0", "end").strip() == "Hel lo world"
    ed.paint_lyrics(ed.doc.to_sec(8) + 0.01, force=True)   # singing "lo"
    rng = ed.lyr.tag_ranges("now")
    assert ed.lyr.get(rng[0], rng[1]) == " lo"


def test_lyrics_panel_shows_freestyle_notes_in_italics(ed):
    nid = ed.doc.notes[1]["id"]
    assert not ed.lyr.tag_ranges("free")
    ed.doc.set_kind([nid], "F")
    ed.fill_lyrics()
    rng = ed.lyr.tag_ranges("free")
    assert rng and ed.lyr.get(rng[0], rng[1]) == "lo"
    assert "italic" in str(ed.lyr.tag_cget("free", "font"))


def test_follow_selects_the_note_being_sung(ed):
    ed.playing = True
    ed.follow_playback(ed.doc.to_sec(24) + 0.05)
    assert ed.sel == {ed.doc.notes[2]["id"]} and ed.v["text"].get() == "world"
    ed.follow.set(False)
    ed.follow_playback(ed.doc.to_sec(0) + 0.05)
    assert ed.sel == {ed.doc.notes[2]["id"]}
    ed.playing = False


def test_ctrl_pressed_during_a_move_makes_it_a_copy(ed):
    n0 = dict(ed.doc.notes[0])
    start = mid(rect(ed, 0))
    ed.press(*start)
    ed.drag(start[0] + ppb(ed) * 2, start[1])          # moving...
    ed.drag(start[0] + ppb(ed) * 4, start[1], ctrl=True)   # ...Ctrl: now a copy
    ed.drag(start[0] + ppb(ed) * 4, start[1], ctrl=True)
    ed.release(start[0] + ppb(ed) * 4, start[1])
    beats = sorted(n["beat"] for n in ed.doc.notes if n["text"] == "Hel")
    assert len(ed.doc.notes) == 5 and beats == [n0["beat"], n0["beat"] + 4]
    ed.undo()
    assert len(ed.doc.notes) == 4 and ed.doc.notes[0]["beat"] == n0["beat"]


def test_gap_to_first_note_says_what_it_did(ed):
    ed.gap_to_first_note()
    assert "already" in ed.info_lbl.cget("text")
    ed.doc.move({ed.doc.notes[0]["id"], ed.doc.notes[1]["id"]}, 4)
    ed.doc.move({n["id"] for n in ed.doc.notes}, 4)
    ed.after_edit()
    ed.gap_to_first_note()
    assert "No note moved" in ed.info_lbl.cget("text") and ed.doc.notes[0]["beat"] == 0


def test_matching_edges_and_magnet():
    mine, others = [(10, 1), (18, 1)], [(18, 7), (30, 8)]
    assert preview.matching_edges(mine, others) == [(18, 1, 7)]
    assert preview.magnet([(9, 1)], [(10, 7), (30, 8)], reach=2) == 1
    assert preview.magnet([(9, 1)], [(30, 8)], reach=2) == 0


def test_notes_have_a_faint_border(ed):
    nid = ed.doc.notes[0]["id"]
    out = ed.cv.itemcget(f"n{nid}", "outline")
    assert out and out == ed.border(ed.doc.notes[0]["kind"]) != ed.fill(ed.doc.notes[0]["kind"])


def test_dragging_shows_a_guide_where_edges_line_up_across_pitches(ed):
    # move note 0 ("Hel", beats 0-8) 16 beats on: its start meets the end of
    # "lo" (16) and its end the start of "world" (24), both on other pitches
    ids = [n["id"] for n in ed.doc.notes]
    start = mid(rect(ed, 0))
    ed.press(*start)
    ed.drag(start[0] + ppb(ed) * 8, start[1])
    ed.drag(start[0] + ppb(ed) * 16, start[1])
    assert {(b, o) for b, m, o in ed._drag["guides"]} == {(16, ids[1]), (24, ids[2])}
    assert ed.cv.find_withtag("guide")
    ed.release(start[0] + ppb(ed) * 16, start[1])
    assert not ed.cv.find_withtag("guide")


def test_an_edge_close_to_another_note_snaps_to_it(ed):
    # move "world" (beat 24) to start one beat after "lo" ends (16): it snaps
    # onto 16, like PowerPoint pulls a shape onto a guide
    assert ppb(ed) * 1 <= ed.MAGNET_PX
    nid = ed.doc.notes[2]["id"]
    start = mid(rect(ed, 2))
    ed.press(*start)
    ed.drag(start[0] - ppb(ed) * 4, start[1])
    ed.drag(start[0] - ppb(ed) * 7, start[1])          # would start at 17
    assert ed.doc.by_id(nid)["beat"] == 16
    ed.release(start[0] - ppb(ed) * 7, start[1])
    assert ed.doc.by_id(nid)["beat"] == 16


def test_arrows_move_through_lines_not_a_forgotten_selection(ed):
    # a note left selected must not move when Right is pressed to go on
    n = ed.doc.notes[0]
    ed.select([n["id"]])
    ed.seek(0.0)
    starts = sorted(s for s, _e, _t in ed.song["lines"])
    ed.cv.event_generate("<Right>")                   # to the first line (GAP 1 s)
    assert ed.doc.notes[0]["beat"] == 0
    assert ed.position() == pytest.approx(starts[0] - 0.5, abs=0.05)
    ed.cv.event_generate("<Right>")                   # to the second line
    assert ed.position() == pytest.approx(starts[1] - 0.5, abs=0.05)
    assert ed.doc.notes[0]["beat"] == 0
    ed.cv.event_generate("<Left>")
    assert ed.position() == pytest.approx(0.0, abs=0.6)
    ed.cv.event_generate("<Control-Right>")           # Ctrl+arrow moves the note
    assert ed.doc.by_id(n["id"])["beat"] == 1
    ed.win.event_generate("<Escape>")
    assert ed.sel == set()


def test_lyrics_panel_keeps_its_scroll_position_after_an_edit(tmp_path, root):
    # Many lines, so the panel scrolls; click a lyric far down, edit it, and the
    # panel must stay where it was instead of jumping back to the top.
    lines = ["#TITLE:T", "#ARTIST:A", "#BPM:300", "#GAP:1000"]
    for k in range(60):
        b = k * 20
        if k:
            lines.append(f"- {b - 2}")
        lines += [f": {b} 6 10 Li", f": {b + 8} 6 12 ne{k}"]
    lines.append("E")
    p = tmp_path / "long.txt"
    p.write_text("\n".join(lines) + "\n", encoding="utf-8")
    e = preview.ChartEditor(root, str(p))
    try:
        e.win.deiconify()
        root.update()
        target = e.doc.notes[81]                       # "ne40", line 41
        e.lyr.see(e.lyr.tag_ranges(f"n{target['id']}")[0])
        root.update()
        before = e.lyr.yview()[0]
        top_before = e.lyr.index("@0,0")
        assert before > 0.3                            # really scrolled down
        x, y, _w, h = e.lyr.bbox(e.lyr.tag_ranges(f"n{target['id']}")[0])
        e._lyric_click(type("Ev", (), {"x": x + 1, "y": y + h // 2})())
        assert e.sel == {target["id"]}
        e.v_word.set(True)                             # "ne40" starts a new word
        e.commit_panel()
        root.update()
        assert e.lyr.get("41.0", "41.end") == "Li ne40"
        assert e.lyr.yview()[0] == pytest.approx(before, abs=0.02)
        assert e.lyr.index("@0,0").split(".")[0] == top_before.split(".")[0]
        rng = e.lyr.tag_ranges("sel")                  # still underlined
        assert rng and e.lyr.get(rng[0], rng[1]) == " ne40"
    finally:
        if e.alive:
            e.win.destroy()
            root.update()


def test_overlapping_notes_get_a_warning_border(tmp_path, root):
    """The Health Check's overlap rule (health.note_flags): both notes of an
    overlapping pair are outlined until fixed."""
    p = tmp_path / "o.txt"
    p.write_text("\n".join(["#TITLE:T", "#ARTIST:A", "#BPM:300", "#GAP:0",
                            ": 0 12 10 a", ": 8 4 12 b", ": 20 0 12 c", ": 30 4 12 d",
                            "E"]) + "\n", encoding="utf-8")
    ed = preview.ChartEditor(root, str(p))
    root.update()
    ids = [n["id"] for n in ed.doc.notes]

    def outline(i):
        return ed.cv.itemcget(f"n{ids[i]}", "outline"), float(ed.cv.itemcget(f"n{ids[i]}",
                                                                              "width"))
    # ChartDoc reads a note with no length as 1 beat (and saves it so): not flagged here
    assert ed.doc.notes[2]["length"] == 1
    assert ed.flagged == {ids[0]: "overlap", ids[1]: "overlap"}
    assert outline(0) == (ed.WARN, 2.0) == outline(1)
    assert outline(3) == (ed.border(":"), 1.0)
    ed.select([ids[0]])                                   # the selection border wins
    assert outline(0)[0] == ed.SEL
    ed.select([])
    ed.doc.update(ids[0], length=8)                       # fixed: the border goes
    ed.after_edit()
    assert ids[0] not in ed.flagged and outline(0) == (ed.border(":"), 1.0)
    ed.win.destroy()
    root.update()


def test_note_flags_follow_each_duet_part():
    from ultrastar.health import note_flags
    notes = [dict(id=1, beat=0, length=10, singer=1), dict(id=2, beat=4, length=4, singer=2),
             dict(id=3, beat=12, length=4, singer=1), dict(id=4, beat=6, length=4, singer=2),
             dict(id=5, beat=20, length=0, singer=1)]
    assert note_flags(notes) == {2: "overlap", 4: "overlap", 5: "zerolen"}
