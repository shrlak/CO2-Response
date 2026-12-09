"""Breath-by-breath values as lines: the smooth line drawn through the breaths on the
EtCO2 trend and in the report, and the values put on a one-second grid for the report.

A breath's numbers belong to the moment it ended, the end of its expiration, where the
end-tidal CO2 is read: the trend point's time on the monitor, the ``time_s`` of its row
in a recording.

The smooth line
    Each breath gets the value of a straight line fitted to it and the two breaths on
    either side of it, weighted 1-2-3-2-1 (in the middle of a steady stretch that is
    their weighted average; at an end, or on a rise, it does not lag behind the way an
    average would), and a monotone cubic is drawn through those values: a curve with no
    corners that never overshoots them. The averaging stops at the start
    and at the end of rebreathing (the line is joined across them, not averaged across
    them), so the step at each and the top of the rise are kept. The dots beside it stay
    each breath's own value.

One value a second
    Each second gets the straight-line interpolation of the breaths on either side of it,
    the usual way of putting breath-by-breath data on a second-by-second grid. It is not
    smoothed: at a breath's own time it is that breath's value.

Gaps
    Where clean breaths are more than ``MAX_GAP_S`` apart (no breathing, the data stopped,
    or a run of rejected breaths) the line breaks and those seconds have no value. A gap
    must also be more than 3 times the usual spacing of the breaths around it; that only
    matters for the simulator running faster than real time.
"""

from __future__ import annotations

from typing import Iterable, Sequence

import numpy as np

NAN = float("nan")

#: clean breaths further apart than this (s) are not joined
MAX_GAP_S = 15.0
#: the breaths on each side of a breath that its smoothed value averages
SMOOTH_HALF = 2
#: the most points a line is drawn with (it gets coarser, never slower, as breaths add up)
MAX_POINTS = 4000


def _clean(t: Sequence[float], v: Sequence[float]) -> tuple[np.ndarray, np.ndarray]:
    """The finite (t, v) pairs in time order, one per time."""
    ta = np.asarray(t, dtype=float)
    va = np.asarray(v, dtype=float)
    ok = np.isfinite(ta) & np.isfinite(va)
    ta, va = ta[ok], va[ok]
    if len(ta) > 1:
        order = np.argsort(ta, kind="stable")
        ta, va = ta[order], va[order]
        keep = np.concatenate(([True], np.diff(ta) > 0))
        ta, va = ta[keep], va[keep]
    return ta, va


def gap_breaks(t: np.ndarray, max_gap: float = MAX_GAP_S) -> np.ndarray:
    """For times in order: True after each point where the line breaks (len(t) - 1 flags)."""
    d = np.diff(np.asarray(t, dtype=float))
    if len(d) == 0:
        return np.zeros(0, dtype=bool)
    k = 5  # the usual spacing: the median of the 11 spacings around each one
    local = np.median(np.lib.stride_tricks.sliding_window_view(np.pad(d, k, mode="edge"), 2 * k + 1), axis=1)
    return (d > max_gap) & (d > 3 * local)


def _local_line(t: np.ndarray, v: np.ndarray, cut_after: np.ndarray, half: int) -> np.ndarray:
    """Each point's value on a straight line fitted to it and ``half`` points on each
    side, weighted 1-2-..-(half+1)-..-2-1, not reaching across cuts. In the middle of
    evenly spaced breaths that is the weighted average; at an end, or on a rise, it does
    not lag the way an average would."""
    n = len(v)
    if half <= 0 or n < 2:
        return v.copy()
    piece = np.concatenate(([0], np.cumsum(cut_after)))  # which piece each point is in
    s0 = np.zeros(n)
    s1 = np.zeros(n)
    s2 = np.zeros(n)
    r0 = np.zeros(n)
    r1 = np.zeros(n)
    idx = np.arange(n)
    for j in range(-half, half + 1):
        k = idx + j
        ok = (k >= 0) & (k < n)
        k = np.clip(k, 0, n - 1)
        ok &= piece[k] == piece
        w = np.where(ok, half + 1 - abs(j), 0.0)
        dx = t[k] - t
        s0 += w
        s1 += w * dx
        s2 += w * dx * dx
        r0 += w * v[k]
        r1 += w * dx * v[k]
    det = s0 * s2 - s1 * s1
    with np.errstate(divide="ignore", invalid="ignore"):
        line = (s2 * r0 - s1 * r1) / det
    flat = r0 / s0
    return np.where(det > 1e-9 * np.maximum(1.0, s0 * s2), line, flat)


def _monotone_cubic(x: np.ndarray, y: np.ndarray, sub: int) -> tuple[np.ndarray, np.ndarray]:
    """Fritsch-Carlson monotone cubic through (x, y), ``sub`` points per interval."""
    n = len(x)
    if n < 3 or sub <= 1:
        return x, y
    h = np.diff(x)
    delta = np.diff(y) / h
    m = np.empty(n)
    m[0], m[-1] = delta[0], delta[-1]
    d0, d1, h0, h1 = delta[:-1], delta[1:], h[:-1], h[1:]
    w1, w2 = 2 * h1 + h0, h1 + 2 * h0
    same = d0 * d1 > 0  # a peak, a trough or a flat stretch gets a level tangent
    with np.errstate(divide="ignore", invalid="ignore"):
        harmonic = (w1 + w2) / (w1 / d0 + w2 / d1)
    m[1:-1] = np.where(same, harmonic, 0.0)
    u = np.arange(sub) / sub
    u2, u3 = u * u, u * u * u
    h00, h10, h01, h11 = 2 * u3 - 3 * u2 + 1, u3 - 2 * u2 + u, 3 * u2 - 2 * u3, u3 - u2
    hh = h[:, None]
    xs = x[:-1, None] + u[None, :] * hh
    ys = h00 * y[:-1, None] + h10 * hh * m[:-1, None] + h01 * y[1:, None] + h11 * hh * m[1:, None]
    return np.concatenate((xs.ravel(), x[-1:])), np.concatenate((ys.ravel(), y[-1:]))


def smooth_line(
    t: Sequence[float],
    v: Sequence[float],
    max_gap: float = MAX_GAP_S,
    cuts: Iterable[float] = (),
    half: int = SMOOTH_HALF,
) -> tuple[list[float], list[float], list[bool]]:
    """The smooth line through breath values (see the module's notes).

    ``t`` and ``v`` are each breath's time and value; ``cuts`` are times the averaging
    does not reach across (the start and the end of rebreathing). Returns the line's
    times, values, and whether each point joins the next (False at a gap and at the end).
    """
    ta, va = _clean(t, v)
    n = len(ta)
    if n < 2:
        return [], [], []
    brk = gap_breaks(ta, max_gap)
    cut_after = brk.copy()
    for c in cuts:
        i = int(np.searchsorted(ta, c, side="left")) - 1  # the last breath before it
        if 0 <= i < n - 1:
            cut_after[i] = True
    smooth = _local_line(ta, va, cut_after, half)
    sub = int(min(8, max(1, MAX_POINTS // n)))
    xs: list[float] = []
    ys: list[float] = []
    join: list[bool] = []
    ends = np.flatnonzero(brk) + 1
    for a, b in zip(np.concatenate(([0], ends)), np.concatenate((ends, [n]))):
        if b - a < 2:
            continue  # one breath on its own: its dot, no line
        x, y = _monotone_cubic(ta[a:b], smooth[a:b], sub)
        xs += x.tolist()
        ys += y.tolist()
        join += [True] * (len(x) - 1) + [False]
    return xs, ys, join


def line_runs(line: tuple[Sequence[float], Sequence[float], Sequence[bool]]) -> list[list[tuple[float, float]]]:
    """A line as ``smooth_line`` gives it, as its unbroken runs of (t, value) points."""
    runs: list[list[tuple[float, float]]] = []
    cur: list[tuple[float, float]] = []
    for a, b, j in zip(*line):
        cur.append((a, b))
        if not j:
            runs.append(cur)
            cur = []
    return runs + [cur] if cur else runs


def per_second(t: Sequence[float], v: Sequence[float], grid: Sequence[float] | np.ndarray, max_gap: float = MAX_GAP_S) -> np.ndarray:
    """Breath values at the ``grid`` times (whole seconds), interpolated in a straight
    line between the breaths on either side; NaN before the first breath, after the
    last and in a gap (see the module's notes)."""
    ta, va = _clean(t, v)
    g = np.asarray(grid, dtype=float)
    out = np.full(len(g), NAN)
    if len(ta) == 0:
        return out
    if len(ta) > 1:
        brk = gap_breaks(ta, max_gap)
        i = np.searchsorted(ta, g, side="right") - 1  # t[i] <= g < t[i + 1]
        inside = (i >= 0) & (i < len(ta) - 1)
        ok = inside.copy()
        ok[inside] = ~brk[i[inside]]
        out[ok] = np.interp(g[ok], ta, va)
    out[g == ta[-1]] = va[-1]
    return out
