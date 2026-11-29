"""Word-level transcription with faster-whisper (GPU, then CPU fallback)."""
import numpy as np

from .core import Word


def transcribe(y, opts, log, prompt=None):
    from faster_whisper import WhisperModel
    lang = opts.language if opts.language and opts.language != "auto" else None

    def run(device, compute):
        log(f"Loading Whisper model '{opts.model}' on {device} "
            "(downloads on first use)...")
        model = WhisperModel(opts.model, device=device, compute_type=compute)
        log("Transcribing with word timestamps...")
        segs, _info = model.transcribe(
            y.astype(np.float32), language=lang, word_timestamps=True,
            condition_on_previous_text=False, initial_prompt=prompt,
            vad_filter=False, beam_size=5)
        out = []
        for s in segs:   # generator: GPU errors surface here
            ws = s.words or []
            for i, w in enumerate(ws):
                t = w.word.strip()
                if t:
                    out.append(Word(t, w.start, w.end, seg_end=(i == len(ws) - 1),
                                    prob=float(getattr(w, 'probability', 1.0))))
        return out

    try:
        words = run("auto", "auto")
    except Exception as e:
        log(f"  GPU transcription failed ({e}); retrying on CPU...")
        words = run("cpu", "int8")
    log(f"  {len(words)} words transcribed")
    return words
