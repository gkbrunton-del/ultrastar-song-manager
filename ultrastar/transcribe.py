"""Word-level transcription with faster-whisper (GPU, then CPU fallback)."""
import numpy as np

from .core import Word


_models = {}        # loaded once per run: the clip pass reuses the main one


def _model(name, device, compute, log):
    from faster_whisper import WhisperModel
    key = (WhisperModel, name, device, compute)   # a stubbed class gets its own
    if key not in _models:
        log(f"Loading Whisper model '{name}' on {device} (downloads on first use)...")
        _models[key] = WhisperModel(name, device=device, compute_type=compute)
    return _models[key]


def transcribe(y, opts, log, prompt=None, quiet=False):
    lang = opts.language if opts.language and opts.language != "auto" else None
    if quiet:
        log = lambda m: None          # noqa: E731

    def run(device, compute):
        model = _model(opts.model, device, compute, log)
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
        _models.pop(next((k for k in _models if k[1:] == (opts.model, "auto", "auto")),
                         None), None)            # don't reuse a model that failed
        log(f"  GPU transcription failed ({e}); retrying on CPU...")
        words = run("cpu", "int8")
    log(f"  {len(words)} words transcribed")
    return words


def transcribe_clips(y, sr, regions, opts, log, pad=0.3):
    """Listen to each wordless stretch on its own, without the lyrics as a
    prompt, so Whisper writes down the "na na na"/"ooh" it hears.  Returns
    one list of Words (song times) for all regions; [] if Whisper fails."""
    out = []
    try:
        for s, e in regions:
            a = max(0, int((s - pad) * sr))
            clip = y[a:int((e + pad) * sr)]
            for w in transcribe(clip, opts, log, prompt=None, quiet=True):
                out.append(Word(w.text, w.start + a / sr, w.end + a / sr, prob=w.prob))
    except Exception as ex:                       # optional extra pass
        log(f"  (second listen to the wordless parts failed: {ex})")
    return out
