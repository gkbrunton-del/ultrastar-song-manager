"""Year/genre lookup (iTunes + MusicBrainz) and writing it to songs."""
import json

from ultrastar import library, pipeline
from ultrastar.sources import songinfo
from ultrastar.sources.songinfo import lookup as real_lookup   # conftest stubs the module's

ITUNES = {"results": [
    {"artistName": "Oasis", "trackName": "Wonderwall (Remastered)", "releaseDate": "2014-09-29T07:00:00Z",
     "primaryGenreName": "Rock"},
    {"artistName": "Oasis", "trackName": "Wonderwall", "releaseDate": "1995-10-02T07:00:00Z",
     "primaryGenreName": "Rock"},
    {"artistName": "Oasis", "trackName": "Wonderwall", "releaseDate": "2010-06-14T07:00:00Z",
     "primaryGenreName": "Britpop"},
    {"artistName": "Ryan Adams", "trackName": "Wonderwall", "releaseDate": "1991-01-01T07:00:00Z",
     "primaryGenreName": "Country"}]}

MB = {"recordings": [
    {"title": "Wonderwall", "score": 100, "first-release-date": "1995-10-02",
     "artist-credit": [{"name": "Oasis", "joinphrase": ""}],
     "tags": [{"name": "britpop", "count": 3}]},
    {"title": "Wonderwall", "score": 100, "first-release-date": "1989",
     "artist-credit": [{"name": "Somebody", "joinphrase": ""}]}]}


def test_itunes_earliest_year_most_common_genre_same_artist_only():
    assert songinfo.parse_itunes(json.dumps(ITUNES), "Oasis", "Wonderwall") == ("1995", "Rock")


def test_musicbrainz_first_release_and_tag():
    assert songinfo.parse_musicbrainz(json.dumps(MB), "Oasis", "Wonderwall") == ("1995", "Britpop")


def test_lookup_combines_sources_and_survives_failure(monkeypatch):
    monkeypatch.setattr(songinfo, "fetch", lambda url: json.dumps(ITUNES).encode())
    monkeypatch.setattr(songinfo, "fetch_musicbrainz", lambda url: json.dumps(MB).encode())
    info = real_lookup("Oasis", "Wonderwall")
    assert (info["year"], info["genre"]) == ("1995", "Rock")

    def down(url):
        raise OSError("503")
    monkeypatch.setattr(songinfo, "fetch_musicbrainz", down)
    notes = []
    info = real_lookup("Oasis", "Wonderwall", notes.append)
    assert info["year"] == "1995" and notes[0].startswith("  (note: MusicBrainz")


def test_set_year_genre_header_or_mp3(tmp_path):
    d = tmp_path / "A - B"
    d.mkdir()
    chart = d / "A - B.txt"
    chart.write_text("#TITLE:B\n#ARTIST:A\n#MP3:A - B.mp3\n#BPM:300\n: 0 1 1 x\nE\n")
    e = library.read_song(str(d))
    assert library.set_year_genre(e, "1995", "") == {"YEAR": "1995"}
    e = library.read_song(str(d))
    assert e.year == "1995" and e.genre == ""
    library.set_year_genre(e, "", "Rock")
    assert library.read_song(str(d)).genre == "Rock"


def test_pipeline_adds_missing_year_genre_only(monkeypatch):
    monkeypatch.setattr(songinfo, "lookup", lambda a, t, log=None:
                        {"year": "1995", "genre": "Rock", "source": "iTunes"})

    class O:
        artist, title = "Oasis", "Wonderwall"
    meta = {"genre": "Britpop", "tags": {}}
    pipeline.add_year_genre(meta, O, lambda m: None)
    assert meta["year"] == "1995" and meta["genre"] == "Britpop"
    meta = {"tags": {"YEAR": "1994", "GENRE": "Pop"}}
    monkeypatch.setattr(songinfo, "lookup", lambda *a, **k: 1 / 0)    # not called
    pipeline.add_year_genre(meta, O, lambda m: None)
