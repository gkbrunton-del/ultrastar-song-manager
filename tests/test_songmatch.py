"""Is a song already in the library? (songmatch.py)"""
from ultrastar.songmatch import LibraryIndex, norm_artist, norm_title

LIB = ["Oasis - The masterplan", "Oasis - Cigarettes & Alcohol", "Oasis - Wonderwall",
       "Beyoncé - Halo", "Jay-Z - Empire State of Mind", "The Killers - Mr. Brightside"]


def test_names_are_tidied():
    assert norm_title("Wonderwall (Remastered 2014)") == "wonderwall"
    assert norm_title("Champagne Supernova - 2014 Remaster") == "champagne supernova"
    assert norm_title("Cigarettes and Alcohol") == norm_title("Cigarettes & Alcohol")
    assert norm_artist("Jay-Z feat. Alicia Keys") == norm_artist("JAY Z")
    assert norm_artist("The Killers") == norm_artist("Killers")
    assert norm_artist("Beyonce") == norm_artist("Beyoncé")


def test_have_maybe_and_missing():
    idx = LibraryIndex(LIB)
    assert idx.lookup("Oasis", "Masterplan") == ("have", "Oasis - The masterplan")
    assert idx.lookup("Oasis", "Cigarettes and Alcohol")[0] == "have"
    assert idx.lookup("Jay-Z feat. Alicia Keys", "Empire State of Mind")[0] == "have"
    assert idx.lookup("Killers", "Mr Brightside")[0] == "have"
    assert idx.lookup("Beyonce", "Halo") == ("have", "Beyoncé - Halo")
    assert idx.lookup("Oasis", "Wonderwal") == ("maybe", "Oasis - Wonderwall")
    assert idx.lookup("Oasis", "Live Forever") == ("", "")
    assert idx.lookup("Blur", "Wonderwall") == ("", "")


def test_case_and_punctuation_differences_are_the_same_song():
    idx = LibraryIndex(["Annie - I Know Ur Girlfriend Hates Me", "Oasis - Don't Look Back In Anger",
                        "Weezer - Why_ (Bonus)", "Avril Lavigne - Sk8er Boi",
                        "AC_DC - Back In Black"])
    assert idx.lookup("ANNIE", "i know ur girlfriend hates me")[0] == "have"
    assert idx.lookup("Oasis", "Dont Look Back in Anger")[0] == "have"
    assert idx.lookup("Oasis", "Don’t Look Back In Anger")[0] == "have"
    assert idx.lookup("Weezer", "Why?")[0] == "have"            # folder: ? -> _
    assert idx.lookup("Avril Lavigne", "Sk8er-Boi")[0] == "have"
    assert idx.lookup("AC/DC", "Back in Black")[0] == "have"


def test_index_from_a_library_folder(tmp_path):
    for n in ("Oasis - Wonderwall", ".cache", "Blur - Song 2"):
        (tmp_path / n).mkdir()
    (tmp_path / "notes.txt").write_text("x")
    idx = LibraryIndex.from_folder(str(tmp_path))
    assert len(idx) == 2 and idx.lookup("blur", "song 2")[0] == "have"
    assert len(LibraryIndex.from_folder("")) == 0
