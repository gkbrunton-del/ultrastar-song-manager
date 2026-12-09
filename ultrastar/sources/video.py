"""Download music videos with yt-dlp (https://github.com/yt-dlp/yt-dlp), for
the user's own karaoke library.  No cookies, logins or restriction bypassing.

    entries = list_entries(url, playlist=True)   # [{"url", "title", "uploader"}]
    path, info = download(url, "C:/.../.work/dl_1/video", progress=print)
"""
import re
import shutil
import urllib.parse

# names YouTube channels/titles add around the song name
_NOISE = re.compile(
    r"\s*[\(\[\{](?:[^\)\]\}]*?\b(?:official|video|audio|lyrics?|lyric video|hd|hq|4k|"
    r"remaster(?:ed)?|visuali[sz]er|music video|mv|live|explicit|clean|full song|"
    r"high quality|with lyrics)\b[^\)\]\}]*)[\)\]\}]", re.IGNORECASE)
_TAIL = re.compile(r"\s*(?:\||//|•)\s.*$")
_DASH = re.compile(r"\s+[-\u2013\u2014]\s+|\s*[\u2013\u2014]\s*")


def has_playlist(url):
    q = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
    return "list" in q


def is_playlist_only(url):
    p = urllib.parse.urlparse(url)
    return has_playlist(url) and "v" not in urllib.parse.parse_qs(p.query) \
        and not p.netloc.endswith("youtu.be")


def single_video_url(url):
    """The link without its playlist part (just the one video)."""
    p = urllib.parse.urlparse(url)
    q = [(k, v) for k, v in urllib.parse.parse_qsl(p.query)
         if k not in ("list", "index", "start_radio", "pp")]
    return urllib.parse.urlunparse(p._replace(query=urllib.parse.urlencode(q)))


def artist_title_from_video(title, uploader=""):
    """Best guess at (artist, title) from a video's title, e.g.
    'Oasis - Wonderwall (Official Video)' -> ('Oasis', 'Wonderwall').
    Without a dash the channel name is used as the artist
    ('OasisVEVO' -> 'Oasis', 'Oasis - Topic' -> 'Oasis')."""
    t = (title or "").strip()
    t = _TAIL.sub("", t)
    for _ in range(3):
        t = _NOISE.sub("", t)
    t = re.sub(r"\s*\b(?:official (?:music )?video|official audio|lyric video|lyrics)\s*$",
               "", t, flags=re.IGNORECASE)
    t = t.replace("\u201c", '"').replace("\u201d", '"')
    parts = _DASH.split(t, maxsplit=1)
    if len(parts) == 2 and parts[0].strip() and parts[1].strip():
        artist, song = parts
    else:
        up = re.sub(r"\s*-\s*Topic$", "", uploader or "", flags=re.IGNORECASE)
        up = re.sub(r"(?i)vevo$", "", up).strip()
        artist, song = up, t
    song = song.strip().strip('"\'').strip()
    song = re.sub(r"\s+", " ", song)
    return re.sub(r"\s+", " ", artist).strip(), song


class _QuietLogger:
    """yt-dlp's own messages stay out of the terminal: its errors come back as
    the exception download() turns into a message for the GUI."""
    def debug(self, msg):
        pass

    info = warning = error = debug


# Song Downloads > "Use my YouTube login from": the user's own browser login,
# off unless they turn it on (settings "youtube_cookies"); every YouTube
# request of the app goes through _ydl, also in the worker process
COOKIE_BROWSERS = {"firefox": "Firefox", "edge": "Edge", "chrome": "Chrome"}
COOKIE_SETTING = "youtube_cookies"


def cookie_browser():
    """"firefox" / "edge" / "chrome" when the user chose to use their YouTube
    login from that browser, else ""."""
    from .. import settings
    b = (settings.get(COOKIE_SETTING, "") or "").lower()
    return b if b in COOKIE_BROWSERS else ""


def _ydl(opts=None):
    import yt_dlp
    base = {"quiet": True, "no_warnings": True, "noprogress": True,
            "logger": _QuietLogger(),
            "color": {"stdout": "no_color", "stderr": "no_color"}}
    browser = cookie_browser()
    if browser:
        base["cookiesfrombrowser"] = (browser,)
    base.update(opts or {})
    y = yt_dlp.YoutubeDL(base)
    if browser:
        try:
            y.cookiejar                         # read the login now: a clear error here
        except Exception as e:                  # noqa: BLE001 - said in one line
            raise CookieError(browser, e) from None
    return y


def ytdlp_version():
    try:
        from yt_dlp.version import __version__
        return __version__
    except Exception:
        return "?"


def is_forbidden(err):
    return "403" in str(err) and "forbidden" in str(err).lower()


_ANSI = re.compile(r"\x1b\[[0-9;]*m")


def is_unavailable(text):
    """YouTube won't play the video at all (not 'Requested format is not
    available', which is a format problem)."""
    t = str(text).lower()
    return "video unavailable" in t or "video is not available" in t \
        or "not available in your country" in t


AGE_RESTRICTED = ("This video is age-restricted on YouTube, so it can't be downloaded "
                  "without signing in. Pick another one.")


BOT_CHECK = ("YouTube wants this PC to prove it isn't a bot (too many requests from it in a "
             "short time). Wait an hour or two, then try again; updating yt-dlp can help.")


def bot_check_text():
    """BOT_CHECK, plus what the user can do about it right now."""
    if cookie_browser():
        return (BOT_CHECK[:-len("updating yt-dlp can help.")] + "your "
                f"{COOKIE_BROWSERS[cookie_browser()]} login was used: sign in to YouTube "
                "there again.")
    return BOT_CHECK[:-1] + ", or use your YouTube login from Firefox (Song Downloads)."


def is_cookie_error(text):
    """yt-dlp couldn't read the browser's login (no browser / profile, the
    cookie file locked by the open browser, Chrome/Edge's encryption)."""
    t = str(text).lower()
    return "cookie" in t and any(k in t for k in (
        "could not find", "could not copy", "failed to decrypt", "decrypt", "not found",
        "permission denied", "locked", "unsupported", "could not", "unable to"))


def is_bot_check(text):
    """YouTube's "Sign in to confirm you're not a bot": it throttles this PC's
    address for a while.  Retrying at once only makes it last longer."""
    t = str(text).lower().replace("’", "'")          # YouTube writes you’re
    return any(k in t for k in ("not a bot", "confirm you're not",
                                "isn't a bot"))      # BOT_CHECK, as the worker passes it on


def is_age_restricted(text):
    """YouTube plays the video only to a signed-in adult.  The app never signs
    in to YouTube (no cookies), so such a video can't be downloaded."""
    t = str(text).lower()
    return any(k in t for k in ("confirm your age", "age-restricted", "age restricted",
                                "inappropriate for some users"))


def explain_error(err):
    """A yt-dlp failure as a message that says what to do.  The first line is
    short: the Downloads tab shows it in the song's row."""
    text = _ANSI.sub("", str(err)).strip()
    if text.startswith("ERROR:"):
        text = text[len("ERROR:"):].strip()
    if is_unavailable(text):
        return ("YouTube won't play this video here (unavailable, removed or blocked in "
                "your country) - choose another video for the song\n"
                f"  (yt-dlp said: {text})")
    if is_bot_check(text):
        return BOT_CHECK
    if is_age_restricted(text):
        return AGE_RESTRICTED
    if not is_forbidden(err):
        return f"Download failed: {text}"
    lines = ["YouTube refused the download (HTTP 403 Forbidden) - update yt-dlp and try again",
             f"  yt-dlp {ytdlp_version()} is installed.  YouTube changes often and an "
             "out-of-date yt-dlp is the usual cause.",
             "  Update it: run Install.bat again, or in the app's venv: "
             'pip install -U "yt-dlp[default]"']
    if not shutil.which("deno"):
        lines.append("  yt-dlp also needs Deno to read YouTube's pages: "
                     "winget install DenoLand.Deno  (then restart the app)")
    lines.append("  If it still fails, wait a while or choose another video for the song.")
    lines.append(f"  (yt-dlp said: {text})")
    return "\n".join(lines)


class DownloadFailed(RuntimeError):
    """A download yt-dlp couldn't do; the message says what to do about it
    (no traceback needed: worker.py shows just the message)."""
    expected = True


class BotCheck(DownloadFailed):
    """YouTube is throttling this PC ("confirm you're not a bot"): stop asking
    it for a while (the Downloads queue pauses, searches stop)."""

    def __init__(self, msg=None):
        super().__init__(msg or bot_check_text())


class CookieError(DownloadFailed):
    """The YouTube login couldn't be read from the chosen browser."""

    def __init__(self, browser, err=""):
        name = COOKIE_BROWSERS.get(browser, browser)
        why = (str(err).splitlines() or [""])[0].strip()
        hint = ("Close Firefox and try again" if browser == "firefox" else
                f"{name} keeps its login locked while it runs and encrypts it: close {name}, "
                "or use Firefox instead")
        super().__init__(f"Couldn't read your YouTube login from {name}"
                         + (f" ({why})" if why else "") + f". {hint}, or turn "
                         "\"Use my YouTube login\" off on the Song Downloads tab.")


class AgeRestricted(DownloadFailed):
    """YouTube wants a signed-in adult for this video: another video is needed
    (batch.py tries the next match when the video was picked automatically)."""

    def __init__(self, msg=None):
        if msg is None:
            msg = AGE_RESTRICTED if not cookie_browser() else (
                "This video is age-restricted on YouTube and your "
                f"{COOKIE_BROWSERS[cookie_browser()]} login can't open it either "
                "(is the account's age confirmed?). Pick another one.")
        super().__init__(msg)


def _failed(err):
    """yt-dlp's DownloadError -> DownloadFailed (AgeRestricted for an age check)."""
    if is_bot_check(err):
        return BotCheck()
    if cookie_browser() and is_cookie_error(err):
        return CookieError(cookie_browser(), err)
    if is_age_restricted(err):
        return AgeRestricted()
    return DownloadFailed(explain_error(err))


def list_entries(url, playlist=False):
    """Videos behind a link: [{"url", "title", "uploader", "id"}].  With
    playlist=False only the linked video (its playlist part is ignored)."""
    if not playlist:
        url = single_video_url(url) if not is_playlist_only(url) else url
    with _ydl({"extract_flat": "in_playlist", "skip_download": True,
               "noplaylist": not playlist}) as y:
        info = y.extract_info(url, download=False)
    rows = info.get("entries") if info.get("_type") == "playlist" else [info]
    out = []
    for e in rows or []:
        if not e:
            continue
        vid = e.get("id") or ""
        link = e.get("webpage_url") or e.get("url") or ""
        if vid and not link.startswith("http"):
            link = f"https://www.youtube.com/watch?v={vid}"
        title = e.get("title") or ""
        if title in ("[Private video]", "[Deleted video]"):
            continue
        out.append({"url": link, "id": vid, "title": title,
                    "uploader": e.get("uploader") or e.get("channel") or ""})
    return out


def max_height(url):
    """Tallest picture (pixels) the video offers, from yt-dlp's format list
    (nothing downloaded); 0 when it can't tell.  Raises AgeRestricted for a
    video YouTube shows only to signed-in adults."""
    from yt_dlp.utils import DownloadError
    try:
        with _ydl({"skip_download": True, "noplaylist": True}) as y:
            info = y.extract_info(single_video_url(url), download=False)
    except DownloadError as e:
        raise _failed(e) from None
    hs = [f.get("height") or 0 for f in (info or {}).get("formats") or []
          if (f.get("vcodec") or "none") != "none"]
    return int(max(hs + [(info or {}).get("height") or 0]))


# for watching a candidate with the song's own music: the picture only, small, so
# it arrives in a few seconds (no sound to fetch or convert)
PICTURE_FORMAT = ("bv*[vcodec^=avc1][height<=480]/bv*[ext=mp4][height<=480]/"
                  "bv*[height<=480]/b[height<=480]/b")


# H.264 in mp4 up to 1080p plays everywhere (and in OpenCV); else the best there is
FORMAT = ("bv*[vcodec^=avc1][height<=1080]+ba/"
          "bv*[ext=mp4][height<=1080]+ba/"
          "b[ext=mp4]/bv*+ba/b")


# for watching in the app (Music Search > Watch): smaller, still H.264
WATCH_FORMAT = ("bv*[vcodec^=avc1][height<=720]+ba/"
                "b[ext=mp4][height<=720]/bv*[height<=720]+ba/b")


def download(url, stem, progress=lambda msg: None, ffmpeg=None, fmt=FORMAT):
    """Download one video to '<stem>.<ext>' (merged to mp4 when possible).
    -> (path, info).  info["vcodec"] tells whether it is H.264."""
    last = {"pct": -10}

    def hook(d):
        if d.get("status") == "downloading":
            total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
            if total:
                pct = int(100 * d.get("downloaded_bytes", 0) / total)
                if pct >= last["pct"] + 5:
                    last["pct"] = pct
                    progress(f"Downloading {pct}%")
        elif d.get("status") == "finished":
            last["pct"] = -10

    opts = {"format": fmt, "merge_output_format": "mp4", "noplaylist": True,
            "outtmpl": stem + ".%(ext)s", "progress_hooks": [hook],
            "retries": 3, "fragment_retries": 3, "overwrites": True}
    if ffmpeg:
        opts["ffmpeg_location"] = ffmpeg
    from yt_dlp.utils import DownloadError
    for attempt in (1, 2):
        try:
            with _ydl(opts) as y:
                info = y.extract_info(single_video_url(url), download=True)
                path = info.get("filepath") or \
                    (info.get("requested_downloads") or [{}])[0].get("filepath")
                if not path:
                    path = y.prepare_filename(info)
            break
        except DownloadError as e:
            if attempt == 1 and is_forbidden(e):
                # a stale player cache is a common cause: clear it, try once more
                progress("YouTube refused the download (403) - retrying")
                try:
                    with _ydl() as y:
                        y.cache.remove()
                except Exception:
                    pass
                continue
            raise _failed(e) from None
    vcodec = info.get("vcodec") or ""
    for f in info.get("requested_formats") or []:
        if f.get("vcodec") not in (None, "none"):
            vcodec = f["vcodec"]
    info["vcodec"] = vcodec
    return path, info
