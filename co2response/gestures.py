"""Swipes across the MV-vs-EtCO2 graph: left clears it, right brings the breaths back.

The desktop window, the browser and the terminal each feed their own pointer or scroll
events in here, so all three read a swipe the same way. No user-interface code.

Two kinds of swipe:

- **A drag** (mouse, touchscreen or pen): pressed on the graph, moved sideways, let go.
  It counts when it went at least a fifth of the graph's width (and at least
  ``DRAG_MIN`` pixels) and mostly sideways. A shorter movement is a click, which takes
  a breath out of the fit as before.
- **Two fingers on a trackpad**: a stream of sideways scroll steps. Their sum counts once
  it reaches ``WHEEL_MIN``; the rest of that gesture (the fingers still moving, then the
  scroll's momentum) is ignored, so one swipe acts once.

Directions follow the content: "left" when it is pushed to the left, the way a list is
swiped away.
"""

from __future__ import annotations

import math

LEFT, RIGHT = "left", "right"

#: a drag is a swipe from this many pixels sideways, and from this share of the graph's width
DRAG_MIN = 60.0
DRAG_MIN_FRAC = 0.2
#: sideways at least this many times as far as up or down
SIDEWAYS = 2.0
#: summed sideways scroll of one trackpad gesture that makes a swipe, pixels
WHEEL_MIN = 200.0
#: a pause longer than this (s) between scroll steps starts a new gesture
WHEEL_GAP_S = 0.35


def drag_swipe(dx: float, dy: float, width: float, min_px: float = DRAG_MIN) -> str | None:
    """LEFT or RIGHT for a drag of ``dx``, ``dy`` (screen units, x to the right) across a
    graph ``width`` wide, or None when it was too short or not sideways enough."""
    if not (math.isfinite(dx) and math.isfinite(dy)):
        return None
    need = max(min_px, DRAG_MIN_FRAC * max(width, 0.0))
    if abs(dx) >= need and abs(dx) >= SIDEWAYS * abs(dy):
        return LEFT if dx < 0 else RIGHT
    return None


class WheelSwipe:
    """Reads a two-finger trackpad swipe from scroll steps.

    ``push(t, dx, dy)``: ``t`` in seconds; ``dx`` positive when the content is pushed to
    the left (the browser's ``deltaX``; Qt's ``angleDelta().x()`` with its sign turned).
    Returns LEFT or RIGHT on the step that completes a swipe, once per gesture."""

    def __init__(self) -> None:
        self._sum = 0.0
        self._up_down = 0.0
        self._last = -math.inf
        self._done = False

    def push(self, t: float, dx: float, dy: float) -> str | None:
        if t - self._last > WHEEL_GAP_S:
            self._sum = self._up_down = 0.0
            self._done = False
        self._last = t
        if self._done or not (math.isfinite(dx) and math.isfinite(dy)):
            return None
        self._sum += dx
        self._up_down += abs(dy)
        if abs(self._sum) >= WHEEL_MIN and abs(self._sum) >= SIDEWAYS * self._up_down:
            self._done = True
            return LEFT if self._sum > 0 else RIGHT
        return None


def response_hint(points: bool, cleared: bool) -> str:
    """What the caption under the MV-vs-EtCO2 graph says the graph can do."""
    if cleared:
        return " · cleared: swipe right to bring the earlier breaths back" + (" · click a point to leave it out" if points else "")
    return " · click a point to leave it out · swipe left to clear" if points else ""
