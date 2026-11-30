"""Look and feel shared by the main window and the preview.

Uses the Sun Valley ttk theme (`sv-ttk`, a small pure-Python package that
gives Tk a modern Windows 11 look) when it is installed, and falls back to a
hand-styled 'clam' theme otherwise, so the app still runs without it.
The chosen mode (dark/light) is remembered in ~/.ultrastar_song_manager.json.
"""
import json
import os
import shutil
import sys

SETTINGS = os.path.join(os.path.expanduser("~"), ".ultrastar_song_manager.json")
# the file's name before the rename to UltraStar Song Manager
OLD_SETTINGS = os.path.join(os.path.expanduser("~"), ".ultrastar_maker.json")


def migrate_settings(old=OLD_SETTINGS, new=SETTINGS):
    """Copy the old settings file to the new name once (the old one stays).
    Never overwrites an existing new file. True if it copied."""
    if os.path.exists(new) or not os.path.isfile(old):
        return False
    shutil.copyfile(old, new)
    return True


try:
    migrate_settings()
except OSError:
    pass

# colours for things ttk doesn't style: the log box and the preview canvas
PALETTES = {
    "dark": dict(bg="#1c1c1c", panel="#202020", field="#292929", fg="#f0f0f0",
                 muted="#9a9a9a", accent="#57c8ff", line="#333333",
                 roll="#1a1b22", grid="#272833", octave="#3a3c4a", text="#dcdce4",
                 note="#4f8ef7", gold="#f5c542", free="#8a8a95", ref="#ff7a59",
                 cursor="#ff4d4d", cut="#565868", tick="#4a4a58",
                 ok="#6cc070", err="#ff6b6b"),
    "light": dict(bg="#fafafa", panel="#f3f3f3", field="#ffffff", fg="#1c1c1c",
                  muted="#5f5f5f", accent="#005fb8", line="#d6d6d6",
                  roll="#fbfbfd", grid="#ebebf0", octave="#c9cbd6", text="#2a2a33",
                  note="#2f6fe0", gold="#d9a300", free="#9a9aa5", ref="#e5532d",
                  cursor="#d92020", cut="#a0a2b0", tick="#b8b8c4",
                  ok="#2e8b3a", err="#c62828"),
}

FONT = "Segoe UI" if sys.platform == "win32" else "TkDefaultFont"
MONO = ("Consolas", 9) if sys.platform == "win32" else ("TkFixedFont", 9)

_state = {"mode": None}


def load_mode():
    try:
        with open(SETTINGS, encoding="utf-8") as f:
            m = json.load(f).get("theme")
        return m if m in PALETTES else "dark"
    except (OSError, ValueError, AttributeError):
        return "dark"


def save_mode(mode):
    try:
        data = {}
        if os.path.isfile(SETTINGS):
            with open(SETTINGS, encoding="utf-8") as f:
                data = json.load(f)
        data["theme"] = mode
        with open(SETTINGS, "w", encoding="utf-8") as f:
            json.dump(data, f)
    except (OSError, ValueError):
        pass


def mode():
    return _state["mode"] or load_mode()


def palette():
    return PALETTES[mode()]


def apply(root, new_mode=None):
    """Theme the whole Tk app (call once on the root, again to switch)."""
    from tkinter import ttk
    m = new_mode or mode()
    _state["mode"] = m
    p = PALETTES[m]
    style = ttk.Style(root)
    try:
        import sv_ttk
        sv_ttk.set_theme(m, root)
        sv = True
    except Exception:            # not installed, or an old version
        sv = False
    if sv:
        from .fasttheme import speed_up
        try:
            speed_up(root)       # same look, far fewer slow image draws on Windows
        except Exception:
            pass
    else:
        style.theme_use("clam")
        style.configure(".", background=p["panel"], foreground=p["fg"],
                        fieldbackground=p["field"], bordercolor=p["line"],
                        lightcolor=p["panel"], darkcolor=p["panel"],
                        troughcolor=p["bg"], selectbackground=p["accent"],
                        insertcolor=p["fg"], font=(FONT, 10))
        style.map(".", foreground=[("disabled", p["muted"])])
        style.configure("TButton", padding=(12, 5))
        style.configure("TEntry", padding=4)
        style.configure("Accent.TButton", background=p["accent"],
                        foreground="#000000" if m == "dark" else "#ffffff")
        style.map("Accent.TButton", background=[("disabled", p["line"]),
                                                ("active", p["accent"])])
        style.configure("TLabelframe", background=p["panel"])
        style.configure("TLabelframe.Label", background=p["panel"], foreground=p["fg"])
        root.configure(background=p["panel"])
    style.configure("Title.TLabel", font=(FONT, 16, "bold"))
    style.configure("Sub.TLabel", foreground=p["muted"])
    style.configure("Status.TLabel", foreground=p["muted"])
    style.configure("Card.TLabelframe.Label", font=(FONT, 10, "bold"))
    # column titles padded like the cells (widgets.align_headings puts them left)
    style.configure("Treeview.Heading", padding=(8, 3), font=(FONT, 10, "bold"))
    style.configure("Treeview", rowheight=26)          # as the Inventory table
    _state["sv"] = sv
    dark_title_bar(root, m == "dark")
    return p


def refresh(root):
    """Re-apply the current theme to a fully built window.  Switching to the
    other mode and back forces every widget to redraw, exactly like the
    Dark/Light button does (a plain re-apply of the same theme may be a no-op)."""
    m = mode()
    apply(root, "light" if m == "dark" else "dark")
    apply(root, m)


def style_text(widget):
    """Colour a plain tk Text/ScrolledText (the log) to match the theme."""
    p = palette()
    widget.configure(background=p["field"], foreground=p["fg"],
                     insertbackground=p["fg"], selectbackground=p["accent"],
                     relief="flat", borderwidth=0, highlightthickness=1,
                     highlightbackground=p["line"], highlightcolor=p["accent"],
                     font=MONO, padx=8, pady=6)
    widget.tag_configure("err", foreground=p["err"])
    widget.tag_configure("ok", foreground=p["ok"])
    widget.tag_configure("muted", foreground=p["muted"])


def dark_title_bar(win, dark=True):
    """Windows 10 (1809+) / 11: match the title bar to the theme."""
    if sys.platform != "win32":
        return
    try:
        import ctypes
        win.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(win.winfo_id())
        val = ctypes.c_int(1 if dark else 0)
        for attr in (20, 19):    # DWMWA_USE_IMMERSIVE_DARK_MODE (new, old builds)
            if ctypes.windll.dwmapi.DwmSetWindowAttribute(
                    hwnd, attr, ctypes.byref(val), ctypes.sizeof(val)) == 0:
                break
    except Exception:
        pass
