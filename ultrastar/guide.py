"""The User Guide in a window of the app's own (no web browser).

USER_GUIDE.html is plain, simple HTML (headings, paragraphs, lists, tables,
bold/italic/code, a contents list of #links).  `parse` turns it into runs of
text with style names; `show` lays those into a read-only Tk Text in a
Toplevel styled like the rest of the app (dark/light).  Standard library only,
so the installer needs nothing new.  Links to #sections jump within the window;
any web link opens in the browser.
"""
import os
import re
from html.parser import HTMLParser

from . import theme

# block elements: blank lines before them (1 = start a new line, 2 = blank line)
_BLOCK = {"h1": 2, "h2": 2, "h3": 2, "p": 2, "ol": 2, "ul": 2, "table": 2,
          "div": 2, "nav": 2, "li": 1, "tr": 2, "th": 1, "td": 1}
_SKIP = {"head", "style", "script", "title"}
_INLINE = {"b": "b", "strong": "b", "i": "i", "em": "i", "code": "code"}


class _Parser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.runs = []          # [text, (tags...)]
        self.anchors = {}       # id -> character offset
        self.title = ""
        self.tags = []          # open style tags (stack of lists)
        self.lists = []         # [kind, counter] per open ol/ul
        self.skip = 0
        self.in_title = False
        self.pos = 0
        self.link = None

    # -- output helpers --
    def _trailing_newlines(self):
        n = 0
        for text, _ in reversed(self.runs):
            stripped = text.rstrip("\n")
            n += len(text) - len(stripped)
            if stripped:
                return n
        return 99           # start of the document: no break needed

    def _emit(self, text, tags):
        if not text:
            return
        self.runs.append([text, tuple(tags)])
        self.pos += len(text)

    def _break(self, n):
        if self.runs and self.runs[-1][0].endswith(" "):
            self.runs[-1][0] = self.runs[-1][0].rstrip(" ")
            self.pos = sum(len(t) for t, _ in self.runs)
        have = self._trailing_newlines()
        if have < n:
            self._emit("\n" * (n - have), self._flat())

    def _flat(self):
        out = []
        for group in self.tags:
            out.extend(group)
        if self.link:
            out.append(self.link)
        return out

    def _at_line_start(self):
        return self._trailing_newlines() > 0

    # -- parser callbacks --
    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag in _SKIP:
            self.skip += 1
            self.in_title = tag == "title"
            return
        if self.skip:
            return
        if tag == "br":
            self._emit("\n", self._flat())
            return
        if tag in _BLOCK:
            self._break(_BLOCK[tag])
        if a.get("id"):
            self.anchors[a["id"]] = self.pos
        group = []
        cls = a.get("class", "")
        if tag in ("h1", "h2", "h3"):
            group.append(tag)
        elif tag in _INLINE:
            group.append(_INLINE[tag])
        elif tag == "th":
            group.append("th")
        elif tag == "td":
            group.append("td")
        elif tag == "nav":
            group.append("nav")
        elif tag == "a":
            href = a.get("href", "")
            if href:
                self.link = "link:" + href
                group.append("a")
        elif tag in ("ol", "ul"):
            self.lists.append([tag, 0])
        elif tag == "li":
            depth = max(1, len(self.lists))
            group.append(f"li{min(depth, 3)}")
        if tag == "p" and "sub" in cls.split():
            group.append("sub")
        if tag == "div" and "note" in cls.split():
            group.append("note")
        self.tags.append(group)
        if tag == "li":
            kind = self.lists[-1] if self.lists else ["ul", 0]
            kind[1] += 1
            self._emit(f"{kind[1]}.  " if kind[0] == "ol" else "•  ", self._flat())

    def handle_endtag(self, tag):
        if tag in _SKIP:
            self.skip = max(0, self.skip - 1)
            self.in_title = False
            return
        if self.skip or tag == "br":
            return
        if tag == "a":
            self.link = None
        if self.tags:
            self.tags.pop()
        if tag in ("ol", "ul") and self.lists:
            self.lists.pop()
        if tag in _BLOCK:
            self._break(1)

    def handle_data(self, data):
        if self.skip:
            if self.in_title:
                self.title += data
            return
        text = re.sub(r"[ \t\r\n]+", " ", data)
        if self._at_line_start():
            text = text.lstrip(" ")
        elif text.startswith(" ") and self.runs and self.runs[-1][0].endswith(" "):
            text = text[1:]
        self._emit(text, self._flat())

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in ("br",):
            self.handle_endtag(tag)


def parse(html):
    """(title, runs, anchors): runs are [text, tags] pairs, anchors map each
    element id to its offset in the joined text."""
    p = _Parser()
    p.feed(html)
    p.close()
    runs = p.runs
    # no trailing blank lines
    while runs and not runs[-1][0].strip("\n"):
        p.pos -= len(runs.pop()[0])
    if runs:
        runs[-1][0] = runs[-1][0].rstrip("\n")
    return p.title.strip(), runs, p.anchors


def _fonts():
    f = theme.FONT
    return {"body": (f, 11), "h1": (f, 20, "bold"), "h2": (f, 15, "bold"),
            "h3": (f, 12, "bold"), "b": (f, 11, "bold"), "i": (f, 11, "italic"),
            "th": (f, 11, "bold"), "code": (theme.MONO[0], 10)}


def _style(text):
    """Colours and fonts for the guide's Text (again after a theme switch)."""
    p = theme.palette()
    fonts = _fonts()
    text.configure(background=p["field"], foreground=p["fg"], font=fonts["body"],
                   selectbackground=p["accent"], insertbackground=p["field"],
                   relief="flat", borderwidth=0, highlightthickness=0,
                   padx=28, pady=20, wrap="word", spacing1=2, spacing3=2,
                   cursor="arrow")
    soft = p["panel"]
    text.tag_configure("h1", font=fonts["h1"], spacing3=2)
    text.tag_configure("h2", font=fonts["h2"], foreground=p["accent"], spacing1=8)
    text.tag_configure("h3", font=fonts["h3"], spacing1=4)
    text.tag_configure("sub", foreground=p["muted"])
    text.tag_configure("b", font=fonts["b"])
    text.tag_configure("th", font=fonts["th"], lmargin1=8, lmargin2=8)
    text.tag_configure("td", lmargin1=28, lmargin2=28)
    text.tag_configure("i", font=fonts["i"])
    text.tag_configure("code", font=fonts["code"], background=soft)
    text.tag_configure("note", background=soft, lmargin1=12, lmargin2=12,
                       rmargin=12)
    text.tag_configure("nav", lmargin1=8, lmargin2=8)
    for n in (1, 2, 3):
        text.tag_configure(f"li{n}", lmargin1=12 + 22 * (n - 1),
                           lmargin2=36 + 22 * (n - 1))
    text.tag_configure("a", foreground=p["accent"], underline=True)
    # priorities: later wins, so bold/code fonts beat the heading/body ones
    for t in ("note", "nav", "li1", "li2", "li3", "td", "th", "h1", "h2", "h3",
              "sub", "i", "b", "code", "a"):
        text.tag_raise(t)


_open = {}


def restyle():
    """Re-colour an open guide window after a Light/Dark switch."""
    win = _open.get("win")
    if win is not None and win.winfo_exists():
        _style(_open["text"])
        theme.dark_title_bar(win, theme.mode() == "dark")


def show(parent, path):
    """Open the guide in its own window, or bring it to the front if it is
    already open.  Returns the Toplevel."""
    import tkinter as tk
    from tkinter import ttk

    win = _open.get("win")
    if win is not None and win.winfo_exists():
        win.deiconify()
        win.lift()
        win.focus_force()
        return win

    with open(path, encoding="utf-8") as f:
        title, runs, anchors = parse(f.read())

    win = tk.Toplevel(parent)
    win.title(title or "User Guide")
    win.geometry("860x760")
    win.minsize(420, 300)
    frame = ttk.Frame(win)
    frame.pack(fill="both", expand=True)
    text = tk.Text(frame, undo=False)
    bar = ttk.Scrollbar(frame, orient="vertical", command=text.yview)
    text.configure(yscrollcommand=bar.set)
    bar.pack(side="right", fill="y")
    text.pack(side="left", fill="both", expand=True)
    _style(text)

    for chunk, tags in runs:
        text.insert("end", chunk, tags)
    for name, offset in anchors.items():
        text.mark_set(f"anchor:{name}", f"1.0 + {offset} chars")
        text.mark_gravity(f"anchor:{name}", "left")
    text.configure(state="disabled")

    def jump(href):
        if href.startswith("#"):
            mark = f"anchor:{href[1:]}"
            if mark in text.mark_names():
                text.yview(mark)
        elif re.match(r"https?://", href):
            import webbrowser
            webbrowser.open(href)

    def link_at(event):
        for tag in text.tag_names(f"@{event.x},{event.y}"):
            if tag.startswith("link:"):
                return tag[5:]
        return None

    def on_click(event):
        href = link_at(event)
        if href:
            jump(href)
            return "break"

    def on_motion(event):
        text.configure(cursor="hand2" if link_at(event) else "arrow")

    text.bind("<Button-1>", on_click)
    text.bind("<Motion>", on_motion)
    # read-only, but keep the keyboard useful: scroll keys, copy, select all
    for seq, cmd in (("<Prior>", lambda: text.yview_scroll(-1, "pages")),
                     ("<Next>", lambda: text.yview_scroll(1, "pages")),
                     ("<Up>", lambda: text.yview_scroll(-3, "units")),
                     ("<Down>", lambda: text.yview_scroll(3, "units")),
                     ("<Home>", lambda: text.yview_moveto(0)),
                     ("<End>", lambda: text.yview_moveto(1))):
        win.bind(seq, lambda e, c=cmd: (c(), "break")[1])
    win.bind("<Escape>", lambda e: win.destroy())
    win.bind("<Control-a>", lambda e: (text.tag_add("sel", "1.0", "end"), "break")[1])
    text.focus_set()

    _open.update(win=win, text=text, jump=jump)
    theme.dark_title_bar(win, theme.mode() == "dark")
    return win


def guide_text(path):
    """The guide's plain text (for tests and a quick look)."""
    with open(path, encoding="utf-8") as f:
        return "".join(t for t, _ in parse(f.read())[1])


if __name__ == "__main__":          # python -m ultrastar.guide: preview the window
    import tkinter as tk
    from .core import ROOT
    r = tk.Tk()
    r.withdraw()
    theme.apply(r)
    w = show(r, os.path.join(ROOT, "USER_GUIDE.html"))
    w.protocol("WM_DELETE_WINDOW", r.destroy)
    w.bind("<Destroy>", lambda e: e.widget is w and r.destroy())
    r.mainloop()
