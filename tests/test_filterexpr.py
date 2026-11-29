"""The filter boxes' search syntax (filterexpr.py)."""
from ultrastar.filterexpr import Filter, help_text, tokens

FIELDS = {"artist": lambda r: r["artist"], "title": lambda r: r["title"],
          "year": lambda r: r["year"], "genre": lambda r: r["genre"],
          "video": lambda r: r["video"]}
ROWS = [dict(artist="Oasis", title="Live Forever", year="1994", genre="Britpop", video=True),
        dict(artist="Blur", title="Song 2", year="", genre="", video=False),
        dict(artist="Pulp", title="Common People", year="1995", genre="Rock", video=True)]


def hits(q):
    f = Filter(q, FIELDS, lambda r: f"{r['artist']} {r['title']} {r['year']} {r['genre']}")
    return [r["artist"] for r in ROWS if f.match(r)]


def test_plain_words_phrases_and_not():
    assert hits("") == ["Oasis", "Blur", "Pulp"]
    assert hits("live oasis") == ["Oasis"]
    assert hits('"common people"') == ["Pulp"] and hits('"people common"') == []
    assert hits("-oasis") == ["Blur", "Pulp"]


def test_fields_blank_not_blank_and_alternatives():
    assert hits("year=") == ["Blur"] and hits("genre:") == ["Blur"]
    assert hits("genre!=") == ["Oasis", "Pulp"]
    assert hits("genre=rock|britpop") == ["Oasis", "Pulp"]
    assert hits("genre!=rock") == ["Oasis", "Blur"]
    assert hits("artist==blu") == [] and hits("artist==BLUR") == ["Blur"]
    assert hits("gen=rock") == ["Pulp"]                     # shortened field name
    assert hits("-year=1994") == ["Blur", "Pulp"]


def test_numbers_ranges_and_yes_no():
    assert hits("year>1994") == ["Pulp"] and hits("year<=1994") == ["Oasis"]
    assert hits("year=1990-1994") == ["Oasis"]
    assert hits("video=no") == ["Blur"] and hits("video=yes") == ["Oasis", "Pulp"]
    assert hits("year>abc") == []


def test_unknown_field_is_plain_text_and_help_lists_fields():
    assert hits("ac/dc=1") == []                  # no crash, searched as text
    assert tokens('a "b c" d=e') == ["a", '"b c"', "d=e"]
    text = help_text([("year", "release year")])
    assert "year=" in text and "release year" in text
