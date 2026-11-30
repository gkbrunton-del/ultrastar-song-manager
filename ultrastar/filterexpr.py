"""The search syntax of the filter boxes (Inventory, Music Search).  No Tk.

    f = Filter('oasis year>=1994 genre= -live', FIELDS, text_of)
    rows = [r for r in rows if f.match(r)]

A query is words separated by spaces; a row must match every one of them:

    wonder            the word appears anywhere (artist, title, year, genre...)
    "live forever"    a phrase in quotes
    -live             the word does NOT appear anywhere
    year=1995         the field contains the value (field:value is the same)
    artist==oasis     the field is exactly the value
    genre=            the field is blank        genre!=   the field is not blank
    genre!=rock       the field does not contain the value
    genre=rock|pop    either value (works with = == and !=)
    year>1990  year<=1999  year=1990-1999   numbers (and ranges)
    video=no  cover=yes                      yes/no fields (Inventory)

Field names may be shortened as long as they are unambiguous (gen=rock).  A
word that names no field is searched for as ordinary text."""
import re

_TOKEN = re.compile(r'(?:[^\s"]+|"[^"]*")+')
_FIELD = re.compile(r"^([A-Za-z_]+)(==|!=|>=|<=|=|:|>|<)(.*)$", re.S)
YES = {"yes", "y", "true", "1", "have", "has", "ok", "found"}
NO = {"no", "n", "false", "0", "missing", "none", "not"}


def _unquote(s):
    s = s.strip()
    if len(s) >= 2 and s[0] == s[-1] == '"':
        return s[1:-1]
    return s.replace('"', "")


def _num(s):
    m = re.search(r"-?\d+(?:\.\d+)?", s or "")
    return float(m.group()) if m else None


def tokens(query):
    return _TOKEN.findall(query or "")


class Filter:
    """fields: {name: callable(row) -> str or bool}; text: callable(row) -> str
    searched by plain words."""

    def __init__(self, query, fields, text):
        self.fields, self.text = fields, text
        self.tests = [self._compile(t) for t in tokens(query)]
        self.tests = [t for t in self.tests if t is not None]

    # ------------------------------------------------------------ parse ---
    def field_name(self, name):
        name = name.lower()
        if name in self.fields:
            return name
        hits = [f for f in self.fields if f.startswith(name)]
        return hits[0] if len(hits) == 1 else None

    def _compile(self, tok):
        neg = tok.startswith("-") and len(tok) > 1
        body = tok[1:] if neg else tok
        m = _FIELD.match(body)
        if m and self.field_name(m.group(1)):
            name, op, val = self.field_name(m.group(1)), m.group(2), _unquote(m.group(3))
            test = self._field_test(self.fields[name], op, val)
        else:
            word = _unquote(body).casefold()
            if not word:
                return None
            text = self.text
            test = lambda row, w=word: w in text(row).casefold()   # noqa: E731
        return (lambda row: not test(row)) if neg else test

    @staticmethod
    def _field_test(get, op, val):
        v = val.casefold().strip()
        if op == ":":
            op = "="
        alts = [a.strip() for a in v.split("|")] if v else [""]

        def value(row):
            x = get(row)
            return x if isinstance(x, bool) else str(x if x is not None else "").casefold().strip()

        def contains(x, a):
            if isinstance(x, bool):
                return x is (a in YES) if a in YES | NO else False
            if a == "":
                return x == ""
            rng = re.fullmatch(r"(\d+)\s*-\s*(\d+)", a)
            if rng and _num(x) is not None:
                lo, hi = sorted((float(rng.group(1)), float(rng.group(2))))
                return lo <= _num(x) <= hi
            return a in x

        def equal(x, a):
            if isinstance(x, bool):
                return contains(x, a)
            return x == a

        if op in ("=", "==", "!="):
            hit = contains if op != "==" else equal
            if op == "!=":
                if v == "":
                    return lambda row: not contains(value(row), "")
                return lambda row: not any(hit(value(row), a) for a in alts)
            return lambda row: any(hit(value(row), a) for a in alts)
        limit = _num(v)
        if limit is None:
            return lambda row: False
        cmp = {">": lambda a: a > limit, "<": lambda a: a < limit,
               ">=": lambda a: a >= limit, "<=": lambda a: a <= limit}[op]

        def numeric(row):
            x = value(row)
            n = None if isinstance(x, bool) else _num(x)
            return n is not None and cmp(n)
        return numeric

    # ------------------------------------------------------------ match ---
    def match(self, row):
        return all(t(row) for t in self.tests)


def help_text(fields):
    """The text of a filter box's ? button. fields: [(name, what it is)]."""
    names = "\n".join(f"    {n:<10} {what}" for n, what in fields)
    return (
        "Type words to narrow the list; a song must match all of them.\n\n"
        "    wonder             the word appears anywhere\n"
        '    "live forever"     a phrase (in quotes)\n'
        "    -live              the word does not appear\n"
        "    year=1995          the field contains the value (year:1995 too)\n"
        "    artist==oasis      the field is exactly the value\n"
        "    genre=             the field is blank\n"
        "    genre!=            the field is not blank\n"
        "    genre!=rock        the field does not contain the value\n"
        "    genre=rock|pop     either value\n"
        "    year>1990   year<=1999   year=1990-1999   (numbers)\n\n"
        "Fields (can be shortened, e.g. gen=rock):\n" + names +
        "\n\nCase doesn't matter. Words that aren't a field are searched as text.")
