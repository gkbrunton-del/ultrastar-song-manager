"""Small Tk helpers shared by the tabs: a "?" button that explains a filter's
syntax, and hover tooltips (for a widget, or per row/column of a Treeview)."""


LOG_KEEP = 5000      # lines a log box keeps (long batch sessions)


def trim_log(text, keep=LOG_KEEP):
    """Drop a Tk Text log's oldest lines once it holds more than keep (+10%),
    so it doesn't grow without limit over a long session."""
    lines = int(text.index("end-1c").split(".")[0])
    if lines > keep + keep // 10:
        text.delete("1.0", f"{lines - keep + 1}.0")


def help_button(parent, title, text):
    """A small "?" button that shows `text` (fixed-width) in a window."""
    from tkinter import ttk
    b = ttk.Button(parent, text="?", width=3,
                   command=lambda: show_help(parent.winfo_toplevel(), title, text))
    Tooltip(b, lambda: "Search syntax")
    return b


def show_help(root, title, text):
    import tkinter as tk
    from tkinter import ttk

    from . import theme
    win = tk.Toplevel(root)
    win.title(title)
    win.transient(root)
    win.resizable(False, False)
    theme.dark_title_bar(win, theme.mode() == "dark")
    f = ttk.Frame(win, padding=14)
    f.pack(fill="both", expand=True)
    lines = text.splitlines()
    box = tk.Text(f, width=max(len(ln) for ln in lines) + 2, height=len(lines) + 1,
                  wrap="none", font=("Consolas", 10), borderwidth=0)
    theme.style_text(box)
    box.insert("1.0", text)
    box.config(state="disabled")
    box.pack(fill="both", expand=True)
    ttk.Button(f, text="Close", command=win.destroy).pack(anchor="e", pady=(10, 0))
    win.bind("<Escape>", lambda e: win.destroy())
    win.focus_set()
    return win


class Tooltip:
    """Hover text for a widget.  text: a string, or callable() -> str
    (callable(event) with per_event=True); an empty string shows nothing.
    Follows the mouse inside the widget, so it works for Treeview rows too
    (see tree_tooltip)."""
    DELAY = 450

    def __init__(self, widget, text, per_event=False):
        self.w, self.text, self.per_event = widget, text, per_event
        self.tip, self.after, self.shown = None, None, None
        widget.bind("<Enter>", self._schedule, add="+")
        widget.bind("<Motion>", self._schedule, add="+")
        widget.bind("<Leave>", self.hide, add="+")
        widget.bind("<ButtonPress>", self.hide, add="+")

    def _text(self, e):
        if isinstance(self.text, str):
            return self.text
        return (self.text(e) if self.per_event else self.text()) or ""

    def _schedule(self, e):
        txt = self._text(e)
        if txt == self.shown and self.tip is not None:
            return
        self.hide()
        if txt:
            self.after = self.w.after(self.DELAY, lambda: self.show(txt, e.x_root, e.y_root))

    def show(self, txt, x, y):
        import tkinter as tk

        from . import theme
        self.after = None
        p = theme.palette()
        self.tip = tk.Toplevel(self.w)
        self.tip.wm_overrideredirect(True)
        self.tip.wm_geometry(f"+{x + 14}+{y + 16}")
        tk.Label(self.tip, text=txt, justify="left", padx=8, pady=4,
                 bg=p.get("field", "#2b2b2b"), fg=p.get("fg", "#ffffff"),
                 relief="solid", borderwidth=1).pack()
        self.shown = txt

    def hide(self, _e=None):
        if self.after:
            self.w.after_cancel(self.after)
            self.after = None
        if self.tip is not None:
            try:
                self.tip.destroy()
            except Exception:
                pass
        self.tip, self.shown = None, None


def tree_tooltip(tree, text_for, heading_for=None):
    """Tooltip per cell: text_for(iid, column_key) -> str ('' = none); over
    a column heading, heading_for(column_key) when given."""
    def text(e):
        col = tree.identify_column(e.x)            # '#3'
        try:
            key = tree["columns"][int(col[1:]) - 1]
        except (ValueError, IndexError, TypeError):
            return ""
        if tree.identify_region(e.x, e.y) == "heading":
            return heading_for(key) if heading_for else ""
        iid = tree.identify_row(e.y)
        if not iid:
            return ""
        return text_for(iid, key)
    return Tooltip(tree, text, per_event=True)


def list_keys(tree, on_change=None, on_delete=None, on_activate=None):
    """The keys every list in the app answers to, the same on each tab:
    Ctrl+A selects every row (lists that take more than one), Delete runs
    on_delete (remove / delete the selected rows), Enter and double-click run
    on_activate (the list's main action).  -> select_all(), for menus."""
    def select_all(*_):
        if str(tree.cget("selectmode")) == "extended":
            tree.selection_set(tree.get_children())
            tree.focus_set()
            if on_change:
                on_change()
        return "break"

    def run(fn):
        def handler(*_):
            fn()
            return "break"
        return handler
    for key in ("<Control-a>", "<Control-A>"):
        tree.bind(key, select_all)
    if on_delete:
        tree.bind("<Delete>", run(on_delete))
    if on_activate:
        tree.bind("<Return>", run(on_activate))
        tree.bind("<KP_Enter>", run(on_activate))
        tree.bind("<Double-1>", lambda e: tree.identify_row(e.y) and run(on_activate)())
    return select_all


def popup_target(tree, e):
    """Right-click: the clicked row joins the selection (or becomes it, when it
    wasn't selected), as in a file manager.  -> the row's iid or ''."""
    iid = tree.identify_row(e.y)
    if iid and iid not in tree.selection():
        tree.selection_set(iid)
    tree.focus_set()
    return iid


def align_headings(tree):
    """Column titles sit where the column's text does (ttk centres them by
    default), like the Inventory's table: left for text, right for numbers."""
    for c in tree["columns"]:
        tree.heading(c, anchor=tree.column(c, "anchor"))


def mmss(seconds):
    """3:17 for 197 s; "" when unknown."""
    if not seconds:
        return ""
    s = int(round(seconds))
    return f"{s // 60}:{s % 60:02d}"


def seconds_of(text):
    """197.0 for "3:17" (the last m:ss in the text), None when there is none."""
    import re
    got = re.findall(r"(\d+):(\d\d)", text or "")
    return int(got[-1][0]) * 60 + int(got[-1][1]) if got else None


class TreeSorter:
    """Click a Treeview column heading to sort the rows by it, click again to
    reverse; the sorted heading shows an arrow.  keys: {column: fn(text) ->
    sort key} where the shown text doesn't sort right (default: numbers
    numerically, text case-insensitively, blanks last: table.sort_key).
    Call apply() after refilling the list to keep the order."""

    def __init__(self, tree, keys=None):
        self.tree, self.keys = tree, dict(keys or {})
        self.col, self.desc = None, False
        self.titles = {c: tree.heading(c, "text") for c in tree["columns"]}
        for c in tree["columns"]:
            tree.heading(c, command=lambda c=c: self.sort(c))

    def sort(self, col, desc=None):
        self.desc = (not self.desc if col == self.col else False) if desc is None else desc
        self.col = col
        self.apply()

    def apply(self):
        if not self.col:
            return
        from .table import sort_key
        key, t = self.keys.get(self.col, sort_key), self.tree
        rows = sorted(t.get_children(""), key=lambda i: key(t.set(i, self.col)),
                      reverse=self.desc)
        for n, iid in enumerate(rows):
            t.move(iid, "", n)
        for c, title in self.titles.items():
            arrow = ("  ▼" if self.desc else "  ▲") if c == self.col else ""
            t.heading(c, text=title + arrow)
