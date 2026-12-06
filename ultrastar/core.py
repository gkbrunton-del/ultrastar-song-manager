"""Shared constants and data classes (no heavy imports)."""
import os
from dataclasses import dataclass, field


SR = 16000          # analysis sample rate
HOP = 160           # 10 ms pitch frames
HOP_S = HOP / SR
BEAT_NUM = 15.0     # UltraStar: seconds per beat = 15 / BPM  (NOT 60 / BPM)
PITCH_BASE = 48     # UltraStar tone 0 = MIDI 48 (verified against reference songs)
# ROOT: the repository folder that holds this package (e.g. C:\\dev\\ultrastar_song_manager)
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# song library: "UltraStar Songs" in the repo folder, else next to it
# (C:\dev\UltraStar Songs beside C:\dev\ultrastar_song_manager)
_SONGS = [os.path.join(ROOT, "UltraStar Songs"),
          os.path.join(os.path.dirname(ROOT), "UltraStar Songs")]
DEFAULT_OUT = next((p for p in _SONGS if os.path.isdir(p)), _SONGS[1])


@dataclass
class Word:
    text: str
    start: float = 0.0
    end: float = 0.0
    line: float = -1
    seg_end: bool = False
    prob: float = 1.0
    extra: bool = False     # sung but not in the lyrics (Whisper heard it)
    fill: bool = False      # added for wordless singing (fill.py), not heard as words
    guessed: bool = False   # lyric word Whisper didn't hear: align_lyrics placed it


@dataclass
class Note:
    t0: float
    t1: float
    pitch: object      # int or None
    text: str
    line: float
    kind: str = ":"
    b0: int = 0
    b1: int = 0
    pf: object = None   # un-rounded pitch (for key snapping)
    adlib: bool = False  # from a word Whisper heard that the lyrics don't have
    singer: int = 0      # duets: 1 or 2 (0 = solo chart)


@dataclass
class Options:
    mp3: str
    out_dir: str = DEFAULT_OUT
    out_folder: str = ""         # a song already in the library: its folder, so the
                                 # chart is replaced there (not a new "Artist - Title")
    chart_name: str = ""         # ...and its chart's name without .txt ("" = the folder's)
    lyrics: str = ""
    title: str = ""
    artist: str = ""
    language: str = "en"
    model: str = "medium"
    use_demucs: bool = True
    golden: bool = True
    golden_fraction: float = 0.07  # share of sung beats made golden (~13% of points)
    max_line_words: int = 8        # split longer lyric lines
    split_semitones: float = 2.0   # fine notes: a "~" pitch step only when it is more
                                   # than this many semitones from the note before
    min_step_s: float = 0.15       # fine notes: pitch steps shorter than this join a neighbour
    keep_backing: bool = False     # keep "(backing vocals)" from the lyrics
    octave_shift: int = 0
    bpm: float = 0.0           # 0 = auto
    fetch_lyrics: bool = True  # look up lyrics online if no lyrics file given
    include_extras: bool = True  # keep sung words missing from the lyrics (ad-libs)
    freestyle_adlibs: bool = True  # words not in the lyrics -> freestyle (not scored)
    use_synced: bool = True      # use time-synced (LRC) lyrics when available
    snap_key: bool = True        # snap notes to the detected musical key
    force_align: bool = True     # re-time lyric words with wav2vec2 forced
                                 # alignment (needs torchaudio + vocal isolation)
    relisten: bool = True        # transcribe again the sung stretches Whisper
                                 # skipped (needs vocal isolation)
    fine_notes: bool = True      # split held syllables into pitch steps, start
                                 # notes at the consonant, hold line ends
    learn_edits: bool = True     # use what Chart Editor edits taught (learn.py)
    duet: bool = False           # split the lines between two singers by voice
                                 # (chart.assign_singers); solo if they don't separate
    fill_text: str = "nah"       # wordless singing: used when Whisper heard no
                                 # "ooh"/"la"/"yeah" there ("" = don't fill)
    extra: dict = field(default_factory=dict)


LANGS = {"en": "English", "de": "German", "es": "Spanish", "fr": "French",
         "it": "Italian", "pt": "Portuguese", "nl": "Dutch", "pl": "Polish",
         "sv": "Swedish", "ja": "Japanese", "ko": "Korean"}
