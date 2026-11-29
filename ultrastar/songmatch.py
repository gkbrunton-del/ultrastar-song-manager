"""Is a song already in the library?  Names are compared after tidying, so
"The masterplan" = "Masterplan", "Cigarettes and Alcohol" = "Cigarettes &
Alcohol", "Wonderwall (Remastered)" = "Wonderwall", "Jay-Z feat. X" = "Jay Z";
a close but not equal name is a "maybe".  No Tk.

    idx = LibraryIndex.from_folder("C:/dev/UltraStar Songs")
    idx.lookup("Oasis", "The Masterplan")   # ("have", "Oasis - The masterplan")
                                            # ("maybe", name) / ("", "")
"""
import difflib
import re
import unicodedata

from .library import song_folders

_BRACKETS = re.compile(r"\(.*?\)|\[.*?\]|\{.*?\}")
_FEAT = re.compile(r"\s(?:feat|featuring|ft|with|vs|x)\b.*$")
_VERSION = re.compile(r"\s+-\s+.*\b(?:remaster\w*|version|mix|edit|mono|stereo|live|"
                      r"single|radio|from|demo)\b.*$", re.I)


def _base(s):
    s = unicodedata.normalize("NFKD", s or "")
    s = "".join(c for c in s if not unicodedata.combining(c)).casefold()
    s = s.replace("&", " and ").replace("+", " and ")
    s = re.sub(r"['‘’`´]", "", s)       # Don't = Dont, not "don t"
    return s


def _tidy(s):
    s = re.sub(r"[\W_]+", " ", s)        # "_" too: song folders replace ? : / with _
    s = re.sub(r"^(?:the|a|an)\s+", "", s.strip())
    return re.sub(r"\s+", " ", s).strip()


def norm_title(t):
    t = _VERSION.sub("", _base(t))
    t = _BRACKETS.sub(" ", t)
    t = re.sub(r"\s(?:feat|featuring|ft)\b.*$", "", t)
    return _tidy(t)


def norm_artist(a):
    a = _BRACKETS.sub(" ", _base(a))
    a = re.sub(r"[\W_]+", " ", a)
    a = _FEAT.sub("", " " + a).strip()
    return _tidy(a)


def similar(a, b):
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    return difflib.SequenceMatcher(None, a, b).ratio()


def _compact(s):
    """Without spaces: 'Jay Z' = 'Jay-Z' = 'JayZ', 'Sk8er Boi' = 'Sk8erBoi'."""
    return s.replace(" ", "")


def _same_artist(a, b):
    if a == b:
        return True
    if not a or not b:
        return False
    sa, sb = a.replace(" ", ""), b.replace(" ", "")
    return sa == sb or similar(sa, sb) >= 0.88


def split_name(name):
    """'Artist - Title' folder name -> (artist, title)."""
    a, sep, t = name.partition(" - ")
    return (a.strip(), t.strip()) if sep else ("", name.strip())


class LibraryIndex:
    def __init__(self, names=()):
        self.items = []                 # (norm artist, norm title, name)
        self.by_key = {}
        for n in names:
            self.add(n)

    @classmethod
    def from_folder(cls, root):
        import os
        return cls(os.path.basename(f) for f in song_folders(root)) if root else cls()

    def add(self, name, artist=None, title=None):
        if artist is None:
            artist, title = split_name(name)
        a, t = norm_artist(artist), norm_title(title)
        self.items.append((a, t, name))
        self.by_key.setdefault((a, t), name)
        self.by_key.setdefault((_compact(a), _compact(t)), name)

    def __len__(self):
        return len(self.items)

    def lookup(self, artist, title):
        a, t = norm_artist(artist), norm_title(title)
        for key in ((a, t), (_compact(a), _compact(t))):
            if key in self.by_key:
                return "have", self.by_key[key]
        best, best_name = 0.0, ""
        for ia, it, name in self.items:
            if not _same_artist(a, ia):
                continue
            if it == t or _compact(it) == _compact(t):
                return "have", name
            r = similar(t, it)
            short, long_ = sorted((t, it), key=len)
            if len(short) >= 4 and (long_.startswith(short + " ") or
                                    long_.endswith(" " + short)):
                r = max(r, 0.9)
            if r > best:
                best, best_name = r, name
        return ("maybe", best_name) if best >= 0.86 else ("", "")
