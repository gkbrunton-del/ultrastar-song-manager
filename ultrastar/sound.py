"""pygame has one music stream and one music volume for the whole app, and
every player window (Chart Editor, Preview Song, Watch) used it directly.
So a window that muted or lowered the volume left every later window
silent, and closing any window unloaded the music for the others (they
then had nothing to play).  Music gives each window its own handle:

    pg = open_music(path)          # drop-in for the pygame module the windows used
    pg.mixer.music.play(start=t); pg.mixer.music.pause(); ...; pg.error

- the window that plays last owns the stream; its file and its own volume
  (1.0 unless it set another) are loaded when it plays, so another window's
  file or volume never carries over;
- a window whose stream was taken while paused resumes where it was
  (get_pos goes on counting from the window's own play);
- closing (unload) only lets go of the stream if this window holds it, and
  then shuts the mixer, so the next window opens the current output device
  (headphones / HDMI switched since).  No Tk."""

class Music:
    owner = None                       # the Music whose file is loaded now

    def __init__(self, path, pygame=None, volume=1.0):
        if pygame is None:
            import pygame
        self.pg, self.path, self.volume = pygame, path, volume
        self._start, self._offset, self._paused = 0.0, 0, None
        self._take()

    # ---- the shared stream ------------------------------------------------
    @property
    def mine(self):
        return Music.owner is self

    def _take(self):
        pg = self.pg
        if not pg.mixer.get_init():
            pg.mixer.init()
        pg.mixer.music.load(self.path)
        pg.mixer.music.set_volume(self.volume)
        Music.owner = self

    # ---- what the windows call (pygame.mixer.music's names) ----------------
    def play(self, start=0.0):
        if not self.mine:
            self._take()
        self.pg.mixer.music.play(start=start)   # pygame.error: can't seek this format
        self._start, self._offset, self._paused = start, 0, None

    def get_pos(self):
        """ms since this window's play() (-1: not playing)."""
        if self.mine:
            p = self.pg.mixer.music.get_pos()
            return p + self._offset if p >= 0 else p
        return self._paused if self._paused is not None else -1

    def pause(self):
        if self.mine:
            self._paused = self.get_pos()
            self.pg.mixer.music.pause()

    def unpause(self):
        if self.mine:
            self.pg.mixer.music.unpause()
            self._paused = None
            return
        if self._paused is None or self._paused < 0:
            return                              # nothing to go on with
        at, done = self._start + self._paused / 1000.0, self._paused
        self._take()
        self.pg.mixer.music.play(start=at)
        self._offset, self._paused = done, None   # get_pos still counts from play()

    def stop(self):
        if self.mine:
            self.pg.mixer.music.stop()
        self._paused = None

    def set_volume(self, v):
        self.volume = v
        if self.mine:
            self.pg.mixer.music.set_volume(v)

    def get_volume(self):
        return self.volume

    def unload(self):
        """The window closes: let go of the file (Windows keeps it open
        otherwise) and of the output device."""
        if not self.mine:
            return
        try:
            self.pg.mixer.music.stop()
            self.pg.mixer.music.unload()
        finally:
            Music.owner = None
            try:
                self.pg.mixer.quit()
            except Exception:
                pass


class _Mixer:
    def __init__(self, music, pygame):
        self.music = music
        self._pg = pygame

    def __getattr__(self, name):                # Sound, get_init...: the real mixer
        return getattr(self._pg.mixer, name)


class _Pygame:
    """Looks like the pygame module to the windows: .mixer.music is this
    window's Music, .error is pygame.error."""

    def __init__(self, music, pygame):
        self.mixer = _Mixer(music, pygame)
        self.error = pygame.error


def open_music(path, pygame=None):
    """-> a pygame stand-in for one window's music file.  Raises ImportError
    without pygame and pygame.error when there's no sound device."""
    if pygame is None:
        import pygame
    return _Pygame(Music(path, pygame), pygame)
