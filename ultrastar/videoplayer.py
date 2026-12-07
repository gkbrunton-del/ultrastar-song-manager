"""Watch a YouTube video inside the app (Music Search > Watch), instead of in
a web browser.  The video is fetched with the same yt-dlp download as Song
Downloads (sources/video.download), into a small cache, and played here:
picture through OpenCV + Pillow, sound through pygame, kept in step like
the Song Preview.

Controls: Play/Pause, Stop, -10 s / +10 s, a position slider, volume and
mute, full screen.  Keys: Space, Left/Right, Home, M, F11 / double-click,
Escape.  The last few videos stay cached, so watching again is instant."""
import hashlib
import os
import re
import shutil
import time

KEEP = 6                       # videos kept in the cache


def cache_dir():
    from .sources import webcache
    return os.path.join(webcache.folder(), "watch")


def video_id(url):
    m = re.search(r"(?:v=|youtu\.be/|shorts/)([\w-]{6,})", url or "")
    return m.group(1) if m else hashlib.sha1((url or "").encode()).hexdigest()[:16]


def cached(folder, vid):
    """-> (video, audio) paths already in the cache, or (None, None)."""
    v = os.path.join(folder, vid + ".mp4")
    a = os.path.join(folder, vid + ".mp3")
    return (v, a) if os.path.isfile(v) and os.path.isfile(a) else (None, None)


def prune(folder, keep=KEEP):
    """Keep only the `keep` most recently used videos."""
    try:
        files = [os.path.join(folder, f) for f in os.listdir(folder)]
    except OSError:
        return
    stems = {}
    for f in files:
        stem = os.path.splitext(f)[0]
        stems[stem] = max(stems.get(stem, 0), os.path.getmtime(f))
    for stem in sorted(stems, key=stems.get, reverse=True)[keep:]:
        for f in files:
            if os.path.splitext(f)[0] == stem:
                try:
                    os.remove(f)
                except OSError:
                    pass


def fetch(url, folder=None, progress=lambda t: None):
    """Download (or reuse) a video for watching -> (video path, audio path)."""
    from .sources import audio_extract, video
    folder = folder or cache_dir()
    os.makedirs(folder, exist_ok=True)
    vid = video_id(url)
    v, a = cached(folder, vid)
    if v:
        now = time.time()
        for p in (v, a):
            os.utime(p, (now, now))
        return v, a
    ffmpeg = audio_extract.find_ffmpeg()
    if not ffmpeg:
        raise RuntimeError("ffmpeg not found (winget install Gyan.FFmpeg)")
    tmp = os.path.join(folder, vid + ".part")
    shutil.rmtree(tmp, ignore_errors=True)
    os.makedirs(tmp)
    try:
        path, _info = video.download(url, os.path.join(tmp, "video"), progress=progress,
                                     ffmpeg=ffmpeg, fmt=video.WATCH_FORMAT)
        progress("Preparing the sound")
        audio_extract.extract_mp3(path, os.path.join(tmp, vid + ".mp3"), ffmpeg=ffmpeg)
        shutil.move(os.path.join(tmp, vid + ".mp3"), os.path.join(folder, vid + ".mp3"))
        shutil.move(path, os.path.join(folder, vid + ".mp4"))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    prune(folder)
    return cached(folder, vid)


def fetch_picture(url, folder=None, progress=lambda t: None):
    """Just the picture of a video, small (video.PICTURE_FORMAT, <= 480p, no
    sound): what watching a candidate with the song's own music needs.  Kept
    in the same cache as fetch.  -> the video file."""
    from .sources import audio_extract, video
    folder = folder or cache_dir()
    os.makedirs(folder, exist_ok=True)
    vid = video_id(url) + ".picture"
    hit = next((os.path.join(folder, f) for f in os.listdir(folder)
                if f.startswith(vid + ".") and not f.endswith((".part", ".ytdl"))), None)
    if hit:
        now = time.time()
        os.utime(hit, (now, now))
        return hit
    path, _info = video.download(url, os.path.join(folder, vid), progress=progress,
                                 ffmpeg=audio_extract.find_ffmpeg(), fmt=video.PICTURE_FORMAT)
    prune(folder)
    return path


def fmt(t):
    t = max(0, int(t))
    return f"{t // 60}:{t % 60:02d}"


class VideoWindow:
    """A player window.  Shows download progress first, then plays."""
    TICK_MS = 30

    def __init__(self, app, url, title):
        import tkinter as tk
        from tkinter import ttk

        from . import theme
        self.app, self.url, self.tk = app, url, tk
        self.alive, self.ready, self.playing, self.started = True, False, False, False
        self.base, self.length, self.dragging, self.muted = 0.0, 0.0, False, False
        self.pg, self.video, self._photo, self._key = None, None, None, None
        self.clock0 = None
        self.win = w = tk.Toplevel(app.root)
        w.title(f"Watch - {title}")
        w.geometry("960x620")
        w.minsize(480, 320)
        theme.dark_title_bar(w, theme.mode() == "dark")
        self.cv = tk.Canvas(w, bg="black", highlightthickness=0)
        self.cv.pack(fill="both", expand=True)
        self.img = self.cv.create_image(0, 0, anchor="nw")
        self.msg = self.cv.create_text(20, 20, anchor="nw", fill="#e0e0e0",
                                       text="Downloading the video...", font=("Segoe UI", 12))
        bar = ttk.Frame(w, padding=(8, 6))
        bar.pack(fill="x")
        self.play_btn = ttk.Button(bar, text="Play", width=7, command=self.toggle)
        self.play_btn.pack(side="left")
        ttk.Button(bar, text="Stop", width=6, command=self.stop).pack(side="left", padx=(4, 0))
        ttk.Button(bar, text="-10 s", width=6,
                   command=lambda: self.seek(self.position() - 10)).pack(side="left", padx=(8, 0))
        ttk.Button(bar, text="+10 s", width=6,
                   command=lambda: self.seek(self.position() + 10)).pack(side="left", padx=(4, 0))
        self.time_lbl = ttk.Label(bar, text="0:00 / 0:00", width=12, anchor="center")
        self.time_lbl.pack(side="left", padx=(8, 0))
        self.pos = tk.DoubleVar(value=0)
        self.slider = ttk.Scale(bar, from_=0, to=1, variable=self.pos, orient="horizontal")
        self.slider.pack(side="left", fill="x", expand=True, padx=8)
        self.slider.bind("<ButtonPress-1>", lambda e: setattr(self, "dragging", True))
        self.slider.bind("<ButtonRelease-1>", self._slider_released)
        self.mute_btn = ttk.Button(bar, text="Mute", width=6, command=self.mute)
        self.mute_btn.pack(side="left")
        self.vol = tk.DoubleVar(value=80)
        ttk.Scale(bar, from_=0, to=100, variable=self.vol, orient="horizontal", length=90,
                  command=lambda v: self._volume()).pack(side="left", padx=(6, 8))
        ttk.Button(bar, text="Full Screen", command=self.fullscreen).pack(side="left")
        for b in bar.winfo_children():
            if isinstance(b, ttk.Button):
                b.state(["disabled"])
        self.controls = [b for b in bar.winfo_children() if isinstance(b, ttk.Button)]
        w.bind("<space>", lambda e: self.toggle())
        w.bind("<Left>", lambda e: self.seek(self.position() - 10))
        w.bind("<Right>", lambda e: self.seek(self.position() + 10))
        w.bind("<Home>", lambda e: self.seek(0))
        w.bind("<m>", lambda e: self.mute())
        w.bind("<F11>", lambda e: self.fullscreen())
        w.bind("<Escape>", lambda e: self._escape())
        self.cv.bind("<Double-Button-1>", lambda e: self.fullscreen())
        self.cv.bind("<Button-1>", lambda e: self.toggle())
        w.protocol("WM_DELETE_WINDOW", self.close)
        w.focus_set()
        self.app.run_bg(lambda report: fetch(url, progress=report), self._loaded,
                        self._failed, progress=self._progress)
        self.tick()

    # ---- loading --------------------------------------------------------
    def _progress(self, text):
        if self.alive and not self.ready:
            self.cv.itemconfigure(self.msg, text=text + "...")

    def _failed(self, err):
        if self.alive:
            self.cv.itemconfigure(self.msg, text=f"Couldn't get the video: {err}")

    def _loaded(self, paths):
        if not self.alive:
            return
        vpath, apath = paths
        msgs = []
        try:
            from .player import VideoSource
            self.video = VideoSource(vpath)
            self.length = self.video.length or 0.0
        except Exception as e:                 # noqa: BLE001
            msgs.append(f"no picture: {e}")
        try:
            import pygame

            from .sound import open_music          # this window's own handle (sound.py)
            self.pg = open_music(apath)
            self._volume()
            if not self.length:
                self.length = pygame.mixer.Sound(apath).get_length()
        except Exception as e:                 # noqa: BLE001
            msgs.append(f"no sound: {e}")
        self.ready = True
        self.slider.configure(to=max(self.length, 1))
        for b in self.controls:
            b.state(["!disabled"])
        self.cv.itemconfigure(self.msg, text="   ".join(msgs))
        self.toggle()

    # ---- clock ----------------------------------------------------------
    def position(self):
        if self.pg and self.started:
            p = self.pg.mixer.music.get_pos()
            if p >= 0:
                return self.base + p / 1000.0
            if self.playing:                   # reached the end
                self.playing, self.started, self.base = False, False, 0.0
                self.play_btn.config(text="Play")
            return self.base
        if self.pg is None and self.playing and self.clock0 is not None:
            return self.base + time.monotonic() - self.clock0
        return self.base

    def toggle(self):
        if not self.ready:
            return
        if self.pg is None:
            if self.playing:
                self.base, self.playing = self.position(), False
            else:
                self.clock0, self.playing = time.monotonic(), True
        elif not self.started:
            self._play_from(self.base)
            self.started = self.playing = True
        elif self.playing:
            self.pg.mixer.music.pause()
            self.playing = False
        else:
            self.pg.mixer.music.unpause()
            self.playing = True
        self.play_btn.config(text="Pause" if self.playing else "Play")

    def _play_from(self, t):
        try:
            self.pg.mixer.music.play(start=t)
            self.base = t
        except self.pg.error:
            self.pg.mixer.music.play()
            self.base = 0.0

    def seek(self, t):
        if not self.ready:
            return
        t = max(0.0, min(t, max(self.length - 0.5, 0.0)))
        self.base = t
        if self.pg:
            self._play_from(t)
            self.started = True
            if not self.playing:
                self.pg.mixer.music.pause()
        else:
            self.clock0 = time.monotonic()

    def stop(self):
        if self.pg and self.started:
            self.pg.mixer.music.stop()
        self.started = self.playing = False
        self.base = 0.0
        self.play_btn.config(text="Play")

    def _slider_released(self, _e):
        self.dragging = False
        self.seek(self.pos.get())

    def _volume(self):
        if self.pg:
            self.pg.mixer.music.set_volume(0 if self.muted else self.vol.get() / 100.0)

    def mute(self):
        self.muted = not self.muted
        self.mute_btn.config(text="Unmute" if self.muted else "Mute")
        self._volume()

    def fullscreen(self):
        self.win.attributes("-fullscreen", not bool(self.win.attributes("-fullscreen")))

    def _escape(self):
        if self.win.attributes("-fullscreen"):
            self.win.attributes("-fullscreen", False)
        else:
            self.close()

    # ---- drawing --------------------------------------------------------
    def draw(self, t):
        if self.video is None:
            return
        W, H = max(self.cv.winfo_width(), 50), max(self.cv.winfo_height(), 50)
        frame = self.video.at(t)
        key = (self.video.pos, W, H)
        if frame is None or key == self._key:
            return
        self._key = key
        from PIL import Image, ImageTk
        img = Image.fromarray(frame[:, :, ::-1])
        iw, ih = img.size
        s = min(W / iw, H / ih)
        img = img.resize((max(1, int(iw * s)), max(1, int(ih * s))), Image.BILINEAR)
        self._photo = ImageTk.PhotoImage(img)
        self.cv.coords(self.img, (W - img.size[0]) // 2, (H - img.size[1]) // 2)
        self.cv.itemconfigure(self.img, image=self._photo)

    def tick(self):
        if not self.alive:
            return
        try:
            if self.ready:
                t = self.position()
                self.draw(t)
                if not self.dragging:
                    self.pos.set(t)
                self.time_lbl.config(text=f"{fmt(t)} / {fmt(self.length)}")
            self.win.after(self.TICK_MS, self.tick)
        except self.tk.TclError:
            self.alive = False

    def close(self):
        self.alive = False
        if self.pg:
            try:
                self.pg.mixer.music.stop()
                self.pg.mixer.music.unload()
            except Exception:
                pass
        if self.video is not None:
            self.video.close()
        try:
            self.win.destroy()
        except self.tk.TclError:
            pass


def show_video(app, url, title=""):
    return VideoWindow(app, url, title or url)
