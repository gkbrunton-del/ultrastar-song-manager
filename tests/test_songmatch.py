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


def _slow_lookup(idx, artist, title):
    """The lookup as it was before the speed-up: every song compared in turn."""
    import difflib

    from ultrastar import songmatch as sm
    a, t = norm_artist(artist), norm_title(title)
    for key in ((a, t), (sm._compact(a), sm._compact(t))):
        if key in idx.by_key:
            return "have", idx.by_key[key]
    best, best_name = 0.0, ""
    for ia, it, name in idx.items:
        sa, sb = a.replace(" ", ""), ia.replace(" ", "")
        same = a == ia or (a and ia and (sa == sb or
                           difflib.SequenceMatcher(None, sa, sb).ratio() >= 0.88))
        if not same:
            continue
        if it == t or sm._compact(it) == sm._compact(t):
            return "have", name
        r = sm.similar(t, it)
        short, long_ = sorted((t, it), key=len)
        if len(short) >= 4 and (long_.startswith(short + " ") or long_.endswith(" " + short)):
            r = max(r, 0.9)
        if r > best:
            best, best_name = r, name
    return ("maybe", best_name) if best >= 0.86 else ("", "")


def test_quick_lookup_gives_the_same_answers():
    names = LIB + ["Oasis - Wonderwall (Live)", "Oasys - Wonderwal", "Oasis - Whatever",
                   "Blur - Song 2", "Blurr - Song Two", "Bluur - Song 2", "Jay Z - 99 Problems",
                   "Killers - Human", "Beyonce - Halo (Remix)", "Beyonce Knowles - Halo"]
    idx = LibraryIndex(names)
    asks = [(a, t) for a, t in (n.split(" - ", 1) for n in names)]
    asks += [("Oasis", "Wonderwal"), ("Oasiss", "Whatevr"), ("Blur", "Song"),
             ("Blu", "Song 2"), ("Jayz", "99 problem"), ("", "Halo"), ("Beyonc", "Hal"),
             ("Killers The", "Human!"), ("Unknown", "Song 2"), ("Oasis", "")]
    for a, t in asks:
        assert idx.lookup(a, t) == _slow_lookup(idx, a, t), (a, t)
        assert idx.lookup(a, t) == _slow_lookup(idx, a, t)        # remembered: same


def test_folder_index_is_reused_until_the_folders_change(tmp_path):
    (tmp_path / "Oasis - Wonderwall").mkdir()
    a = LibraryIndex.from_folder(str(tmp_path))
    assert LibraryIndex.from_folder(str(tmp_path)) is a
    assert a.lookup("Blur", "Song 2") == ("", "")
    (tmp_path / "Blur - Song 2").mkdir()
    b = LibraryIndex.from_folder(str(tmp_path))
    assert b is not a and b.lookup("Blur", "Song 2")[0] == "have"
