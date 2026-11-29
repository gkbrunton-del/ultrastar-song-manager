"""Every chart in the song library (UltraStar Songs/, never committed) must
load in the chart reader, the Chart Editor model and compare.py, and an
unchanged editor save must give back the same notes.  Real hand-made and
generated charts catch format cases the small test charts don't.
Skipped when the library folder isn't there (e.g. a fresh checkout)."""
import glob
import os
import shutil

import pytest

from ultrastar import compare, core
from ultrastar.chart import load_ultrastar, read_header
from ultrastar.chartdoc import ChartDoc


def library_charts():
    root = core.DEFAULT_OUT
    pats = ("*.txt", "*.txt.orig", "*.orig.txt")
    found = []
    for d in sorted(glob.glob(os.path.join(root, "*"))):
        if not os.path.isdir(d) or os.path.basename(d).startswith("."):
            continue
        for pat in pats:
            for p in sorted(glob.glob(os.path.join(d, pat))):
                if not os.path.basename(p).startswith("fetched_lyrics"):
                    found.append(p)
    return found


CHARTS = library_charts()
ids = [os.path.relpath(p, core.DEFAULT_OUT) for p in CHARTS]


@pytest.mark.skipif(not CHARTS, reason="no song library charts on this machine")
@pytest.mark.parametrize("path", CHARTS, ids=ids)
def test_library_chart_loads_everywhere(path, tmp_path):
    hdr = read_header(path)
    assert hdr.get("BPM"), "no #BPM"
    c = load_ultrastar(path)
    assert c["notes"], "no notes"
    starts = [n["start"] for n in c["notes"]]
    assert starts == sorted(starts), "notes out of order"
    notes, bpm, gap = compare.parse(path)
    assert len(notes) == len(c["notes"]) and bpm > 0
    doc = ChartDoc(path)
    if doc.read_only:
        pytest.skip(doc.read_only)
    copy = tmp_path / "copy.txt"
    shutil.copyfile(path, copy)
    out = tmp_path / "saved.txt"
    doc.save(str(out))
    before = [(n["start"], n["end"], n["pitch"], n["text"]) for n in c["notes"]]
    after = [(n["start"], n["end"], n["pitch"], n["text"])
             for n in load_ultrastar(str(out))["notes"]]
    assert after == before
    assert load_ultrastar(str(out))["cuts"] == pytest.approx(c["cuts"])
