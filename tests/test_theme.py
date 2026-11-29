"""Theme: remembered mode, palette, and the fallback when sv-ttk is missing."""
import sys

import pytest

from ultrastar import theme

tk = pytest.importorskip("tkinter")


def test_mode_is_remembered(tmp_path, monkeypatch):
    monkeypatch.setattr(theme, "SETTINGS", str(tmp_path / "s.json"))
    assert theme.load_mode() == "dark"            # default
    theme.save_mode("light")
    assert theme.load_mode() == "light"
    (tmp_path / "s.json").write_text("not json")
    assert theme.load_mode() == "dark"


def test_palettes_have_same_keys():
    assert set(theme.PALETTES["dark"]) == set(theme.PALETTES["light"])


@pytest.mark.parametrize("have_sv", [True, False])
def test_apply_with_and_without_sv_ttk(monkeypatch, have_sv):
    if not have_sv:
        monkeypatch.setitem(sys.modules, "sv_ttk", None)   # import fails
    try:
        root = tk.Tk()
    except tk.TclError as e:
        pytest.skip(f"no display: {e}")
    try:
        root.withdraw()
        for m in ("light", "dark"):
            p = theme.apply(root, m)
            assert theme.mode() == m and p is theme.PALETTES[m]
        theme.refresh(root)
        assert theme.mode() == "dark"
        t = tk.Text(root)
        theme.style_text(t)
        assert t.cget("background") == theme.PALETTES["dark"]["field"]
    finally:
        root.destroy()
