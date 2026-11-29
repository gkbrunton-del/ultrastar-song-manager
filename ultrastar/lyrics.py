"""Lyrics: plain/LRC parsing, backing-vocal stripping, LRCLIB lookup."""
import re


def strip_backing(line):
    """Drop inline (backing vocals) / echoes, as hand-made charts do:
    "I said maybe (I said maybe)" -> "I said maybe"."""
    out = re.sub(r"\s*\([^()]*\)", "", line)
    return re.sub(r"\s+", " ", out).strip()


# Labels from a search-results page that some LRCLIB entries start with
# (seen: "Resumen / Letras / Videos / Escuchar / Otras grabaciones /
# Resultados principales" before Blur - Song 2).  Whisper then "finds" them in
# the instrumental intro and they become notes people delete.
PAGE_JUNK = {
    "resumen", "letras", "letra", "videos", "vídeos", "escuchar", "otras grabaciones",
    "resultados principales", "overview", "lyrics", "listen",
    "other recordings", "top results", "songtext", "paroles", "testo",
    "übersicht", "anhören", "écouter", "aperçu", "ascolta", "panoramica"}


def _is_page_junk(line):
    return re.sub(r"[\s:.]+", " ", line).strip().casefold() in PAGE_JUNK


def drop_page_junk(lines):
    """Leading lines that are web-page labels, not lyrics (see PAGE_JUNK).
    `lines` are strings or (time, string) tuples; only the start is trimmed."""
    k = 0
    while k < len(lines):
        body = lines[k][1] if isinstance(lines[k], tuple) else lines[k]
        if body.strip() and not _is_page_junk(body):
            break
        k += 1
    return lines[k:] if any(_is_page_junk(x[1] if isinstance(x, tuple) else x)
                            for x in lines[:k]) else lines


def parse_lyrics(text, keep_backing=False):
    lines = []
    for ln in drop_page_junk(text.splitlines()):
        ln = ln.strip()
        if not ln or re.fullmatch(r"\[.*\]|\(.*\)", ln):
            continue
        if not keep_backing:
            ln = strip_backing(ln)
        if ln:
            lines.append(ln.split())
    return lines


_LRC_TS = re.compile(r"\[(\d+):(\d{1,2}(?:[.:]\d+)?)\]")
_LRC_WORD = re.compile(r"<\d+:\d{1,2}(?:[.:]\d+)?>")


def parse_lrc(text):
    """LRC text -> [(seconds, line_text)] sorted by time (empty lines kept as
    markers, because they tell us where the previous line ends)."""
    out = []
    for ln in text.splitlines():
        stamps = _LRC_TS.findall(ln)
        if not stamps:
            continue
        body = _LRC_WORD.sub("", _LRC_TS.sub("", ln)).strip()
        for m, s in stamps:
            out.append((int(m) * 60 + float(s.replace(":", ".")), body))
    out.sort(key=lambda x: x[0])
    return out


def lrc_to_lines(entries, keep_backing=False):
    """-> (lyric_lines, windows): token lists and the (start, end) seconds in
    which each line is sung according to the LRC clock."""
    lines, windows = [], []
    entries = drop_page_junk(entries)
    for i, (t, body) in enumerate(entries):
        if not body or re.fullmatch(r"\[.*\]|\(.*\)", body):
            continue
        if not keep_backing:
            body = strip_backing(body)
            if not body:
                continue
        end = next((entries[k][0] for k in range(i + 1, len(entries))
                    if entries[k][0] > t), t + 8.0)
        lines.append(body.split())
        windows.append((t, min(end, t + 20.0)))
    return lines, windows


def read_lyrics(path, keep_backing=False):
    """-> (lines, windows or None).  .lrc / timestamped files give windows."""
    with open(path, encoding="utf-8", errors="replace") as f:
        text = f.read()
    if len(_LRC_TS.findall(text)) >= 3:
        lines, windows = lrc_to_lines(parse_lrc(text), keep_backing)
        if len(lines) >= 3:
            return lines, windows
    return parse_lyrics(text, keep_backing), None


_ARTIST_SPLIT = re.compile(r"\s*(?:&|,|;|\bfeat\.?|\bft\.?|\bfeaturing\b|\bx\b|"
                           r"\band\b|\bwith\b|\bvs\.?)\s*", re.I)


_THE = re.compile(r"^the\s+", re.I)


def artist_variants(artist):
    """Names to try on LRCLIB, as given first.  Download titles name every
    act ("The Fugees & Lauryn Hill") but LRCLIB files the song under one
    ("Fugees"), and a search with the whole name finds nothing.
    -> ["The Fugees & Lauryn Hill", "The Fugees", "Fugees", "Lauryn Hill"]"""
    out = []

    def add(a):
        a = a.strip(" -")
        if a and a.casefold() not in [o.casefold() for o in out]:
            out.append(a)
    add(artist)
    for part in [p for p in _ARTIST_SPLIT.split(artist or "") if p.strip()]:
        add(part)
        add(re.sub(r"^the\s+", "", part.strip(), flags=re.I))
    return out


def _name_key(s):
    return re.sub(r"^the", "", re.sub(r"[^\w]", "", (s or "").casefold()))


def _artist_matches(found, variants):
    f = _name_key(found)
    return bool(f) and any(_name_key(v) and (_name_key(v) in f or f in _name_key(v))
                           for v in variants)


def fetch_lyrics(artist, title, duration, log, get=None, max_others=8, near=10):
    """Look up lyrics on LRCLIB (https://lrclib.net), a free open API.
    Tries the artist as given, then each act in it without "The"
    (artist_variants), then a title-only search keeping results by one of
    those acts that are about as long as the song.  Other versions within
    `near` s of the song's length come back in 'others', so the pipeline can
    keep the one that fits what Whisper heard (pipeline.pick_lyrics).
    -> {'plain', 'synced', 'name', 'duration', 'others': [the other versions
    found, same keys]} or None"""
    import json
    import urllib.error
    import urllib.parse
    import urllib.request

    if get is None:
        def get(url):
            req = urllib.request.Request(url, headers={"User-Agent": "UltraStarMaker/1.0"})
            with urllib.request.urlopen(req, timeout=15) as r:
                return json.loads(r.read().decode("utf-8"))

    base = "https://lrclib.net/api/"
    log(f"Looking up lyrics on LRCLIB: {artist} - {title}")
    variants = artist_variants(artist)

    def usable(cs):
        return [c for c in cs if isinstance(c, dict)
                and (c.get("plainLyrics") or c.get("syncedLyrics"))]
    try:
        cands, found_as = [], None
        for a in variants:
            try:
                cands.append(get(base + "get?" + urllib.parse.urlencode({
                    "artist_name": a, "track_name": title,
                    "duration": int(round(duration))})))
            except urllib.error.HTTPError:
                pass
            res = get(base + "search?" + urllib.parse.urlencode(
                {"track_name": title, "artist_name": a}))
            cands = usable(cands + list(res or []))
            if a != artist:     # a part of the name: same title by someone else?
                cands = [c for c in cands if abs((c.get("duration") or 0) - duration) <= 5]
            if cands:
                found_as = a
                if a != artist:
                    log(f"  (found under the artist name '{a}')")
                break
        if cands:
            # free-text searches for other versions of the same song (an
            # entry titled "Fugees - Killing Me Softly With His Song" had the
            # full lyrics; the ones filed under the plain title were an edit)
            ids = {c.get("id") for c in cands}
            names = [found_as] + [v for v in variants if v != found_as]
            bare = [_THE.sub("", n) for n in names[:3]]
            for q in dict.fromkeys(f"{title} {n}" for n in bare):
                try:
                    res = get(base + "search?" + urllib.parse.urlencode({"q": q}))
                except Exception as e:
                    log(f"  (search '{q}' failed: {e})")
                    continue
                for c in usable(res or []):
                    if (c.get("id") not in ids and _artist_matches(c.get("artistName"), variants)
                            and abs((c.get("duration") or 0) - duration) <= near):
                        ids.add(c.get("id"))
                        cands.append(c)
        if not cands:
            res = get(base + "search?" + urllib.parse.urlencode({"q": title}))
            cands = [c for c in usable(res or [])
                     if _artist_matches(c.get("artistName"), variants)
                     and abs((c.get("duration") or 0) - duration) <= 5]
        if not cands:
            log("  No lyrics found online.")
            return None
        cands.sort(key=lambda r: abs((r.get("duration") or 0) - duration))
        best = cands[0]
        if not best.get("syncedLyrics"):      # prefer a synced one of about the same length
            for c in cands[1:]:
                if c.get("syncedLyrics") and abs((c.get("duration") or 0) - duration) <= 3:
                    best = c
                    break
        log(f"  Found: {best.get('artistName')} - {best.get('trackName')}"
            f"  ({'time-synced' if best.get('syncedLyrics') else 'plain'})")
        others = []          # other versions, for pipeline.pick_lyrics
        seen = {(best.get("plainLyrics"), best.get("syncedLyrics"))}
        for c in cands:
            key = (c.get("plainLyrics"), c.get("syncedLyrics"))
            if (key not in seen and len(others) < max_others
                    and abs((c.get("duration") or 0) - duration) <= near):
                seen.add(key)
                others.append({"plain": c.get("plainLyrics"), "synced": c.get("syncedLyrics"),
                               "name": f"{c.get('artistName')} - {c.get('trackName')}",
                               "duration": c.get("duration")})
        if others:
            log(f"  {len(others)} other version(s) of about the same length to compare")
        return {"plain": best.get("plainLyrics"), "synced": best.get("syncedLyrics"),
                "name": f"{best.get('artistName')} - {best.get('trackName')}",
                "duration": best.get("duration"), "others": others}
    except Exception as e:
        log(f"  Lyrics lookup failed: {e}")
        return None


def backing_words(text, ratio=3):
    """Words the lyrics mostly write in (brackets), i.e. backing vocals:
    "(Go West)", "(Together)".  Whisper hears those and they came back as
    extra sung words that people then delete.  -> set of lower-case words
    found inside brackets at least twice and `ratio` times as often as outside."""
    inside, outside = {}, {}
    for ln in (text or "").splitlines():
        ln = _LRC_WORD.sub("", _LRC_TS.sub("", ln))
        for part in re.findall(r"\(([^()]*)\)", ln):
            for w in re.findall(r"[\w']+", part.lower()):
                inside[w] = inside.get(w, 0) + 1
        for w in re.findall(r"[\w']+", re.sub(r"\([^()]*\)", " ", ln).lower()):
            outside[w] = outside.get(w, 0) + 1
    return {w for w, c in inside.items() if c >= 2 and c >= ratio * outside.get(w, 0)}


def backing_key(word):
    """A sung word as backing_words() spells it: ' West,' -> 'west'."""
    return re.sub(r"[^\w']", "", word.lower())
