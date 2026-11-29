"""Confidence score of a generated chart (confidence.py)."""
from ultrastar import confidence as cf
from ultrastar.core import Note


def test_typical_song_scores_about_the_median_agreement():
    c = cf.score(voiced=0.87, keyfit=0.835, lines=0.68)
    assert 74 <= c["score"] <= 82 and c["reasons"] == []


def test_weak_pitch_and_key_score_low_with_reasons_worst_first():
    c = cf.score(voiced=0.6, keyfit=0.7, lines=0.3, outside=0.4)
    assert c["level"] == "low"
    assert c["reasons"][0].startswith("pitch heard on only 60%")
    assert any("another edit" in r for r in c["reasons"])


def test_penalties_for_no_isolation_no_lyrics_and_unheard_lyrics():
    base = cf.score(voiced=0.9, keyfit=0.9)["score"]
    assert cf.score(voiced=0.9, keyfit=0.9, isolated=False)["score"] == base - 20
    assert cf.score(voiced=0.9, keyfit=0.9, lyrics=False)["score"] == base - 8
    assert cf.score(voiced=0.9, keyfit=0.9, heard=0.2)["score"] == base - 9
    assert cf.score(voiced=0.9, keyfit=0.9, heard=0.8)["score"] == base


def test_score_is_clamped_and_levels():
    assert cf.score(voiced=0.0, keyfit=0.0, isolated=False)["score"] == 0
    assert cf.score(voiced=1.0, keyfit=1.0, lines=1.0)["score"] <= 100
    assert (cf.level(85), cf.level(70), cf.level(40), cf.level(None)) == \
        ("high", "medium", "low", "")


def test_voiced_fraction_skips_freestyle_notes():
    times = [i * 0.01 for i in range(300)]
    voiced = [i < 100 for i in range(300)]
    notes = [Note(0.0, 1.0, 5, "a", 0), Note(1.0, 2.0, 5, "b", 0),
             Note(2.0, 3.0, 5, "c", 0, kind="F")]
    assert abs(cf.voiced_fraction(notes, times, voiced) - 0.5) < 0.02


def test_describe_and_from_snapshot():
    c = cf.score(voiced=0.6, keyfit=0.9)
    assert cf.describe(c).startswith(f"{c['score']} (")
    assert cf.from_snapshot({"info": {"confidence": c}}) == c
    assert cf.from_snapshot({}) is None and cf.describe(None) == ""
