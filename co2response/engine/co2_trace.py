"""The CO2 waveform of the whole test, kept small enough to hold for hours.

The sweep on the monitor shows the last seconds of CO2. The EtCO2 trend shows the same
rise and fall over the whole test: every breath's CO2 climbing to its end-tidal value and
falling back at inspiration. Holding every sample would take too much room, so the trace
keeps, per tenth of a second of the subject's time, the lowest and the highest CO2 and
when each came. That keeps the shape of a breath (a breath is a few seconds), and a
second, coarser tier (a second per bucket) draws long windows quickly.

Times are wall seconds, the same clock as the trend's breaths (``TrendPoint.t``). CO2 is
in mmHg. A piece of the trace ends where the CO2 stopped (no data, an invalid sample, or
more than ``GAP_S`` between buckets): the line is not drawn across such a gap.
"""

from __future__ import annotations

import bisect
import math
from array import array
from collections.abc import Iterable

#: buckets of the fine tier a coarse bucket holds (0.1 s → 1 s of the subject's time)
COARSE_EVERY = 10
#: buckets kept per tier: ~5.5 hours of fine buckets, ~55 hours of coarse ones
MAX_BUCKETS = 200_000
#: dropped from the start at once when a tier is full
TRIM = 20_000
#: a longer wait between two buckets (wall seconds) breaks the line
GAP_S = 2.0


class _Tier:
    """Buckets of one size: the lowest and highest CO2, when each came, and whether the
    bucket starts a new piece of the line."""

    def __init__(self) -> None:
        self.t_lo = array("d")
        self.t_hi = array("d")
        self.lo = array("f")
        self.hi = array("f")
        self.brk = bytearray()

    def __len__(self) -> int:
        return len(self.lo)

    def add(self, t_lo: float, lo: float, t_hi: float, hi: float, brk: bool) -> None:
        self.t_lo.append(t_lo)
        self.t_hi.append(t_hi)
        self.lo.append(lo)
        self.hi.append(hi)
        self.brk.append(1 if brk else 0)
        if len(self.lo) > MAX_BUCKETS:
            for a in (self.t_lo, self.t_hi, self.lo, self.hi):
                del a[:TRIM]
            del self.brk[:TRIM]
            self.brk[0] = 1

    def start(self, i: int) -> float:
        return min(self.t_lo[i], self.t_hi[i])

    def first_at_or_after(self, t: float) -> int:
        # t_lo is in order across buckets (each bucket's samples come after the last's)
        return bisect.bisect_left(self.t_lo, t)


class _Bucket:
    """The bucket being filled."""

    __slots__ = ("n", "lo", "t_lo", "hi", "t_hi", "brk")

    def __init__(self, brk: bool) -> None:
        self.n = 0
        self.lo = math.inf
        self.t_lo = 0.0
        self.hi = -math.inf
        self.t_hi = 0.0
        self.brk = brk

    def take(self, t: float, v: float) -> None:
        self.n += 1
        if v < self.lo:
            self.lo, self.t_lo = v, t
        if v > self.hi:
            self.hi, self.t_hi = v, t


class Co2Trace:
    def __init__(self) -> None:
        #: samples per fine bucket: a tenth of a second at the board's sample rate
        self.per_bucket = 10
        self.clear()

    def clear(self) -> None:
        self.fine = _Tier()
        self.coarse = _Tier()
        self._cur = _Bucket(True)
        self._coarse_cur = _Bucket(True)
        self._coarse_n = 0
        self._break = True
        self._last_t = -math.inf

    def __len__(self) -> int:
        return len(self.fine) + (1 if self._cur.n else 0)

    def set_rate(self, hz: float) -> None:
        self.per_bucket = max(1, round(hz / 10)) if math.isfinite(hz) and hz > 0 else 10

    def end_piece(self) -> None:
        """The CO2 stopped here: the line is not drawn on to what comes next."""
        self._close()
        self._break = True

    def add(self, t: float, mmhg: float) -> None:
        """One sample: wall time (s) and CO2 (mmHg). A sample that is not a number ends
        the piece of line it falls in."""
        if not math.isfinite(mmhg):
            self.end_piece()
            return
        if t - self._last_t > GAP_S:
            self.end_piece()
        self._last_t = t
        c = self._cur
        if c.n == 0 and self._break:
            c.brk, self._break = True, False
        c.take(t, mmhg)
        if c.n >= self.per_bucket:
            self._close()

    def _close(self) -> None:
        c = self._cur
        if c.n == 0:
            return
        self.fine.add(c.t_lo, c.lo, c.t_hi, c.hi, c.brk)
        self._cur = _Bucket(False)
        k = self._coarse_cur
        if c.brk and k.n:
            self._close_coarse()
            k = self._coarse_cur
        if k.n == 0:
            k.brk = c.brk
        k.take(c.t_lo, c.lo)
        k.take(c.t_hi, c.hi)
        self._coarse_n += 1
        if self._coarse_n >= COARSE_EVERY:
            self._close_coarse()

    def _close_coarse(self) -> None:
        k = self._coarse_cur
        if k.n:
            self.coarse.add(k.t_lo, k.lo, k.t_hi, k.hi, k.brk)
        self._coarse_cur = _Bucket(False)
        self._coarse_n = 0

    def line(self, t0: float, t1: float = math.inf, max_points: int = 2000) -> tuple[list[float], list[float], list[bool]]:
        """The waveform from wall time ``t0`` to ``t1`` (s), for drawing: times, mmHg, and
        whether each point joins the next. At most about ``2 * max_points`` points: when
        the window holds more buckets, neighbouring ones are merged, keeping each group's
        lowest and highest CO2 so no breath's peak or trough is lost."""
        tier = self.fine
        i = max(0, tier.first_at_or_after(t0) - 1)
        j = bisect.bisect_right(tier.t_lo, t1)
        covered = len(tier) == 0 or tier.start(0) <= t0 or len(self.coarse) == 0 or self.coarse.start(0) >= tier.start(0)
        if not covered or j - i > max_points * COARSE_EVERY:
            tier = self.coarse
            i = max(0, tier.first_at_or_after(t0) - 1)
            j = bisect.bisect_right(tier.t_lo, t1)
        g = max(1, math.ceil((j - i) / max(1, max_points)))
        xs: list[float] = []
        ys: list[float] = []
        join: list[bool] = []
        t_lo, t_hi, lo, hi, brk = tier.t_lo, tier.t_hi, tier.lo, tier.hi, tier.brk

        def emit(a_t: float, a_v: float, b_t: float, b_v: float, new_piece: bool) -> None:
            if new_piece and join:
                join[-1] = False
            if a_t > b_t:
                a_t, a_v, b_t, b_v = b_t, b_v, a_t, a_v
            xs.extend((a_t, b_t))
            ys.extend((a_v, b_v))
            join.extend((True, True))

        for s in range(i, j, g):
            e = min(j, s + g)
            new_piece = any(brk[s:e]) if g > 1 else bool(brk[s])
            k_lo = min(range(s, e), key=lo.__getitem__)
            k_hi = max(range(s, e), key=hi.__getitem__)
            emit(t_lo[k_lo], lo[k_lo], t_hi[k_hi], hi[k_hi], new_piece)
        # the buckets still being filled, so the line reaches now
        open_ = [self._coarse_cur, self._cur] if tier is self.coarse else [self._cur]
        for c in open_:
            if c.n and t0 <= max(c.t_lo, c.t_hi) and min(c.t_lo, c.t_hi) <= t1:
                emit(c.t_lo, c.lo, c.t_hi, c.hi, c.brk)
        if join:
            join[-1] = False
        return xs, ys, join

    def load(self, times: Iterable[float], mmhg: Iterable[float]) -> None:
        """Fill the trace from a recording's samples (wall seconds, mmHg), in order."""
        for t, v in zip(times, mmhg):
            self.add(float(t), float(v))
        self._close()
