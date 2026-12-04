"""Command line entry point (no arguments -> GUI)."""
import argparse
import sys

from .core import DEFAULT_OUT, Options
from .gui import run_gui
from .pipeline import generate
from .preview import show_preview


def main():
    if len(sys.argv) == 1:
        return run_gui()
    ap = argparse.ArgumentParser(description="UltraStar Song Manager: generate UltraStar txt from an MP3")
    ap.add_argument("mp3", nargs="?")
    ap.add_argument("--lyrics", default="", help="plain text or .lrc (time-synced) lyrics")
    ap.add_argument("--out", default=DEFAULT_OUT,
                    help=f"output folder (default: {DEFAULT_OUT})")
    ap.add_argument("--golden-fraction", type=float, default=0.07,
                    help="share of sung beats marked golden (default 0.07, about 13%% of points)")
    ap.add_argument("--max-line-words", type=int, default=8,
                    help="split lyric lines longer than this (default 8)")
    ap.add_argument("--split-semitones", type=float, default=2.0,
                    help="fine notes: split a held syllable with a ~ step only when the pitch "
                         "changes by more than this many semitones (default 2)")
    ap.add_argument("--min-step", type=float, default=0.15,
                    help="fine notes: pitch steps shorter than this many seconds join "
                         "the note before (default 0.15)")
    ap.add_argument("--keep-backing", action="store_true",
                    help="keep (backing vocals) in brackets from the lyrics; "
                         "by default they are left out, as in hand-made charts")
    ap.add_argument("--title", default="")
    ap.add_argument("--artist", default="")
    ap.add_argument("--language", default="en")
    ap.add_argument("--model", default="medium")
    ap.add_argument("--no-demucs", action="store_true")
    ap.add_argument("--no-golden", action="store_true")
    ap.add_argument("--no-freestyle-adlibs", action="store_true",
                    help="keep words not in the lyrics (ad-libs) as normal notes (default: freestyle, not scored)")
    ap.add_argument("--coarse-notes", action="store_true",
                    help="old note shapes: one pitch per syllable under 0.9 s, no "
                         "earlier starts or longer line ends")
    ap.add_argument("--no-extras", action="store_true",
                    help="drop sung words that are not in the lyrics (ad-libs)")
    ap.add_argument("--no-fetch-lyrics", action="store_true",
                    help="don't look up lyrics online when --lyrics isn't given")
    ap.add_argument("--no-synced", action="store_true",
                    help="ignore LRC timestamps (from --lyrics or LRCLIB); use plain lyrics")
    ap.add_argument("--no-snap", action="store_true",
                    help="don't snap out-of-key notes to the detected scale")
    ap.add_argument("--fill-text", default="nah",
                    help="last-resort word for wordless singing: the syllable is normally "
                         "taken from what Whisper hears there or the lyrics' 'na na'/'ooh' "
                         "lines (default nah)")
    ap.add_argument("--no-relisten", action="store_true",
                    help="don't transcribe again the sung stretches Whisper skipped")
    ap.add_argument("--no-force-align", action="store_true",
                    help="keep Whisper's word times (skip the wav2vec2 forced alignment)")
    ap.add_argument("--duet", action="store_true",
                    help="two singers: split the lines between them by voice (P1/P2)")
    ap.add_argument("--no-learn", action="store_true",
                    help="don't use what edits in the UltraStar File Editor taught")
    ap.add_argument("--no-fill", action="store_true",
                    help="don't fill wordless sung passages (needs vocal isolation anyway)")
    ap.add_argument("--preview", "--edit", dest="preview", metavar="FILE", nargs="?",
                    const=True, default=None,
                    help="open FILE (an UltraStar .txt) in the UltraStar File Editor; with an "
                         "mp3 and no FILE, open the generated chart")
    ap.add_argument("--ref", metavar="FILE", default=None,
                    help="reference chart to overlay in the preview (e.g. a 'Good' chart)")
    ap.add_argument("--feedback", metavar="LIBRARY", nargs="?", const="", default=None,
                    help="report what was fixed by hand in generated charts across the "
                         "library (default: the remembered library) into feedback/latest.md")
    ap.add_argument("--octave", type=int, default=0)
    ap.add_argument("--bpm", type=float, default=0.0, help="UltraStar BPM; one beat = 15/BPM seconds")
    a = ap.parse_args()
    if a.feedback is not None:
        from . import feedback
        if a.mp3:
            ap.error("--feedback scans the library; don't give an mp3 with it")
        return feedback.main([a.feedback] if a.feedback else [])
    if isinstance(a.preview, str):
        if a.mp3:
            ap.error("--preview FILE previews an existing chart; to preview a new one "
                     "put --preview (no FILE) after the mp3")
        return show_preview(a.preview, a.ref)
    if not a.mp3:
        ap.error("an mp3 is required (or use --preview FILE)")
    txt = generate(Options(mp3=a.mp3, out_dir=a.out, lyrics=a.lyrics, title=a.title,
                     artist=a.artist, language=a.language, model=a.model,
                     use_demucs=not a.no_demucs, golden=not a.no_golden,
                     octave_shift=a.octave, bpm=a.bpm,
                     fetch_lyrics=not a.no_fetch_lyrics,
                     include_extras=not a.no_extras,
                     freestyle_adlibs=not a.no_freestyle_adlibs,
                     fine_notes=not a.coarse_notes,
                     use_synced=not a.no_synced, snap_key=not a.no_snap,
                     golden_fraction=a.golden_fraction, max_line_words=a.max_line_words,
                     split_semitones=a.split_semitones, min_step_s=a.min_step,
                     keep_backing=a.keep_backing,
                     force_align=not a.no_force_align, relisten=not a.no_relisten,
                     learn_edits=not a.no_learn, duet=a.duet,
                     fill_text="" if a.no_fill else a.fill_text))
    if a.preview:
        show_preview(txt, a.ref)
