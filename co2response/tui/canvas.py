"""Drawing in a terminal: a canvas of Unicode braille cells (2 x 4 dots per character),
text laid over it, and the monitor's three kinds of graph drawn on it: the sweeping
waveform, the trend against time and the MV-vs-EtCO2 response plot.

Everything here is plain Python and returns rich ``Text`` lines, so it can be tested
without a terminal and works in any terminal that shows Unicode (Windows Terminal,
macOS Terminal, the VS Code terminal, most Linux terminals).
"""

from __future__ import annotations

import math
from typing import Iterable, Sequence

import numpy as np
from rich.text import Text

from ..processing.resample import line_runs

# the bit of each dot in a braille cell, by [column][row]
_BITS = ((0x01, 0x02, 0x04, 0x40), (0x08, 0x10, 0x20, 0x80))


class Canvas:
    """``w`` x ``h`` character cells; dots are addressed in (2w) x (4h) pixels with
    y = 0 at the top."""

    def __init__(self, w: int, h: int, smooth: bool = False, bg=(0, 0, 0)) -> None:
        """``smooth``: the lines and dots are drawn as a smooth picture in block characters
        (``cells.Smooth``) instead of braille dots; the text stays text."""
        self.w, self.h = max(1, w), max(1, h)
        self.bits = [[0] * self.w for _ in range(self.h)]
        self.dot_style: list[list[str | None]] = [[None] * self.w for _ in range(self.h)]
        self.chars: dict[tuple[int, int], tuple[str, str]] = {}
        self.sm = None
        if smooth:
            from .cells import Smooth

            self.sm = Smooth(self.w, self.h, bg)

    @staticmethod
    def _cell(x: float, y: float) -> tuple[float, float]:
        """A dot's centre in cell units."""
        return (x + 0.5) / 2, (y + 0.5) / 4

    @property
    def px_w(self) -> int:
        return 2 * self.w

    @property
    def px_h(self) -> int:
        return 4 * self.h

    def dot(self, x: int, y: int, style: str) -> None:
        if self.sm is not None:
            from .cells import colour_of

            self.sm.dot(*self._cell(x, y), 0.22, colour_of(style))
            return
        if 0 <= x < 2 * self.w and 0 <= y < 4 * self.h:
            r, c = y >> 2, x >> 1
            self.bits[r][c] |= _BITS[x & 1][y & 3]
            self.dot_style[r][c] = style

    def vline(self, x: int, y0: int, y1: int, style: str) -> None:
        if self.sm is not None:
            self.line(x, y0, x, y1, style)
            return
        if y0 > y1:
            y0, y1 = y1, y0
        for y in range(max(0, y0), min(4 * self.h - 1, y1) + 1):
            self.dot(x, y, style)

    def line(self, x0: float, y0: float, x1: float, y1: float, style: str, dash: tuple[int, int] | None = None, thick: bool = False) -> None:
        """A straight line in dot coordinates (``dash``: dots on, dots off). ``thick``
        draws it two dots wide, which reads as a solid line rather than a dotted one."""
        if self.sm is not None:
            from .cells import colour_of

            a, b = self._cell(x0, y0), self._cell(x1, y1)
            width = 0.2 if thick else 0.1
            if dash is None:
                self.sm.line([a, b], colour_of(style), width)
            else:
                self.sm.dashed_line(a, b, colour_of(style), width, dash[0] / 2, dash[1] / 2)
            return
        if thick:
            self.line(x0, y0 + 1, x1, y1 + 1, style, dash)
            self.line(x0 + 1, y0, x1 + 1, y1, style, dash)
        x0, y0, x1, y1 = round(x0), round(y0), round(x1), round(y1)
        dx, dy = abs(x1 - x0), -abs(y1 - y0)
        sx, sy = (1 if x0 < x1 else -1), (1 if y0 < y1 else -1)
        err = dx + dy
        for k in range(4 * (self.w + self.h) * 4):
            if dash is None or k % (dash[0] + dash[1]) < dash[0]:
                self.dot(x0, y0, style)
            if x0 == x1 and y0 == y1:
                return
            e2 = 2 * err
            if e2 >= dy:
                err += dy
                x0 += sx
            if e2 <= dx:
                err += dx
                y0 += sy

    def hdash(self, y: int, style: str, x0: int = 0, x1: int | None = None, on: int = 3, off: int = 2) -> None:
        """A dashed horizontal line (an alarm limit)."""
        x1 = 2 * self.w if x1 is None else x1
        if self.sm is not None:
            from .cells import colour_of

            yy = (y + 0.5) / 4
            self.sm.dashed_line((x0 / 2, yy), (x1 / 2, yy), colour_of(style), 0.12, on / 2, off / 2)
            return
        for x in range(x0, x1):
            if (x - x0) % (on + off) < on:
                self.dot(x, y, style)

    def text(self, col: int, row: int, s: str, style: str = "") -> None:
        """Characters over the dots, starting at a cell."""
        if not 0 <= row < self.h:
            return
        for i, ch in enumerate(s):
            c = col + i
            if 0 <= c < self.w:
                self.chars[(row, c)] = (ch, style)

    def text_right(self, col_end: int, row: int, s: str, style: str = "") -> None:
        self.text(col_end - len(s), row, s, style)

    def lines(self) -> list[Text]:
        out = []
        for r in range(self.h):
            t = Text(no_wrap=True, overflow="crop")
            run: list[str] = []
            run_style: str | None = None
            for c in range(self.w):
                if (r, c) in self.chars:
                    ch, st = self.chars[(r, c)]
                else:
                    b = self.bits[r][c]
                    ch, st = (chr(0x2800 + b), self.dot_style[r][c] or "") if b else (" ", "")
                if st != run_style and run:
                    t.append("".join(run), run_style or None)
                    run = []
                run_style = st
                run.append(ch)
            if run:
                t.append("".join(run), run_style or None)
            out.append(t)
        return out

    def render(self) -> Text:
        if self.sm is not None:
            self.sm.overlay = dict(self.chars)
            return self.sm.render()
        return Text("\n", no_wrap=True).join(self.lines())


def nice_ticks(lo: float, hi: float, n: int = 5) -> list[float]:
    """Round tick values covering lo..hi."""
    if not (math.isfinite(lo) and math.isfinite(hi)) or hi <= lo:
        return [lo]
    raw = (hi - lo) / max(1, n)
    mag = 10 ** math.floor(math.log10(raw))
    step = next(m * mag for m in (1, 2, 2.5, 5, 10) if m * mag >= raw)
    first = math.ceil(lo / step - 1e-9) * step
    out, v = [], first
    while v <= hi + 1e-9:
        out.append(round(v, 10))
        v += step
    return out


def _fmt(v: float) -> str:
    return f"{v:g}" if abs(v) >= 1 or v == 0 else f"{v:.2g}"


# ------------------------------------------------------------------ the sweep


class SweepBuffer:
    """The samples on a sweeping waveform: a ring the length of one screen, written
    left to right, like a bedside monitor (the old trace stays put and is erased just
    ahead of the pen)."""

    def __init__(self, n: int = 1200) -> None:
        self.n = max(10, n)
        self.buf = np.full(self.n, np.nan)
        self.pos = 0

    def resize(self, n: int) -> None:
        n = max(10, n)
        if n != self.n:
            self.n = n
            self.clear()

    def clear(self) -> None:
        self.buf = np.full(self.n, np.nan)
        self.pos = 0

    def push(self, values: Sequence[float]) -> None:
        if not len(values):
            return
        v = np.asarray(values[-self.n :], dtype=float)
        start = self.pos + len(values) - len(v)
        self.buf[(start + np.arange(len(v))) % self.n] = v
        self.pos = (self.pos + len(values)) % self.n


# lower eighth blocks: index k fills the lowest k/8 of a character cell
_EIGHTHS = (" ", "▁", "▂", "▃", "▄", "▅", "▆", "▇", "█")


def render_sweep_fill(
    sweep: SweepBuffer, w: int, h: int, vmin: float, vmax: float, color: str, ticks: Iterable[float] = (), signed: bool = False, limit: float | None = None, baseline: float = 0.0, gutter: int = 6, bg: str = "#000000"
) -> Text:
    """The waveform as a solid filled shape between ``baseline`` and the signal, built
    from eighth-block characters: eight height steps in every character row and no gaps,
    so it reads smooth in any terminal font (braille dots look dotted in many). Each
    column shows the sample farthest from the baseline among those it covers, so peaks
    survive. A partial cell at the top of a fill is a lower block; at the bottom of a
    fill below the baseline it is the same block drawn in reverse (background on colour)."""
    W = max(1, w - gutter)
    H = max(1, h)
    levels = 8 * H
    top_pad = 2  # eighths kept clear at the top (the title sits there)

    def level(v: float) -> float:
        c = min(vmax, max(vmin, v))
        return (c - vmin) / (vmax - vmin) * (levels - top_pad)

    n = sweep.n
    buf = sweep.buf.copy()
    gap = max(1, math.ceil(0.03 * n))
    buf[(sweep.pos + np.arange(gap)) % n] = np.nan
    edges = (np.arange(W + 1) * n) // W
    base = level(baseline)
    cols: list[tuple[float, float] | None] = []
    for i in range(W):
        seg = buf[edges[i] : max(edges[i] + 1, edges[i + 1])]
        seg = seg[np.isfinite(seg)]
        if not len(seg):
            cols.append(None)
            continue
        v = float(seg[np.argmax(np.abs(seg - baseline))])
        lv = level(v)
        cols.append((min(base, lv), max(base, lv)))
    tick_rows = {}
    for t in ticks:
        r = H - 1 - int(level(t) // 8)
        tick_rows[max(0, min(H - 1, r))] = ("+" if signed and t > 0 else "") + (f"{t:g}")
    limit_row = None
    if limit is not None and vmin < limit < vmax:
        limit_row = max(0, min(H - 1, H - 1 - int(level(limit) // 8)))
    lines = []
    for r in range(H):  # r = 0 is the top row
        lo_cell = (H - 1 - r) * 8
        hi_cell = lo_cell + 8
        row = Text(no_wrap=True, overflow="crop")
        run: list[str] = []
        run_style = ""
        for c in range(W):
            span = cols[c]
            ch, st = " ", ""
            if span is not None:
                a, b = span
                a8, b8 = max(a, lo_cell), min(b, hi_cell)
                k = int(round(b8 - a8))
                if b8 > a8 and k > 0:
                    if k >= 8:
                        ch, st = "█", color
                    elif a8 <= lo_cell + 0.5:  # filled from the bottom of the cell
                        ch, st = _EIGHTHS[k], color
                    else:  # filled from the top of the cell: the inverse block
                        ch, st = _EIGHTHS[8 - k], f"{bg} on {color}"
            if ch == " " and r == limit_row:
                ch, st = "╌", "red"
            if st != run_style and run:
                row.append("".join(run), run_style or None)
                run = []
            run_style = st
            run.append(ch)
        if run:
            row.append("".join(run), run_style or None)
        label = tick_rows.get(r, "")
        style = "bold red" if r == limit_row and not label else "grey50"
        if r == limit_row and limit is not None and not label:
            label = f"{limit:g}"
        row.append(label.rjust(gutter)[:gutter], style)
        lines.append(row)
    return Text("\n", no_wrap=True).join(lines)


def draw_sweep(cv: Canvas, sweep: SweepBuffer, vmin: float, vmax: float, style: str, gutter: int = 6, ticks: Iterable[float] = (), signed: bool = False, limit: float | None = None) -> None:
    """The waveform on ``cv``, leaving ``gutter`` cells at the right for the scale."""
    W = max(2, 2 * (cv.w - gutter))
    H = cv.px_h
    top, bottom = 4, 1  # dots kept free above (the title row) and below

    def ydot(v: float) -> int:
        c = min(vmax, max(vmin, v))
        return round(H - 1 - bottom - (c - vmin) / (vmax - vmin) * (H - 1 - top - bottom))

    for t in ticks:
        y = ydot(t)
        cv.hdash(y, "grey23", 0, W, 1, 3)
        cv.text_right(cv.w, y // 4, ("+" if signed and t > 0 else "") + _fmt(t), "grey50")
    if limit is not None and vmin < limit < vmax:
        y = ydot(limit)
        cv.hdash(y, "red", 0, W)
        cv.text_right(cv.w, y // 4, _fmt(limit), "bold red")

    n = sweep.n
    buf = sweep.buf.copy()
    # the erase gap just ahead of the pen
    gap = max(1, math.ceil(0.03 * n))
    buf[(sweep.pos + np.arange(gap)) % n] = np.nan
    starts = (np.arange(W) * n) // W
    starts = np.unique(np.clip(starts, 0, n - 1))
    lo = np.fmin.reduceat(buf, starts)
    hi = np.fmax.reduceat(buf, starts)
    ends = np.append(starts[1:], n) - 1
    last = buf[ends]
    prev = math.nan
    for i, s in enumerate(starts):
        x = int(s * W // n)
        a, b = lo[i], hi[i]
        if not (math.isfinite(a) and math.isfinite(b)):
            prev = math.nan
            continue
        if math.isfinite(prev):  # join to the previous column
            a, b = min(a, prev), max(b, prev)
        cv.vline(x, ydot(a), ydot(b), style)
        prev = last[i]


# ------------------------------------------------------------------ plots on axes


class Axes:
    """A plot area inside a canvas, with tick labels on the left and below."""

    def __init__(self, cv: Canvas, x0: float, x1: float, y0: float, y1: float, left: int = 6, bottom: int = 2, top: int = 0, right: int = 1) -> None:
        self.cv = cv
        self.x0, self.x1, self.y0, self.y1 = x0, x1, y0, y1
        self.c0, self.c1 = left, max(left + 2, cv.w - right)  # cells of the plot area
        self.r0, self.r1 = top, max(top + 2, cv.h - bottom)

    def px(self, x: float) -> float:
        return 2 * self.c0 + (x - self.x0) / (self.x1 - self.x0) * (2 * (self.c1 - self.c0) - 1)

    def py(self, y: float) -> float:
        return 4 * self.r1 - 1 - (y - self.y0) / (self.y1 - self.y0) * (4 * (self.r1 - self.r0) - 1)

    def cell(self, x: float, y: float) -> tuple[int, int]:
        return int(self.px(x)) // 2, int(self.py(y)) // 4

    def frame(self, xticks: list[float], yticks: list[float], xfmt=_fmt, yfmt=_fmt, xlabel: str = "", ylabel: str = "") -> None:
        cv = self.cv
        # an axis box, as in the lab's figures: the left and bottom axes with tick marks
        xl, yb = 2 * self.c0, 4 * self.r1 - 1
        cv.vline(xl, 4 * self.r0, yb, "grey50")
        cv.line(xl, yb, 2 * self.c1 - 1, yb, "grey50")
        for t in yticks:
            y = round(self.py(t))
            cv.dot(xl + 1, y, "grey50")
            cv.text_right(self.c0 - 1, y // 4, yfmt(t), "grey50")
        row = self.r1
        for t in xticks:
            x = round(self.px(t))
            cv.dot(x, yb - 1, "grey50")
            s = xfmt(t)
            cv.text(max(self.c0, min(self.c1 - len(s), x // 2 - len(s) // 2)), row, s, "grey50")
        if xlabel:
            cv.text(max(self.c0, (self.c0 + self.c1) // 2 - len(xlabel) // 2), row + 1, xlabel, "grey62")
        if ylabel:
            cv.text(0, max(0, self.r0 - 1), ylabel, "grey62")


def draw_response(cv: Canvas, res, title: str = "") -> None:
    """Each breath's own MV against its EtCO2: rebreathing breaths filled (●) with the
    least-squares line through them, the baseline breaths hollow (○), breaths outside
    the fit faint (·) and the ones taken out by hand as crosses, with the labels of
    the lab's figures ("Response slope = … · r = …", "Baseline Ave = … · MV = …")."""
    from ..processing.metrics import response_labels

    every = res.baseline + res.rebreathing + res.skipped + res.excluded
    from ..processing.metrics import response_axes

    x0, x1, y0, y1 = response_axes(res)
    top = 1 if title else 0
    ax = Axes(cv, x0, x1, y0, y1, left=5, bottom=2, top=top + 1)
    ax.frame(nice_ticks(x0, x1, max(2, (ax.c1 - ax.c0) // 8)), nice_ticks(y0, y1, max(2, (ax.r1 - ax.r0) // 2)), xlabel="etCO2 (mmHg)", ylabel="MV (L/min)")
    if title:
        cv.text(max(0, cv.w // 2 - len(title) // 2), 0, title, "bold")
    from ..processing.metrics import display_curve

    if res.fit and res.rebreathing:
        # the least-squares line the slope comes from (dashed), and over it the curve (robust monotone P-spline)
        a = min(p.etco2 for p in res.rebreathing)
        b = max(p.etco2 for p in res.rebreathing)
        f = res.fit
        cv.line(ax.px(a), ax.py(f.slope * a + f.intercept), ax.px(b), ax.py(f.slope * b + f.intercept), "grey50", dash=(2, 3))
        cx, cy = display_curve(res)
        for i in range(1, len(cx)):
            cv.line(ax.px(cx[i - 1]), ax.py(min(y1, cy[i - 1])), ax.px(cx[i]), ax.py(min(y1, cy[i])), "bold white", thick=True)
    for pts, ch, st in ((res.skipped, "·", "grey50"), (res.baseline, "○", "bold grey85"), (res.rebreathing, "●", "bold green3"), (res.excluded, "x", "bold red")):
        for p in pts:
            c, r = ax.cell(p.etco2, min(y1, p.mv))
            if ax.c0 <= c < ax.c1 and ax.r0 <= r < ax.r1:
                cv.text(c, r, ch, st)
    fit_text, base_text = response_labels(res)
    for i, part in enumerate(fit_text.split(" · ") if fit_text else []):
        cv.text(ax.c0 + 2, ax.r0 + i, part, "bold" if i == 0 else "")
    if base_text:
        c, r = ax.cell(min(p.etco2 for p in res.baseline), max(p.mv for p in res.baseline))
        parts = base_text.split(" · ")
        lowest = ax.cell(x0, min(p.mv for p in res.baseline))[1]
        # above the baseline breaths when there is room under the slope label, else below them
        r = r - len(parts) - 1 if r - len(parts) - 1 >= ax.r0 + 3 else min(ax.r1 - len(parts), lowest + 2)
        for i, part in enumerate(parts):
            cv.text(max(ax.c0, min(c, ax.c1 - len(part))), r + i, part, "bold" if i == 0 else "")
    if not every:
        msg = "MV of each breath vs its EtCO2 appears here as breaths arrive"
        cv.text(max(ax.c0, (ax.c0 + ax.c1) // 2 - len(msg) // 2), (ax.r0 + ax.r1) // 2, msg[: ax.c1 - ax.c0], "grey50")


def draw_trend(
    cv: Canvas,
    t: Sequence[float],
    v: Sequence[float],
    t0: float,
    t1: float,
    ymax: float,
    style: str,
    ylabel: str,
    limits: Sequence[tuple[float, str]] = (),
    markers: Sequence[tuple[float, str]] = (),
    line: tuple[Sequence[float], Sequence[float], Sequence[bool]] | None = None,
) -> None:
    """One value per breath against time (seconds on any clock; t0..t1 is shown). The
    breaths are joined by a line, or ``line`` (times, values, joins-the-next: the CO2
    waveform behind the EtCO2 breaths) is drawn instead, thin."""
    ax = Axes(cv, t0, t1, 0, ymax, left=5, bottom=2, top=1)

    def clock(sec: float) -> str:
        sec = max(0.0, sec - t0)
        return f"{int(sec // 60)}:{int(sec % 60):02d}"

    ax.frame(nice_ticks(t0, t1, max(2, (ax.c1 - ax.c0) // 9)), nice_ticks(0, ymax, max(2, (ax.r1 - ax.r0) // 2)), xfmt=clock, ylabel=ylabel)
    for y, st in limits:
        if 0 < y < ymax:
            cv.hdash(round(ax.py(y)), st, 2 * ax.c0, 2 * ax.c1)
    for mt, label in markers:
        if t0 <= mt <= t1:
            x = round(ax.px(mt))
            for y in range(4 * ax.r0, 4 * ax.r1, 2):
                cv.dot(x, y, "grey62")
            cv.text(min(ax.c1 - 1, x // 2 + 1), ax.r0, label[: max(1, ax.c1 - x // 2 - 1)], "grey62")
    # a line graph: the breaths joined by a line (or the CO2 waveform), each breath a dot
    if line is not None:
        for run in line_runs(line):
            prev = None
            for a, b in run:
                if not (t0 <= a <= t1 and math.isfinite(b)):
                    prev = None
                    continue
                q = (ax.px(a), ax.py(min(ymax, b)))
                if prev is not None:
                    cv.line(*prev, *q, style)
                prev = q
    prev = None
    dots = []
    for a, b in zip(t, v):
        if not (t0 <= a <= t1 and math.isfinite(b)):
            prev = None
            continue
        p = (ax.px(a), ax.py(min(ymax, b)))
        if prev is not None and line is None:
            cv.line(*prev, *p, style, thick=True)
        prev = p
        dots.append((int(p[0]) // 2, int(p[1]) // 4))
    for c, r in dots:
        if ax.c0 <= c < ax.c1 and ax.r0 <= r < ax.r1:
            cv.text(c, r, "●", f"bold {style}")


# ------------------------------------------------------------------ big digits

_FONT = {
    "0": ("███", "█ █", "█ █", "█ █", "███"),
    "1": (" ██", "  █", "  █", "  █", "  █"),
    "2": ("███", "  █", "███", "█  ", "███"),
    "3": ("███", "  █", " ██", "  █", "███"),
    "4": ("█ █", "█ █", "███", "  █", "  █"),
    "5": ("███", "█  ", "███", "  █", "███"),
    "6": ("███", "█  ", "███", "█ █", "███"),
    "7": ("███", "  █", "  █", "  █", "  █"),
    "8": ("███", "█ █", "███", "█ █", "███"),
    "9": ("███", "█ █", "███", "  █", "███"),
    "-": ("   ", "   ", "███", "   ", "   "),
    ".": ("   ", "   ", "   ", "   ", " █ "),
    " ": ("   ", "   ", "   ", "   ", "   "),
}


def big_digits(s: str, scale: int = 1) -> list[str]:
    """``s`` in block digits, 5 lines tall at ``scale`` 1 (5 x scale lines, each
    character 3 x scale columns wide); other characters as blanks."""
    rows = ["", "", "", "", ""]
    for ch in s:
        glyph = _FONT.get(ch, _FONT[" "])
        for i in range(5):
            rows[i] += glyph[i] + " "
    rows = [r.rstrip() for r in rows]
    if scale <= 1:
        return rows
    out = []
    for r in rows:
        wide = "".join(c * scale for c in r)
        out.extend([wide] * scale)
    return out


def digits_size(s: str, scale: int = 1) -> tuple[int, int]:
    """(columns, lines) that ``big_digits(s, scale)`` takes."""
    return max(0, (4 * len(s) - 1) * scale), 5 * scale
