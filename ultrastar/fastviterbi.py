"""The same Viterbi decoding as librosa's, much faster for pYIN.

librosa.pyin spends ~95% of its time in librosa.sequence._viterbi, which for
every frame and every one of its 962 states looks at all 962 possible
previous states.  pYIN's transition matrix is almost all zeros: a state can
only be reached from ~82 neighbours (a pitch moves at most 4 semitones per
10 ms frame, voiced or not).  librosa turns the zeros into one shared value,
log(tiny), so the best of all the "impossible" previous states is simply the
best previous state overall.  This decoder therefore compares the neighbours
plus that one state, and keeps librosa's exact arithmetic and tie rule (the
lowest state number wins), so it returns the very same path, bit for bit.

install() swaps it in for librosa's (in the current process; pitch tracking
calls it in each worker).  Inputs it isn't sure about (NaNs, a matrix that
is mostly non-zero) go to librosa's own code.
"""
import numpy as np

_state = {"orig": None, "jit": None}


def _compile():
    if _state["jit"] is not None:
        return _state["jit"]
    import numba

    @numba.njit(cache=True)
    def viterbi_sparse(log_prob, log_p_init, ptr_j, src_i, src_v, c):
        n_steps, n_states = log_prob.shape
        state = np.zeros(n_steps, dtype=np.uint16)
        value = np.zeros((n_steps, n_states), dtype=np.float64)
        ptr = np.zeros((n_steps, n_states), dtype=np.uint16)
        value[0] = log_prob[0] + log_p_init
        for t in range(1, n_steps):
            prev = value[t - 1]
            g = 0                              # best previous state overall
            gv = prev[0]
            for i in range(1, n_states):
                if prev[i] > gv:
                    gv = prev[i]
                    g = i
            outside = gv + c                   # its score through a zero transition
            for j in range(n_states):
                bi = -1
                bv = 0.0
                g_in = False
                for k in range(ptr_j[j], ptr_j[j + 1]):
                    i = src_i[k]
                    v = prev[i] + src_v[k]
                    if i == g:
                        g_in = True
                    # numpy argmax: the first (lowest) index with the highest value
                    if bi < 0 or v > bv or (v == bv and i < bi):
                        bi = i
                        bv = v
                if not g_in:
                    if bi < 0 or outside > bv or (outside == bv and g < bi):
                        bi = g
                        bv = outside
                ptr[t, j] = bi
                value[t, j] = log_prob[t, j] + bv
        best = 0
        for i in range(1, n_states):
            if value[n_steps - 1, i] > value[n_steps - 1, best]:
                best = i
        state[n_steps - 1] = best
        for t in range(n_steps - 2, -1, -1):
            state[t] = ptr[t + 1, state[t + 1]]
        return state, value[n_steps - 1:, state[n_steps - 1]]

    _state["jit"] = viterbi_sparse
    return viterbi_sparse


def sparse_sources(log_trans):
    """-> (c, ptr, src, val): c is the shared value of the impossible
    transitions (the smallest entry); for destination j, its other sources
    are src[ptr[j]:ptr[j+1]] (ascending) with log_trans[src, j] in val."""
    c = log_trans.min()
    mask = (log_trans != c).T                  # [j, i]: i -> j is possible
    counts = mask.sum(axis=1)
    ptr = np.zeros(len(counts) + 1, dtype=np.int64)
    np.cumsum(counts, out=ptr[1:])
    jj, ii = np.nonzero(mask)                  # row-major: by j, then i ascending
    val = np.ascontiguousarray(log_trans.T[jj, ii], dtype=np.float64)
    return float(c), ptr, ii.astype(np.int64), val


def viterbi(log_prob, log_trans, log_p_init):
    """Drop-in for librosa.sequence._viterbi (same inputs, same outputs)."""
    orig = _state["orig"]
    n_states = log_trans.shape[0]
    if (log_prob.ndim != 2 or n_states > 65535 or log_prob.shape[0] < 1
            or not (np.isfinite(log_prob).all() and np.isfinite(log_trans).all()
                    and np.isfinite(log_p_init).all())):
        return orig(log_prob, log_trans, log_p_init)
    c, ptr, src, val = sparse_sources(log_trans)
    if len(val) > 0.5 * n_states * n_states:   # not sparse: nothing to gain
        return orig(log_prob, log_trans, log_p_init)
    fn = _compile()
    return fn(np.ascontiguousarray(log_prob, dtype=np.float64),
              np.ascontiguousarray(log_p_init, dtype=np.float64), ptr, src, val, c)


def install():
    """Use this decoder inside librosa (once per process).  -> True if done."""
    try:
        from librosa import sequence
    except ImportError:
        return False
    if _state["orig"] is None:
        _state["orig"] = sequence._viterbi
    sequence._viterbi = viterbi
    return True


def uninstall():
    if _state["orig"] is not None:
        from librosa import sequence
        sequence._viterbi = _state["orig"]
