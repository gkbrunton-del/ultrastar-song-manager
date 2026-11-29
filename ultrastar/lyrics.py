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


def fetch_lyrics(artist, title, duration, log):
    """Look up lyrics on LRCLIB (https://lrclib.net), a free open API.
    -> {'plain': str|None, 'synced': str|None} or None"""
    import json
    import urllib.error
    import urllib.parse
    import urllib.request

    def get(url):
        req = urllib.request.Request(url, headers={"User-Agent": "UltraStarMaker/1.0"})
        with urllib.request.urlopen(req, timeout=15) as r:
            return json.loads(r.read().decode("utf-8"))

    base = "https://lrclib.net/api/"
    log(f"Looking up lyrics on LRCLIB: {artist} - {title}")
    try:
        cands = []
        try:
            cands.append(get(base + "get?" + urllib.parse.urlencode({
                "artist_name": artist, "track_name": title,
                "duration": int(round(duration))})))
        except urllib.error.HTTPError:
            pass
        res = get(base + "search?" + urllib.parse.urlencode(
            {"track_name": title, "artist_name": artist}))
        cands += [r for r in res if isinstance(r, dict)]
        cands = [c for c in cands if c.get("plainLyrics") or c.get("syncedLyrics")]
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
        return {"plain": best.get("plainLyrics"), "synced": best.get("syncedLyrics")}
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
