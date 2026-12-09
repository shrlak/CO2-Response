"""The smooth line through the breaths and the one-value-a-second grid (processing/resample.py)."""

import math

import numpy as np
from pytest import approx

from co2response.processing.resample import MAX_GAP_S, gap_breaks, per_second, smooth_line


def at(line, t):
    xs, ys, _ = line
    return float(np.interp(t, xs, ys))


def test_the_line_is_much_smoother_than_the_breaths_and_follows_them():
    rng = np.random.default_rng(1)
    t = np.arange(0, 400, 4.0)
    v = 40 + rng.normal(0, 1.5, len(t))
    line = smooth_line(t, v)
    xs, ys, join = line
    assert len(xs) == len(ys) == len(join) and join[-1] is False and join.count(False) == 1
    on_breaths = np.interp(t, xs, ys)
    assert np.std(on_breaths - 40) < 0.5 * np.std(v - 40)
    # between breaths it never overshoots: a monotone curve through the smoothed values
    assert min(ys) >= min(on_breaths) - 1e-9 and max(ys) <= max(on_breaths) + 1e-9
    assert np.all(np.diff(xs) > 0) and len(xs) > len(t)  # drawn with points between the breaths


def test_a_steady_rise_is_followed_without_lag_and_its_top_is_kept_at_the_end_of_the_test():
    t = np.arange(0, 100, 4.0)
    v = np.where(t < 60, 40 + 0.4 * t, 38.0)
    line = smooth_line(t, v, cuts=[58.0])
    assert max(line[1]) == approx(v.max())  # the last breath before the end marker
    assert at(line, 20) == approx(48)  # on the rise, the line is the rise
    assert at(line, 64) == approx(38)  # back on room air at once, not averaged with the rise
    # averaged across the marker, the top would be cut short
    assert max(smooth_line(t, v)[1]) < v.max() - 2


def test_the_line_breaks_where_no_clean_breath_came_for_15_s():
    t = np.concatenate((np.arange(0, 60, 4.0), 56 + 25 + np.arange(0, 40, 4.0)))
    v = np.full(len(t), 40.0)
    xs, _, join = smooth_line(t, v)
    assert join.count(False) == 2
    stop = xs[join.index(False)]
    assert stop == 56 and xs[join.index(False) + 1] == 81
    # one or two breaths left out (8 or 12 s between clean ones) are bridged
    t2 = np.array([0, 4, 8, 16, 20, 32, 36, 40.0])
    assert smooth_line(t2, np.full(len(t2), 40.0))[2].count(False) == 1
    assert MAX_GAP_S == 15


def test_a_gap_must_also_be_long_for_the_breaths_around_it():
    """The simulator faster than real time: breaths 0.4 s apart on the wall clock, the
    15 s scaled down to 1.5 s, and earlier breaths at real time (4 s apart) still joined."""
    slow = np.arange(0, 40, 4.0)
    fast = 40 + np.arange(0, 20, 0.4)
    t = np.concatenate((slow, fast, fast[-1] + 3 + np.arange(0, 4, 0.4)))
    brk = gap_breaks(t, 1.5)
    assert brk.sum() == 1 and t[np.flatnonzero(brk)[0]] == fast[-1]


def test_too_few_breaths_make_no_line():
    assert smooth_line([], []) == ([], [], [])
    assert smooth_line([5.0], [40.0]) == ([], [], [])
    assert smooth_line([1.0, 2.0], [40.0, math.nan]) == ([], [], [])
    xs, ys, join = smooth_line([1.0, 5.0], [40.0, 42.0])
    assert xs == [1.0, 5.0] and join == [True, False] and ys[0] < ys[1]


def test_one_value_a_second_is_the_straight_line_between_breaths():
    t = [2.5, 6.5, 10.5, 40.5, 44.5]
    v = [38.0, 42.0, 40.0, 50.0, 52.0]
    g = np.arange(0, 47)
    s = per_second(t, v, g)
    assert math.isnan(s[2]) and s[3] == approx(38.5) and s[6] == approx(41.5) and s[8] == approx(41.25)
    assert np.isnan(s[11:41]).all()  # 30 s between breaths: no values in the gap
    assert s[41] == approx(50.25) and s[44] == approx(52 - 0.25) and np.isnan(s[45:]).all()
    # at a breath's own time, its own value; and the breaths may come unsorted, with NaN
    assert per_second([4.0, 0.0, 2.0, 3.0], [44.0, 40.0, math.nan, 43.0], [0, 3, 4]).tolist() == [40.0, 43.0, 44.0]
    assert np.isnan(per_second([], [], [1, 2])).all()
    assert per_second([3.0], [5.0], [2, 3, 4])[1] == 5.0
