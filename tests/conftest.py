"""Shared test setup.

- Keeps the run offline: generate() looks up year/genre online.
- Keeps the user's real ~/.ultrastar_song_manager.json (library folder, dark/light
  mode) untouched: every test gets its own settings file.
- A test that needs a library this machine doesn't have (pygame, cv2, mutagen,
  soundfile, librosa, ...) is reported as SKIPPED with the module name instead
  of failing, so a missing optional install never looks like a regression.
- --update-baselines rewrites the stored results of the regression tests
  (tests/baselines/) instead of comparing against them.
"""
import pytest


def pytest_addoption(parser):
    parser.addoption("--update-baselines", action="store_true", default=False,
                     help="rewrite tests/baselines/* from this run instead of comparing")


@pytest.fixture
def update_baselines(request):
    return request.config.getoption("--update-baselines")


@pytest.fixture(autouse=True)
def _no_online_year_genre(monkeypatch):
    from ultrastar.sources import songinfo
    monkeypatch.setattr(songinfo, "lookup",
                        lambda artist, title, log=None: {"year": "", "genre": "", "source": ""})


@pytest.fixture(autouse=True)
def _tk_garbage_on_the_main_thread():
    """Free each test's leftover Tk objects here, on the main thread.  Left
    for later, Python's garbage collector may run on a worker thread (a
    library scan) and free them there: Tcl then aborts the whole run
    ("Windows fatal exception 0x80000003" in a scan thread)."""
    yield
    import gc
    gc.collect()


@pytest.fixture(autouse=True)
def _no_video_probing(monkeypatch):
    """The test songs' videos are a byte of text: the Inventory's background
    video measuring (library.fill_res) would start ffprobe/ffmpeg/OpenCV on
    each.  Tests that measure videos patch probe_video themselves."""
    from ultrastar.sources import audio_extract
    monkeypatch.setattr(audio_extract, "probe_video", lambda path, ffmpeg=None: (None, None))


class _MemoryVault:
    """Stands in for Windows Credential Manager: tests never write to it."""

    def __init__(self):
        self.items = {}

    def available(self):
        return True

    def write(self, target, user, password):
        self.items[target] = (user, password)

    def read(self, target):
        return self.items.get(target)

    def delete(self, target):
        self.items.pop(target, None)


@pytest.fixture(autouse=True)
def _private_password_store(monkeypatch):
    from ultrastar import credentials
    monkeypatch.setattr(credentials, "vault", _MemoryVault())


@pytest.fixture(autouse=True)
def _no_online_lyrics_check(monkeypatch):
    """Downloads check the synced lyrics against the song length online
    (batch.check_lyrics); tests of it pass their own fetch."""
    from ultrastar import batch
    real = batch.check_lyrics

    def offline(mp3, artist, title, log, fetch=None, length=None):
        if fetch is None:
            return {"ok": None, "note": "offline (tests)"}
        return real(mp3, artist, title, log, fetch=fetch, length=length)
    monkeypatch.setattr(batch, "check_lyrics", offline)


@pytest.fixture(autouse=True)
def _private_settings_file(tmp_path_factory, monkeypatch):
    from ultrastar import settings, theme
    d = tmp_path_factory.mktemp("settings")
    p = str(d / "ultrastar_song_manager.json")
    monkeypatch.setattr(theme, "SETTINGS", p)
    monkeypatch.setattr(theme, "OLD_SETTINGS", str(d / "ultrastar_maker.json"))
    monkeypatch.setattr(settings, "SETTINGS", p)


def _missing_third_party(excinfo):
    """The top-level name of a missing non-ultrastar module, else None."""
    if excinfo is None or not excinfo.errisinstance(ModuleNotFoundError):
        return None
    name = (getattr(excinfo.value, "name", None) or "").split(".")[0]
    if not name or name in ("ultrastar", "tests"):
        return None
    return name


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    outcome = yield
    rep = outcome.get_result()
    if rep.failed and call.excinfo is not None:
        name = _missing_third_party(call.excinfo)
        if name:
            rep.outcome = "skipped"
            path, line, _ = item.reportinfo()
            rep.longrepr = (str(path), (line or 0) + 1,
                            f"Skipped: module '{name}' is not installed here "
                            f"(pip install -r requirements.txt)")


@pytest.fixture(autouse=True)
def _no_alignment_model(request, monkeypatch):
    """Tests stay offline: the wav2vec2 forced-alignment model is never loaded
    (or downloaded). test_force_align.py replaces it with fakes. The accuracy
    tests (real songs, -m accuracy) use the real model when torchaudio and
    the model are there, so the baselines measure and protect it; without
    them realign() logs that it skipped and the chart is made without it."""
    if request.node.get_closest_marker("accuracy"):
        return
    from ultrastar import force_align

    def no_model(device=None):
        raise OSError("alignment model not loaded in tests")
    monkeypatch.setattr(force_align, "load_model", no_model)
