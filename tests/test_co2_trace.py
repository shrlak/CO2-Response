"""The CO2 waveform behind the EtCO2 trend (engine/co2_trace.py)."""

import math

from test_engine import make_engine, run

from co2response.engine import co2_trace
from co2response.engine.co2_trace import Co2Trace


def capnogram(t: float, etco2: float = 40.0, period: float = 5.0) -> float:
    """A square-ish breath: 0 while breathing in (the first 40 %), then a plateau that
    climbs to ``etco2`` at the end of the breath."""
    ph = (t % period) / period
    return 0.0 if ph < 0.4 else etco2 * (0.9 + 0.1 * (ph - 0.4) / 0.6)


def feed(tr: Co2Trace, start: float, seconds: float, rate: int = 100, **kw) -> None:
    n = int(seconds * rate)
    for i in range(n):
        t = start + i / rate
        tr.add(t, capnogram(t - start, **kw))


def peaks(xs, ys, join, level):
    """How many times the line climbs above ``level`` (rises it draws)."""
    n, above = 0, False
    for k, v in enumerate(ys):
        if k and not join[k - 1]:
            above = False
        if v > level and not above:
            n += 1
        above = v > level
    return n


def test_each_breath_rises_to_its_end_tidal_co2_and_falls_back():
    tr = Co2Trace()
    feed(tr, 1000.0, 60)  # 12 breaths of 5 s
    xs, ys, join = tr.line(1000.0)
    assert len(xs) == len(ys) == len(join) and xs == sorted(xs)
    assert peaks(xs, ys, join, 30) == 12
    assert min(ys) == 0 and abs(max(ys) - 40) < 0.5  # the troughs and the peaks are kept
    assert join.count(False) == 1  # one unbroken piece


def test_a_long_window_merges_buckets_without_losing_a_peak():
    tr = Co2Trace()
    feed(tr, 0.0, 3600, etco2=40)  # an hour: 36 000 tenths of a second
    for window in (300, 900, 1800, 3600):
        xs, ys, join = tr.line(3600 - window, max_points=500)
        assert len(xs) <= 2 * 500 + 4
        assert abs(max(ys) - 40) < 0.5 and min(ys) == 0
    # the last five minutes at full resolution still show every breath
    xs, ys, join = tr.line(3300, max_points=4000)
    assert peaks(xs, ys, join, 30) in (59, 60, 61)
    assert len(tr.coarse) == 3600


def test_the_line_breaks_where_the_co2_stopped():
    tr = Co2Trace()
    feed(tr, 0.0, 20)
    feed(tr, 30.0, 20)  # 10 s with no data
    tr.add(50.0, math.nan)  # an invalid sample
    feed(tr, 50.01, 20)
    xs, ys, join = tr.line(0)
    assert join.count(False) == 3  # three pieces
    # nothing is drawn across the gap
    for k in range(len(xs) - 1):
        if join[k]:
            assert xs[k + 1] - xs[k] < co2_trace.GAP_S


def test_a_window_shows_only_its_time_and_the_newest_samples():
    tr = Co2Trace()
    feed(tr, 0.0, 60)
    tr.add(60.0, 12.0)  # in a bucket that is not full yet
    xs, ys, _ = tr.line(30.0)
    assert xs[0] >= 29.8 and xs[-1] == 60.0 and ys[-1] == 12.0
    # after the last sample: only the bucket just before the window, so a line reaches its edge
    assert len(tr.line(100.0)[0]) == 2
    assert Co2Trace().line(0) == ([], [], [])


def test_the_bucket_size_follows_the_sample_rate():
    tr = Co2Trace()
    tr.set_rate(250)
    assert tr.per_bucket == 25
    feed(tr, 0.0, 10, rate=250)
    assert len(tr.fine) == 100  # a tenth of a second each
    tr.set_rate(math.nan)
    assert tr.per_bucket == 10


def test_a_full_trace_drops_its_oldest_part(monkeypatch):
    monkeypatch.setattr(co2_trace, "MAX_BUCKETS", 1000)
    monkeypatch.setattr(co2_trace, "TRIM", 100)
    tr = Co2Trace()
    feed(tr, 0.0, 150)  # 1500 buckets
    assert len(tr.fine) <= 1000 and tr.fine.brk[0] == 1 and tr.fine.start(0) > 40
    xs, _, _ = tr.line(0)
    assert xs[0] < 1  # before the fine tier's start, the coarse tier draws it all
    xs, ys, join = tr.line(100)
    # the fine tier, every breath (and the end of the one before, so the line reaches the edge)
    assert 99 < xs[0] < 100.1 and peaks(xs, ys, join, 30) == 11


def test_the_engine_keeps_the_waveform_of_the_whole_test(tmp_path):
    e = make_engine(tmp_path)
    e.connect("simulator")
    run(e, 60)
    t0 = e.trend[0].t - 5
    xs, ys, join = e.co2_trace.line(t0)
    ok = [q.etco2 for q in e.trend if q.quality == "ok"]
    assert len(ok) > 8
    # every breath rises to about its EtCO2 and falls back towards zero
    assert peaks(xs, ys, join, 0.6 * min(ok)) >= len(ok)
    assert max(ys) >= max(ok) - 1 and min(ys) < 5
    # on the trend's clock
    assert xs[0] <= e.trend[0].t and xs[-1] >= e.trend[-1].t - 0.2
    # a new connection starts it again, with the trend
    e.disconnect()
    e._clear_display()
    assert len(e.co2_trace) == 0 and e.co2_trace.line(0) == ([], [], [])
