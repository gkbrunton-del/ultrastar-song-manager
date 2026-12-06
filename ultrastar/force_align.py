"""Forced alignment of the lyrics to the isolated vocal (the WhisperX method).

Whisper's word times are rough: it often starts a line's first word 0.3-1.4 s
early (inside the previous held note or the breath) and it misses lines it
can't hear, which then get spread over the singing.  Replaying the hand-edited
charts showed these as the biggest timing fixes.  Here a wav2vec2 CTC model
(torchaudio's WAV2VEC2_ASR_BASE_960H, the model WhisperX uses for English)
lines the known lyric letters up with the sound, one lyric line at a time,
inside the window the earlier alignment gave that line.

torch/torchaudio are imported lazily; without them, or for languages the
model doesn't cover, `realign` does nothing.  The model (~360 MB) downloads
once into the torch hub cache."""
import numpy as np

from .core import SR

LABELS = ("-", "|", "E", "T", "A", "O", "N", "I", "H", "S", "R", "D", "L", "U", "M",
          "W", "C", "F", "G", "Y", "P", "B", "V", "K", "'", "X", "J", "Q", "Z")
FRAME_S = 320 / SR              # wav2vec2: one emission frame per 20 ms
LANGS = ("en",)
PAD = 0.6                       # s of audio around a line's window
MIN_SCORE = 0.5                 # mean per-letter probability to trust a word
MIN_MOVE = 0.5                  # s: smaller corrections are left to notes.py

_model = {}


def available(lang="en"):
    if lang not in LANGS:
        return False
    try:
        import torch  # noqa: F401
        import torchaudio  # noqa: F401
        from torchaudio.functional import forced_align  # noqa: F401
    except Exception:
        return False
    return True


def load_model(device=None):
    """The English wav2vec2 CTC model (cached after the first call)."""
    import torch
    import torchaudio
    device = device or ("cuda" if torch.cuda.is_available() else "cpu")
    if device not in _model:
        bundle = torchaudio.pipelines.WAV2VEC2_ASR_BASE_960H
        assert tuple(bundle.get_labels()) == LABELS
        _model[device] = bundle.get_model().to(device).eval()
    return _model[device], device


def tokens(word):
    """'Don't,' -> label ids for D O N ' T (letters the model knows)."""
    return [LABELS.index(c) for c in word.upper() if c in LABELS[2:]]


def emissions(model, device, audio, s, e):
    """log-probabilities [frames, labels] for audio[s:e] seconds."""
    import torch
    a, b = max(0, int(s * SR)), min(len(audio), int(e * SR))
    x = torch.from_numpy(np.ascontiguousarray(audio[a:b], dtype=np.float32))[None].to(device)
    with torch.inference_mode():
        em, _ = model(x)
        em = torch.log_softmax(em, dim=-1)
    return em[0].cpu(), a / SR


def align_line(model, device, audio, words, s, e):
    """Times for `words` (strings) sung somewhere in [s, e] seconds.
    -> [(start, end, score)] (None for a word with no letters) or None."""
    import torch
    from torchaudio.functional import forced_align
    toks, owner = [], []
    for wi, w in enumerate(words):
        t = tokens(w)
        if t and toks:
            toks.append(1)                      # '|' word separator
            owner.append(-1)
        toks += t
        owner += [wi] * len(t)
    end = len(audio) / SR if audio is not None else e
    if not toks or min(e, end) - max(s, 0.0) < 0.2:
        return None                 # no letters, or (almost) no audio there
    em, t0 = emissions(model, device, audio, s, e)
    if em.shape[0] < len(toks) * 2:
        return None
    path, scores = forced_align(em[None], torch.tensor([toks], dtype=torch.int32), blank=0)
    path, scores = path[0].tolist(), scores[0].exp().tolist()
    # path[f] is the label at frame f; walk it to find each target's frames
    spans, k, f = [[] for _ in toks], -1, 0
    prev = 0
    for f, lab in enumerate(path):
        if lab != 0 and (lab != prev or k < 0):
            k += 1
        if lab != 0 and 0 <= k < len(toks):
            spans[k].append((f, scores[f]))
        prev = lab
    out = [None] * len(words)
    for wi in range(len(words)):
        fr = [x for k, sp in enumerate(spans) if owner[k] == wi for x in sp]
        if not fr:
            continue
        a, b = fr[0][0], fr[-1][0] + 1
        out[wi] = (t0 + a * FRAME_S, t0 + b * FRAME_S, float(np.mean([x[1] for x in fr])))
    return out


def realign(words, vocals, lang="en", log=None, min_score=MIN_SCORE, min_move=MIN_MOVE,
            only=None):
    """Fix late-found line starts: Whisper puts a line's first word 0.3-1.4 s
    early (in the previous held note or the breath).  Each lyric line is force
    aligned inside its window (from the end of the line before it minus PAD to
    the start of the next plus PAD); when the aligner, confident (mean letter
    probability >= `min_score`), puts the line's first word at least
    `min_move` s *later*, its start moves there and its end is kept.

    Replaying the 8 hand-edited charts: re-timing every word from the aligner
    was far worse (it agrees with Whisper inside lines, and its word ends fall
    short of held notes); this rule cut line starts off by > 0.3 s from 42 to
    35 and the reference charts' within-0.15 s scores rose.  `only(word, new)`
    may veto single changes.  -> number of words moved."""
    if not words or not available(lang):
        return 0
    try:
        model, device = load_model()
    except Exception as err:                       # no model download, no GPU memory...
        if log:
            log(f"  (forced alignment skipped: {err})")
        return 0
    lines = {}
    for w in words:
        if not w.extra:
            lines.setdefault(w.line, []).append(w)
    keys = sorted(lines, key=lambda k: lines[k][0].start)
    moved = guessed = 0
    for li, k in enumerate(keys):
        ws = lines[k]
        lo = lines[keys[li - 1]][-1].end - PAD if li else 0.0
        hi = lines[keys[li + 1]][0].start + PAD if li + 1 < len(keys) else len(vocals) / SR
        s = max(lo, min(w.start for w in ws) - PAD)
        e = min(hi, max(w.end for w in ws) + PAD)
        if e - s < 0.2:
            continue
        try:
            got = align_line(model, device, vocals, [w.text for w in ws], s, e)
        except RuntimeError:        # one odd line must not stop the whole chart
            got = None
        if not got or got[0] is None:
            continue
        guessed += retime_guessed(ws, got, min_score)
        w, (s1, _end, score) = ws[0], got[0]
        if score < min_score or s1 - w.start < min_move:
            continue
        if only is not None and not only(w, got[0]):
            continue
        w.start, w.end = s1, max(w.end, s1 + 0.1)
        moved += 1
        # words the move jumped over keep their order: they follow to where
        # the aligner hears them (or just after the word before)
        prev = w
        for j in range(1, len(ws)):
            x = ws[j]
            if x.start >= prev.start + 0.08:
                break
            a = got[j][0] if got[j] is not None else None
            x.start = a if a is not None and a >= prev.start + 0.08 else prev.start + 0.1
            x.end = max(x.end, x.start + 0.08)
            prev = x
        for a, b in zip(ws, ws[1:]):
            if a.end > b.start:
                a.end = b.start
    if log:
        log(f"Forced alignment (wav2vec2): {moved} line starts moved later, "
            f"{guessed} words Whisper didn't hear timed by the aligner")
    return moved


def retime_guessed(ws, got, min_score=MIN_SCORE, max_move=1.5):
    """Words of a line that Whisper never heard (`Word.guessed`: align_lyrics
    spread them by letter count) start where the aligner hears them, when it
    is confident (`min_score`), the move is at most `max_move` s and the word
    stays between its neighbours.  The old end is kept unless the new start
    passed it (the aligner's word ends fall short of held notes).
    Replay, 36 new + 43 curated songs: word starts within 0.15 s +0.5 points
    on both sets, pitch agreement unchanged (taking the aligner's ends too
    gained +0.8 but cost 0.3 agreement).  `ws`: one line's words in order,
    `got`: align_line's result for them.  -> number of words moved."""
    k = 0
    for j, w in enumerate(ws):
        if not w.guessed or got[j] is None:
            continue
        a, b, sc = got[j]
        if sc < min_score or abs(a - w.start) > max_move:
            continue
        lo = ws[j - 1].start + 0.05 if j else float("-inf")
        hi = ws[j + 1].start - 0.05 if j + 1 < len(ws) else float("inf")
        if not (lo <= a and b <= hi + 0.05):
            continue
        w.start, w.end = a, max(w.end, b, a + 0.08)
        if j + 1 < len(ws):
            w.end = min(w.end, max(ws[j + 1].start, a + 0.08))
        k += 1
    return k
