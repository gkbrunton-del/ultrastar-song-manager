"""fastviterbi: the quick pYIN decoder must give librosa's path, bit for bit."""
import numpy as np
import pytest

librosa = pytest.importorskip("librosa")
from librosa import sequence  # noqa: E402

from ultrastar import fastviterbi  # noqa: E402


def banded(n, width, rng, ties=False):
    """A pYIN-like transition matrix: two voicing blocks of banded rows."""
    t = np.zeros((n, n))
    for i in range(n):
        lo, hi = max(0, i - width), min(n, i + width + 1)
        w = np.ones(hi - lo) if ties else rng.random(hi - lo) + 0.1
        t[i, lo:hi] = w / w.sum()
    sw = np.array([[0.99, 0.01], [0.01, 0.99]])
    return np.kron(sw, t)


@pytest.mark.parametrize("seed,ties", [(0, False), (1, False), (2, True), (3, True)])
def test_same_path_as_librosa(seed, ties):
    rng = np.random.default_rng(seed)
    trans = banded(60, 4, rng, ties)
    n = trans.shape[0]
    prob = rng.random((n, 300))
    prob[prob < 0.6] = 0                    # many impossible observations, like pYIN
    if ties:
        prob = np.round(prob, 1)            # equal scores: the lowest state must win
    fastviterbi.uninstall()
    want, want_lp = sequence.viterbi(prob, trans, return_logp=True)
    assert fastviterbi.install()
    try:
        got, got_lp = sequence.viterbi(prob, trans, return_logp=True)
    finally:
        fastviterbi.uninstall()
    assert np.array_equal(want, got)
    assert np.array_equal(want_lp, got_lp)


def test_pyin_unchanged():
    sr = 16000
    t = np.arange(int(sr * 3)) / sr
    f = 220 * 2 ** (np.floor(t * 2) / 12)              # a few semitone steps
    y = 0.5 * np.sin(2 * np.pi * np.cumsum(f) / sr)
    y[sr:sr + 4000] = 0                                # a silent gap
    kw = dict(fmin=65.4, fmax=1046.5, sr=sr, frame_length=2048, hop_length=160)
    fastviterbi.uninstall()
    a = librosa.pyin(y, **kw)
    fastviterbi.install()
    try:
        b = librosa.pyin(y, **kw)
    finally:
        fastviterbi.uninstall()
    for x, z in zip(a, b):
        assert np.array_equal(x, z, equal_nan=True)


def test_dense_or_odd_input_goes_to_librosa():
    rng = np.random.default_rng(5)
    n = 6
    trans = rng.random((n, n))
    trans /= trans.sum(axis=1, keepdims=True)       # every transition possible
    prob = rng.random((n, 40))
    fastviterbi.uninstall()
    want = sequence.viterbi(prob, trans)
    fastviterbi.install()
    try:
        assert np.array_equal(sequence.viterbi(prob, trans), want)
    finally:
        fastviterbi.uninstall()
