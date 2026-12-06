"""Theme: remembered mode, palette, and the fallback when sv-ttk is missing."""
import os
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
    # a broken file is kept aside and this run's last good read stands in
    assert theme.load_mode() == "light"
    assert (tmp_path / "s.json.broken").read_text() == "not json"
    from ultrastar import settings
    settings._last_good.clear()                   # a fresh start: the default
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


def test_old_settings_file_is_migrated(tmp_path):
    old, new = tmp_path / ".ultrastar_maker.json", tmp_path / ".ultrastar_song_manager.json"
    assert theme.migrate_settings(str(old), str(new)) is False      # nothing to copy
    old.write_text('{"library": "C:\\dev\\UltraStar Songs"}', encoding="utf-8")
    assert theme.migrate_settings(str(old), str(new)) is True
    assert new.read_text(encoding="utf-8") == old.read_text(encoding="utf-8")
    assert old.exists()                                              # old one kept
    new.write_text('{"theme": "light"}', encoding="utf-8")
    assert theme.migrate_settings(str(old), str(new)) is False      # never overwritten
    assert new.read_text(encoding="utf-8") == '{"theme": "light"}'


def test_tests_use_a_private_settings_file():
    from ultrastar import settings
    home = os.path.expanduser("~")
    assert settings.SETTINGS == theme.SETTINGS
    assert not theme.SETTINGS.startswith(os.path.join(home, ".ultrastar"))
    assert not theme.OLD_SETTINGS.startswith(os.path.join(home, ".ultrastar"))
