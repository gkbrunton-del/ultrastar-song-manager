"""fasttheme: sv-ttk's elements get quick twins that draw the same pixels."""
import pytest

tk = pytest.importorskip("tkinter")
sv_ttk = pytest.importorskip("sv_ttk")

from ultrastar import fasttheme  # noqa: E402


@pytest.fixture
def root():
    try:
        r = tk.Tk()
    except tk.TclError as e:
        pytest.skip(f"no display: {e}")
    r.withdraw()
    yield r
    r.destroy()


def test_layouts_point_at_twins_with_the_same_size(root):
    from tkinter import ttk
    sv_ttk.set_theme("dark", root)
    before = {}
    for cls, w in (("TButton", ttk.Button(root, text="x")), ("TEntry", ttk.Entry(root)),
                   ("TLabelframe", ttk.Labelframe(root, text="x"))):
        w.pack()
        root.update_idletasks()
        before[cls] = (w, w.winfo_reqwidth(), w.winfo_reqheight())
    n = fasttheme.speed_up(root)
    assert n > 10
    assert fasttheme.speed_up(root) == n                  # once per Tk
    assert "Usfast" in root.tk.eval("ttk::style layout TNotebook")
    assert "Usfast" in root.tk.eval(
        "ttk::style theme settings sun-valley-light {ttk::style layout TEntry}")
    for cls, (w, rw, rh) in before.items():                # no widget grows or shrinks
        w.pack_forget()
        w.pack()
        root.update_idletasks()
        assert (w.winfo_reqwidth(), w.winfo_reqheight()) == (rw, rh), cls


def test_bigger_picture_repeats_the_middle(root):
    img = tk.PhotoImage(master=root, width=6, height=5)
    colours = ["#ff0000", "#00ff00", "#0000ff", "#ffff00", "#00ffff", "#ff00ff"]
    for x in range(6):
        for y in range(5):
            img.put(colours[(x + y) % 6], (x, y))
    root.tk.eval(fasttheme._TCL)
    root.tk.eval("set ::usfast::target 20")
    big = root.tk.call("::usfast::bigger", img.name, 1, 1, 2, 1, 1, 1)
    W, H = int(root.tk.call("image", "width", big)), int(root.tk.call("image", "height", big))
    assert (W - 3) % 3 == 0 and W - 3 >= 20 and (H - 2) % 3 == 0 and H - 2 >= 20

    def px(name, x, y):
        return tuple(int(v) for v in root.tk.splitlist(root.tk.call(name, "get", x, y)))

    def src(x, y, w, h, bl, bt, br, bb):         # where ttk's tiling takes pixel x, y from
        def one(v, size, b0, b1, total):
            if v < b0:
                return v
            if v >= total - b1:
                return size - (total - v)
            return b0 + (v - b0) % (size - b0 - b1)
        return one(x, 6, bl, br, w), one(y, 5, bt, bb, h)
    for x in range(W):
        for y in range(H):
            assert px(big, x, y) == px(img.name, *src(x, y, W, H, 1, 1, 2, 1))
