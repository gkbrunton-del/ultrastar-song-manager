"""The User Guide window (ultrastar.guide): the shipped USER_GUIDE.html is
shown in a window of the app's own, not the web browser."""
import re

import pytest

from ultrastar import gui, guide, theme

GUIDE = gui.user_guide()


def html():
    with open(GUIDE, encoding="utf-8") as f:
        return f.read()


def test_parse_keeps_the_words_and_drops_the_page_setup():
    title, runs, anchors = guide.parse(html())
    text = "".join(t for t, _ in runs)
    assert title == "UltraStar Song Manager - User Guide"
    assert text.startswith("UltraStar Song Manager\n")
    assert "1. Installing" in text and "Uninstalling" in text
    for leak in ("box-sizing", "<b", "&nbsp;", "&lt;", "font:"):
        assert leak not in text, leak
    assert "Setup-<version>.exe" in text                 # entities decoded
    assert "\n\n\n" not in text and not text.endswith("\n")
    assert "  " not in text.replace(".  ", "").replace("\u2022  ", "")


def test_every_contents_link_has_its_section():
    _title, runs, anchors = guide.parse(html())
    text = "".join(t for t, _ in runs)
    hrefs = re.findall(r'href="#([\w-]+)"', html())
    assert hrefs
    for h in hrefs:
        assert h in anchors, h
        heading = text[anchors[h]:].split("\n", 1)[0]
        assert re.match(r"\d+\. \w", heading), heading


def test_styles_follow_the_html():
    _title, runs, _a = guide.parse(
        '<h2 id="x">Head</h2><p>Plain <b class="ui">Bold</b> <code>c:\\x</code> '
        '<a href="#x">jump</a></p><ol><li>one</li><li>two</li></ol>'
        '<ul><li>dot</li></ul><table><tr><th>Key</th><td>Value</td></tr></table>'
        '<div class="note">Mind</div>')
    styled = {t: tags for t, tags in runs}
    assert "h2" in styled["Head"]
    assert "b" in styled["Bold"] and "code" in styled["c:\\x"]
    assert "a" in styled["jump"] and "link:#x" in styled["jump"]
    assert "1.  " in styled and "2.  " in styled and "\u2022  " in styled
    assert "th" in styled["Key"] and "td" in styled["Value"] and "note" in styled["Mind"]


tk = pytest.importorskip("tkinter")


@pytest.fixture
def root():
    try:
        r = tk.Tk()
    except tk.TclError as e:
        pytest.skip(f"no display: {e}")
    r.withdraw()
    theme.apply(r, "dark")
    yield r
    guide._open.clear()
    r.destroy()


@pytest.mark.gui
def test_window_shows_the_guide_and_opens_once(root, monkeypatch):
    import webbrowser
    opened = []
    monkeypatch.setattr(webbrowser, "open", lambda *a, **k: opened.append(a))
    win = gui.open_user_guide(root)
    root.update()
    assert isinstance(win, tk.Toplevel) and win.title().startswith("UltraStar Song Manager")
    text = guide._open["text"]
    body = text.get("1.0", "end")
    assert "Making a karaoke file from an MP3" in body
    assert str(text.cget("state")) == "disabled"            # read-only
    assert gui.open_user_guide(root) is win                 # second press: same window
    assert not opened                                       # never the web browser

    text.yview_moveto(0)
    root.update()
    guide._open["jump"]("#tabs")
    root.update()
    top = text.index("@0,0")
    assert text.get(top, f"{top} lineend").startswith("3. The four tabs")


@pytest.mark.gui
def test_window_follows_light_and_dark(root):
    gui.open_user_guide(root)
    text = guide._open["text"]
    assert text.cget("background") == theme.PALETTES["dark"]["field"]
    theme.apply(root, "light")
    guide.restyle()
    assert text.cget("background") == theme.PALETTES["light"]["field"]
    guide._open["win"].destroy()
    guide.restyle()                                         # closed: nothing to do
    win = gui.open_user_guide(root)                         # opens again after closing
    assert win.winfo_exists()
