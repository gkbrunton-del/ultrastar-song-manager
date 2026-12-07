"""Song Preview: a karaoke-style, view-only player for a finished chart.

Plays the song folder's (silent) video in sync with the mp3, with the
current line's note bars filling in as they are sung and the current and
next lyric lines at the bottom.

Needs pygame for sound; video needs opencv-python and pillow (without them
the cover picture, or a plain background, is shown instead)."""
import os
import time

from .chartdoc import ChartDoc

VIDEO_EXTS = (".mp4", ".avi", ".mpg", ".mpeg", ".mkv", ".mov", ".wmv", ".webm", ".m4v",
              ".flv", ".divx", ".vob", ".ts")
IMAGE_EXTS = (".jpg", ".jpeg", ".png", ".bmp", ".webp")


# ---------------------------------------------------------- pure helpers ---
def _tag_file(folder, value):
    if value:
        p = os.path.join(folder, value)
        if os.path.isfile(p):
            return p
    return None


def find_media(chart, header_value, exts, prefer=""):
    """A file named by a header tag (#VIDEO, #COVER), else one in the chart's
    folder with a matching extension, preferring the chart's own name."""
    folder = os.path.dirname(os.path.abspath(chart))
    p = _tag_file(folder, header_value)
    if p:
        return p
    stem = os.path.splitext(os.path.basename(chart))[0].lower()
    try:
        files = sorted(f for f in os.listdir(folder)
                       if f.lower().endswith(exts) and os.path.isfile(os.path.join(folder, f)))
    except OSError:
        return None
    if not files:
        return None
    for key in (stem, prefer):
        for f in files:
            if key and os.path.splitext(f)[0].lower() == key:
                return os.path.join(folder, f)
    return os.path.join(folder, files[0])


def song_lines(doc):
    """-> [[{kind, start, end, pitch, text, singer}, ...], ...] one list per
    lyric line, in time order (a duet's two singers' lines interleaved)."""
    lines = []
    for s in doc.singers():
        cur = None
        for i, n in enumerate(doc.notes):
            if n.get("singer", 0) != s:
                continue
            note = dict(kind=n["kind"], pitch=n["pitch"], text=n["text"], singer=s,
                        start=doc.to_sec(n["beat"]), end=doc.to_sec(n["beat"] + n["length"]))
            if cur is None or doc.break_beat(i) is not None:
                cur = []
                lines.append(cur)
            cur.append(note)
    lines.sort(key=lambda ln: ln[0]["start"])
    return lines


def line_at(lines, t):
    """Index of the line to show at t: the one being sung, else the next one
    (after the last line: the last one)."""
    for i, ln in enumerate(lines):
        if t < ln[-1]["end"] + 0.15:
            return i
    return len(lines) - 1 if lines else -1


def sung_fraction(note, t):
    if t <= note["start"]:
        return 0.0
    if t >= note["end"]:
        return 1.0
    return (t - note["start"]) / max(note["end"] - note["start"], 1e-6)


def layout_bars(line, x0, x1, y0, y1, min_span=6):
    """Bars for one line: time across [x0, x1], pitch up/down inside [y0, y1]
    (centred, at most one bar height per semitone).
    -> [(bx0, by0, bx1, by1, note)]"""
    t0, t1 = line[0]["start"], line[-1]["end"]
    span = max(t1 - t0, 1e-6)
    lo, hi = min(n["pitch"] for n in line), max(n["pitch"] for n in line)
    rows = max(hi - lo, min_span) + 1
    h = y1 - y0
    bar_h = max(6.0, min(h / rows * 1.6, h * 0.11))
    step = (h - bar_h) / max(rows - 1, 1)
    mid_pitch = (hi + lo) / 2
    yc = (y0 + y1) / 2
    out = []
    for n in line:
        y = yc - (n["pitch"] - mid_pitch) * step
        bx0 = x0 + (n["start"] - t0) / span * (x1 - x0)
        bx1 = max(x0 + (n["end"] - t0) / span * (x1 - x0), bx0 + bar_h)
        out.append((bx0, y - bar_h / 2, bx1 - 2, y + bar_h / 2, n))
    return out


def lyric_parts(line, t):
    """Syllables of a line with how far each is sung: [(text, state, free)]
    where state is 'done', 'now' or 'todo' and free is True for a freestyle
    ('F') note, which is drawn in italics. Held '~' notes add no text."""
    parts = []
    for n in line:
        txt = n["text"]
        if txt.strip() in ("~", "-"):
            continue
        st = "done" if t >= n["end"] else "now" if t >= n["start"] else "todo"
        parts.append((txt, st, n.get("kind") == "F"))
    if parts:
        parts[0] = (parts[0][0].lstrip(),) + parts[0][1:]
    return parts


def video_time(t, videogap):
    """UltraStar: the video runs #VIDEOGAP seconds ahead of the song."""
    return t + videogap


def fmt_clock(t):
    t = max(0, int(t))
    return f"{t // 60}:{t % 60:02d}"


def rounded(cv, x0, y0, x1, y1, r=None, **kw):
    """Pill-shaped bar on a Tk canvas."""
    r = min(r if r is not None else (y1 - y0) / 2, (x1 - x0) / 2)
    pts = [x0 + r, y0, x1 - r, y0, x1, y0, x1, y0 + r, x1, y1 - r, x1, y1, x1 - r, y1,
           x0 + r, y1, x0, y1, x0, y1 - r, x0, y0 + r, x0, y0]
    return cv.create_polygon(pts, smooth=True, **kw)


# ------------------------------------------------------------- video ---
class VideoSource:
    """Frames of a video file at a requested time (OpenCV). Reads ahead
    frame by frame while playing and only seeks on a jump."""

    def __init__(self, path):
        # ffmpeg inside OpenCV prints harmless decoder notes for many YouTube
        # H.264 files ("[h264 @ ...] mmco: unref short failure"); keep the
        # console quiet (read once, when OpenCV's video backend starts)
        os.environ.setdefault("OPENCV_FFMPEG_LOGLEVEL", "-8")      # AV_LOG_QUIET
        os.environ.setdefault("OPENCV_LOG_LEVEL", "ERROR")
        import cv2
        self.cv2 = cv2
        self.cap = cv2.VideoCapture(path)
        if not self.cap.isOpened():
            raise OSError("can't open video " + os.path.basename(path))
        self.fps = self.cap.get(cv2.CAP_PROP_FPS) or 25.0
        n = self.cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0
        self.length = n / self.fps if n > 0 else None
        self.pos = -1.0          # time of the frame in self.frame
        self.frame = None

    def at(self, t):
        """BGR frame showing at t seconds (None before the video starts)."""
        if t < 0 or (self.length and t > self.length + 1):
            return None
        dt = 1.0 / self.fps
        if self.frame is None or t < self.pos - dt or t > self.pos + 2.0:
            self.cap.set(self.cv2.CAP_PROP_POS_MSEC, max(0.0, t * 1000.0))
            ok, f = self.cap.read()
            if not ok:
                return self.frame
            self.frame = f
            self.pos = self.cap.get(self.cv2.CAP_PROP_POS_MSEC) / 1000.0 - dt
            return self.frame
        stepped = False
        while self.pos + dt <= t:
            if not self.cap.grab():
                break
            self.pos += dt
            stepped = True
        if stepped:
            ok, f = self.cap.retrieve()
            if ok:
                self.frame = f
        return self.frame

    def close(self):
        self.cap.release()


class VideoReader:
    """A VideoSource decoding on a thread of its own, so a slow drive never
    holds up the 30 ms Tk tick: at(t) asks for the frame at t and returns at
    once with the newest frame decoded so far (`pos` is its time)."""

    def __init__(self, path, source=VideoSource):
        import threading
        self.src = source(path)
        self.fps, self.length = self.src.fps, self.src.length
        self.frame, self.pos = None, -1.0
        self._want, self._stop = None, False
        self._cv = threading.Condition()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def at(self, t):
        if t < 0 or (self.length and t > self.length + 1):
            return None
        with self._cv:
            self._want = t
            self._cv.notify()
        return self.frame

    def _run(self):
        while True:
            with self._cv:
                while not self._stop and self._want is None:
                    self._cv.wait()
                if self._stop:
                    break
                t, self._want = self._want, None
            try:
                f = self.src.at(t)
            except Exception:                  # noqa: BLE001 - a bad frame: keep the last
                continue
            if f is not None:
                self.frame, self.pos = f, self.src.pos
        self.src.close()

    def close(self):
        with self._cv:
            self._stop = True
            self._cv.notify()


# ------------------------------------------------------------ window ---
class SongPreview:
    TICK_MS = 30
    BAR_FILL, BAR_GOLD = "#5ad1ff", "#ffd54a"
    BAR_EMPTY, BAR_EDGE = "#1d3550", "#8fdcff"
    SUNG, NOW, TODO, NEXT = "#5ad1ff", "#ffffff", "#ffffff", "#a8a8b8"

    def __init__(self, master, path, video=None, label=""):
        """video: another video file to show with the song's music and notes
        (Replace Video / Better Video(s) > Watch, videoplayer.fetch_picture):
        its offset starts at 0 and [ ] nudge it.  label names it in the title."""
        import tkinter as tk
        self.tk = tk
        self.path = path
        self.trying = video is not None
        self.doc = ChartDoc(path)
        self.lines = song_lines(self.doc)
        if not self.lines:
            raise ValueError("no notes found in " + path)
        folder = os.path.dirname(os.path.abspath(path))
        try:
            self.videogap = float((self.doc.tag("VIDEOGAP") or "0").replace(",", "."))
        except ValueError:
            self.videogap = 0.0
        self.mp3 = _tag_file(folder, self.doc.tag("MP3") or self.doc.tag("AUDIO"))
        self.video_path = video or find_media(path, self.doc.tag("VIDEO"), VIDEO_EXTS)
        if self.trying:
            self.videogap = 0.0            # an unknown video: lined up by hand ([ ])
        self.cover_path = find_media(path, self.doc.tag("COVER") or self.doc.tag("BACKGROUND"),
                                     IMAGE_EXTS)
        self.end = self.lines[-1][-1]["end"] + 3.0
        self.base, self.playing, self.started, self.alive = 0.0, False, False, True
        self.clock0 = None                    # silent clock when there's no audio
        self.pg, self.video, self.still, self.messages = None, None, None, []
        self._photo, self._frame_key, self._size = None, None, (0, 0)
        self._drawn = None                    # what the last draw showed (see tick)
        self._init_audio()
        self._init_video()

        self.win = tk.Toplevel(master) if master is not None else tk.Tk()
        title = self.doc.tag("ARTIST") + " - " + self.doc.tag("TITLE")
        self.win.title("Preview Song - " + title.strip(" -")
                       + (f"  with  {label}" if label else ""))
        self.win.geometry("1280x760")
        self.win.configure(bg="black")
        self.cv = tk.Canvas(self.win, bg="black", highlightthickness=0)
        self.cv.pack(fill="both", expand=True)
        self.bg_item = self.cv.create_image(0, 0, anchor="nw")
        from tkinter import font as tkfont
        fam = "Segoe UI" if os.name == "nt" else "TkDefaultFont"
        self.f_now = tkfont.Font(family=fam, size=28)
        self.f_next = tkfont.Font(family=fam, size=24)
        self.f_small = tkfont.Font(family=fam, size=11)
        w = self.win
        w.bind("<space>", lambda e: self.toggle())
        w.bind("<Left>", lambda e: self.seek(self.position() - 5))
        w.bind("<Right>", lambda e: self.seek(self.position() + 5))
        w.bind("<Home>", lambda e: self.seek(0))
        w.bind("<Escape>", lambda e: self.close())
        w.bind("<F11>", lambda e: self.fullscreen())
        if self.trying:                       # line the video up with the music
            for key, step in (("<bracketleft>", -0.1), ("<bracketright>", 0.1),
                              ("<braceleft>", -1.0), ("<braceright>", 1.0)):
                w.bind(key, lambda e, s=step: self.nudge(s))
        self.cv.bind("<Double-Button-1>", lambda e: self.fullscreen())
        self.cv.bind("<Button-1>", self._click)
        w.bind("<Destroy>", self._destroyed)
        w.protocol("WM_DELETE_WINDOW", self.close)
        w.focus_set()
        w.after(150, self.toggle)             # start playing once the window is up
        self.tick()

    # ---- media ---------------------------------------------------------
    def _init_audio(self):
        if not self.mp3:
            self.messages.append("no audio file - silent preview")
            return
        try:
            import pygame
            pygame.mixer.init()
            pygame.mixer.music.load(self.mp3)
            self.pg = pygame
        except ImportError:
            self.messages.append("for sound:  pip install pygame")
        except Exception as e:
            self.messages.append(f"audio unavailable: {e}")

    def _init_video(self):
        if self.video_path:
            try:
                from PIL import ImageTk  # noqa: F401  (frames are shown through Pillow)
                self.video = VideoReader(self.video_path)
                return
            except ImportError:
                self.messages.append("for video:  pip install opencv-python pillow")
            except Exception as e:
                self.messages.append(f"video unavailable: {e}")
        if self.cover_path:
            try:
                from PIL import Image
                self.still = Image.open(self.cover_path).convert("RGB")
            except Exception:
                self.still = None

    def nudge(self, step):
        """Move the tried video against the music (like #VIDEOGAP)."""
        self.videogap = round(self.videogap + step, 2)
        self._frame_key = None

    def video_note(self):
        """The offset line while another video is being tried."""
        if self.trying:
            return (f"video offset {self.videogap:+.1f} s   ([ ] move it 0.1 s, "
                    "Shift+[ ] 1 s)")
        return ""

    # ---- clock (same idea as the Chart Editor) --------------------------
    def position(self):
        if self.pg and self.started:
            p = self.pg.mixer.music.get_pos()
            if p >= 0:
                return self.base + p / 1000.0
            if self.playing:
                self.playing, self.started, self.base = False, False, self.end
            return self.base
        if self.pg is None and self.playing and self.clock0 is not None:
            return self.base + time.monotonic() - self.clock0
        return self.base

    def _play_from(self, t):
        try:
            self.pg.mixer.music.play(start=t)
            self.base = t
        except self.pg.error:
            self.pg.mixer.music.play()
            self.base = 0.0

    def toggle(self):
        if not self.alive:
            return
        if self.pg is None:                    # silent clock
            if self.playing:
                self.base, self.playing = self.position(), False
            else:
                if self.base >= self.end:
                    self.base = 0.0
                self.clock0, self.playing = time.monotonic(), True
            return
        m = self.pg.mixer.music
        if not self.started:
            if self.base >= self.end - 0.5:
                self.base = 0.0
            self._play_from(self.base)
            self.started, self.playing = True, True
        elif self.playing:
            m.pause()
            self.playing = False
        else:
            m.unpause()
            self.playing = True

    def seek(self, t):
        t = max(0.0, min(t, self.end))
        self.base = t
        if self.pg:
            self._play_from(t)
            self.started = True
            if not self.playing:
                self.pg.mixer.music.pause()
        else:
            self.clock0 = time.monotonic()

    def fullscreen(self):
        on = not bool(self.win.attributes("-fullscreen"))
        self.win.attributes("-fullscreen", on)

    def _click(self, e):
        H, W = self.cv.winfo_height(), self.cv.winfo_width()
        if e.y >= H - self.bar_zone(H):                       # progress bar
            x0, x1 = W * 0.04, W * 0.90
            self.seek((e.x - x0) / (x1 - x0) * self.end)
        else:
            self.toggle()

    # ---- drawing -------------------------------------------------------
    @staticmethod
    def bar_zone(H):
        return max(18, int(H * 0.035))

    def band_top(self, H):
        return int(H * 0.80)

    def background(self, t, W, H):
        """Video frame (or cover) letterboxed to W x H with the lyric band
        darkened, as a Tk photo; reused while nothing changed."""
        frame, key = None, None
        if self.video is not None:
            frame = self.video.at(video_time(t, self.videogap))
            key = ("v", self.video.pos if frame is not None else None, W, H)
        elif self.still is not None:
            key = ("s", W, H)
        if key is None or key == self._frame_key:
            return
        self._frame_key = key
        try:
            from PIL import Image, ImageTk
            import numpy as np
        except ImportError:
            return
        if frame is not None:
            img = Image.fromarray(frame[:, :, ::-1])          # BGR -> RGB
        elif self.still is not None and self.video is None:
            img = self.still
        else:
            img = Image.new("RGB", (16, 9))
        iw, ih = img.size
        s = min(W / iw, H / ih)
        nw, nh = max(1, int(iw * s)), max(1, int(ih * s))
        canvas = np.zeros((H, W, 3), dtype=np.uint8)
        x, y = (W - nw) // 2, (H - nh) // 2
        canvas[y:y + nh, x:x + nw] = np.asarray(img.resize((nw, nh), Image.BILINEAR))
        top = self.band_top(H)
        canvas[top:] = (canvas[top:] * 0.25 + 8).astype(np.uint8)   # dark lyric band
        canvas[top:top + 2] = (110, 40, 130)
        pic = Image.fromarray(canvas)
        if self._photo is not None and (self._photo.width(), self._photo.height()) == (W, H):
            self._photo.paste(pic)                # same size: reuse the Tk image
        else:
            self._photo = ImageTk.PhotoImage(pic)
            self.cv.itemconfigure(self.bg_item, image=self._photo)

    def draw(self, t):
        cv = self.cv
        W, H = max(cv.winfo_width(), 200), max(cv.winfo_height(), 150)
        if (W, H) != self._size:
            self._size = (W, H)
            self.f_now.configure(size=-max(16, int(H * 0.05)))
            self.f_next.configure(size=-max(13, int(H * 0.042)))
            if self._photo is None or self.video is None:
                self._frame_key = None
        self.background(t, W, H)
        cv.delete("ov")
        if self._photo is None:                    # no Pillow: plain band
            top = self.band_top(H)
            cv.create_rectangle(0, top, W, H, fill="#0b0b12", outline="#6e2882",
                                tags="ov")
        i = line_at(self.lines, t)
        line = self.lines[i]
        ahead = line[0]["start"] - t
        if ahead < 4.0 or i > 0:                   # bars appear ~4 s before the song
            for x0, y0, x1, y1, n in layout_bars(line, W * 0.05, W * 0.95,
                                                 H * 0.47, H * 0.76):
                gold = n["kind"] in "*G"
                free = n["kind"] in "FR"
                rounded(cv, x0, y0, x1, y1, fill="" if free else self.BAR_EMPTY,
                        outline=self.BAR_GOLD if gold else self.BAR_EDGE, width=2,
                        dash=(4, 3) if free else None, tags="ov")
                f = sung_fraction(n, t)
                if f > 0 and not free:
                    xe = x0 + (x1 - x0) * f
                    if xe - x0 >= 2:
                        rounded(cv, x0, y0, xe, y1, fill=self.BAR_GOLD if gold else
                                self.BAR_FILL, outline="", tags="ov")
        top = self.band_top(H)
        band = H - top - self.bar_zone(H)
        self.draw_lyrics(lyric_parts(line, t), W / 2, top + band * 0.30, self.f_now,
                         {"done": self.SUNG, "now": self.SUNG, "todo": self.TODO})
        if i + 1 < len(self.lines):
            self.draw_lyrics(lyric_parts(self.lines[i + 1], -1), W / 2, top + band * 0.74,
                             self.f_next, {"todo": self.NEXT})
        gap_before = line[0]["start"] - (self.lines[i - 1][-1]["end"] if i else 0.0)
        if ahead > 1.5 and gap_before > 6:
            cv.create_text(W / 2, H * 0.40, text=f"{ahead:.0f}", fill="#ffffff",
                           font=self.f_now, tags="ov")        # countdown in long gaps
        self.draw_progress(t, W, H)
        status = "" if self.playing else "Paused  -  Space plays"
        msg = "   ".join([status] + self.messages + [self.video_note()]).strip()
        if msg:
            cv.create_text(12, 10, anchor="nw", text=msg, fill="#e0e0e0",
                           font=self.f_small, tags="ov")

    def italic(self, font):
        """The italic twin of a font, for freestyle syllables (made once)."""
        if not hasattr(self, "_italics"):
            self._italics = {}
        key = str(font)
        if key not in self._italics:
            from tkinter import font as tkfont
            self._italics[key] = tkfont.Font(**{**font.actual(), "slant": "italic"})
        return self._italics[key]

    def draw_lyrics(self, parts, cx, cy, font, colours):
        if not parts:
            return
        fonts = [self.italic(font) if free else font for _t, _s, free in parts]
        widths = [f.measure(p[0]) for p, f in zip(parts, fonts)]
        x = cx - sum(widths) / 2
        for (txt, st, _free), f, w in zip(parts, fonts, widths):
            self.cv.create_text(x, cy, anchor="w", text=txt, font=f,
                                fill=colours.get(st, colours.get("todo")), tags="ov")
            x += w

    def draw_progress(self, t, W, H):
        z = self.bar_zone(H)
        y = H - z / 2
        x0, x1 = W * 0.075, W * 0.90
        cv = self.cv
        cv.create_text(W * 0.015, y, anchor="w", text=fmt_clock(t),      # time so far
                       fill="#e0e0e0", font=self.f_small, tags="ov")
        cv.create_rectangle(x0, y - 3, x1, y + 3, fill="#3a3a48", outline="", tags="ov")
        for ln in self.lines:                       # where the singing is
            a = x0 + ln[0]["start"] / self.end * (x1 - x0)
            b = x0 + ln[-1]["end"] / self.end * (x1 - x0)
            cv.create_rectangle(a, y - 3, max(b, a + 1), y + 3, fill="#2f7fd8", outline="",
                                tags="ov")
        xp = x0 + min(t / self.end, 1.0) * (x1 - x0)
        cv.create_rectangle(x0, y - 1, xp, y + 1, fill="#ffffff", outline="", tags="ov")
        cv.create_rectangle(xp - 2, y - 6, xp + 2, y + 6, fill="#ffffff", outline="",
                            tags="ov")
        cv.create_text(W * 0.985, y, anchor="e", text="-" + fmt_clock(self.end - t),
                       fill="#e0e0e0", font=self.f_small, tags="ov")

    def tick(self):
        if not self.alive:
            return
        try:
            t = self.position()
            # paused (or stopped) and nothing else changed: the picture on
            # screen is already right, so don't rebuild it every tick
            key = (t, self.playing, self.cv.winfo_width(), self.cv.winfo_height(),
                   tuple(self.messages), self.video_note(), self.videogap)
            if key != self._drawn:
                self.draw(t)
                self._drawn = key
        except self.tk.TclError:
            return
        self.win.after(self.TICK_MS, self.tick)

    def close(self):
        self.win.destroy()

    def _destroyed(self, e):
        if e.widget is self.win and self.alive:
            self.alive = False
            if self.pg:
                try:
                    self.pg.mixer.music.stop()
                    # SDL keeps the mp3 open until unloaded (Rename, Delete
                    # and Repair of the song would fail on Windows)
                    self.pg.mixer.music.unload()
                except Exception:
                    pass
            if self.video is not None:
                self.video.close()


def watch_with_chart(app, url, chart, label="", report=lambda text: None, fallback=None):
    """Watch a YouTube video as the song would look with it: only its picture
    is fetched (small, videoplayer.fetch_picture: seconds, not a full
    download plus sound conversion), shown under the song's own notes and
    lyrics with the song's own mp3 as the sound.  Fetched off the Tk thread.
    An age-restricted video says so; any other failure falls back to
    fallback() (the old Watch window)."""
    from . import videoplayer
    from .sources import video

    def done(path):
        try:
            SongPreview(app.root, chart, video=path, label=label or url)
            report("")
        except Exception as e:                 # noqa: BLE001 - shown to the user
            report(f"Can't show the song with this video: {e}")

    def failed(err):
        if isinstance(err, video.AgeRestricted) or fallback is None:
            report(str(err).splitlines()[0] if str(err) else "Can't play this video")
        else:
            fallback()
    report("Fetching the video...")
    app.run_bg(lambda r: videoplayer.fetch_picture(url, progress=r), done, failed,
               progress=report)


def show_song_preview(path, master=None):
    w = SongPreview(master, path)
    if master is None:
        w.win.mainloop()
    return w
