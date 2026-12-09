"""A swipe across the MV-vs-EtCO2 graph clears it (left) or brings it back (right): reading
the gesture, what the engine does with it, and the desktop window and terminal around it.
The browser's swipe is in test_web.py."""

import math

import pytest
import test_ui
from test_engine import make_engine, run
from test_ui import advance

from co2response.gestures import LEFT, RIGHT, WHEEL_GAP_S, WheelSwipe, drag_swipe, response_hint

win = test_ui.win  # the desktop window fixture

# ------------------------------------------------------------------ reading the gesture


def test_a_drag_is_a_swipe_only_when_long_enough_and_sideways():
    assert drag_swipe(-300, 10, 800) == LEFT and drag_swipe(300, -10, 800) == RIGHT
    assert drag_swipe(-150, 0, 800) is None  # under a fifth of the graph: a click that slipped
    assert drag_swipe(-50, 0, 100) is None  # under 60 px however small the graph
    assert drag_swipe(-300, 200, 800) is None  # as much down as across: not a swipe
    assert drag_swipe(-8, 1, 40, min_px=6) == LEFT  # the terminal counts in cells
    assert drag_swipe(math.nan, 0, 800) is None


def test_a_trackpad_swipe_acts_once_however_many_scroll_steps_it_sends():
    w = WheelSwipe()
    t = 0.0
    got = []
    for dx in [40] * 10 + [15] * 20:  # the fingers, then the momentum
        t += 0.016
        got.append(w.push(t, dx, 2))
    assert got.count(LEFT) == 1 and got.index(LEFT) == 4  # 5 x 40 = 200 px
    # after a pause, a new gesture: the other way
    t += WHEEL_GAP_S + 0.1
    assert [w.push(t + i * 0.016, -60, 0) for i in range(4)][-1] == RIGHT
    # scrolling up and down is never a swipe
    w2 = WheelSwipe()
    assert all(w2.push(i * 0.016, 30, 80) is None for i in range(40))


def test_the_caption_says_what_the_graph_can_do():
    assert response_hint(False, False) == ""
    assert "swipe left to clear" in response_hint(True, False)
    assert "swipe right to bring the earlier breaths back" in response_hint(False, True)


# ------------------------------------------------------------------ in the engine


def test_clearing_the_graph_starts_it_again_and_keeps_every_breath(tmp_path):
    e = make_engine(tmp_path)
    e.connect("simulator")
    e.start_recording()
    run(e, 40)
    before = e.co2_response(e.response_from())
    n_trend = len(e.trend)
    assert len(before.baseline) + len(before.rebreathing) >= 8 and e.response_cleared_s is None

    v = e.trend_version
    assert e.swipe_response("left").startswith("Response graph cleared")
    assert e.trend_version > v and e.response_cleared_s == pytest.approx(e.clock.t / 1000)
    empty = e.co2_response(e.response_from())
    assert empty.baseline == empty.rebreathing == empty.skipped == [] and empty.fit is None
    assert len(e.trend) == n_trend  # nothing removed
    assert e.co2_response().rebreathing == before.rebreathing  # the test logic still sees every breath
    assert any("Response graph cleared" in line.text for line in e.log)

    run(e, 25)  # new breaths appear on the cleared graph
    after = e.co2_response(e.response_from())
    assert 4 <= len(after.rebreathing) < len(e.co2_response().rebreathing)
    assert all(p.t >= e.response_cleared_s for p in after.rebreathing)
    # the trend window still applies when it starts later than the clear
    assert e.response_from(e.clock.t / 1000 + 5) == pytest.approx(e.clock.t / 1000 + 5)

    assert e.swipe_response("right") == "Response graph brought back."
    assert e.response_cleared_s is None and len(e.co2_response(e.response_from()).rebreathing) > len(after.rebreathing)
    assert e.swipe_response("right") == ""  # nothing to bring back

    # the recording is untouched: every breath, and no event about the graph
    res = e.stop_recording()
    s = e.library.parse(res.rec.id)
    assert len(s.breaths) >= len([q for q in e.trend if q.rec_n is not None]) > 0
    assert not any("graph" in ev.text.lower() for ev in s.events)


def test_a_new_replay_or_resumed_file_starts_with_the_whole_graph(tmp_path):
    e = make_engine(tmp_path)
    e.connect("simulator")
    run(e, 10)
    e.clear_response_graph()
    e._clear_display()  # what loading a replay or a resumed file does first
    assert e.response_cleared_s is None


# ------------------------------------------------------------------ the desktop window


def _drag(widget, x0: float, x1: float, y: float) -> None:
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest

    vp = widget.viewport()
    QTest.mousePress(vp, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(int(x0), int(y)))
    for k in range(1, 6):
        QTest.mouseMove(vp, QPoint(int(x0 + (x1 - x0) * k / 5), int(y)))
    QTest.mouseRelease(vp, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(int(x1), int(y)))


def _scroll(widget, dx: int) -> None:
    """One step of a sideways two-finger scroll on a trackpad (Qt's sign: + moves content right)."""
    from PySide6.QtCore import QPoint, QPointF, Qt
    from PySide6.QtGui import QWheelEvent
    from PySide6.QtWidgets import QApplication

    vp = widget.viewport()
    at = QPointF(vp.width() / 2, vp.height() / 2)
    ev = QWheelEvent(at, vp.mapToGlobal(at), QPoint(dx, 0), QPoint(dx, 0), Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.ScrollUpdate, False)
    QApplication.sendEvent(vp, ev)


def test_a_swipe_across_the_desktop_graph_clears_it_and_a_click_does_not(win, monkeypatch):
    m, e = win.monitor, win.engine
    toasts = []
    monkeypatch.setattr(win, "toast", lambda msg, ms=4000: toasts.append(msg))
    e.connect("simulator")
    advance(win, 40)
    tr = m.trend
    tr.tabs.button(1).click()  # the ventilatory response
    advance(win, 1)
    shown = tr.resp_base.data.size + tr.resp_points.data.size + tr.resp_skip.data.size
    assert shown >= 8 and "swipe left to clear" in tr.meta.toolTip()
    resp = tr.resp
    W, H = resp.viewport().width(), resp.viewport().height()

    _drag(resp, W * 0.5, W * 0.5 - 4, H * 0.5)  # a click (a few pixels): not a swipe
    advance(win, 0.3)
    assert e.response_cleared_s is None and toasts == []

    # swipe left, starting on a breath's dot: cleared, and that breath is not taken out of the fit
    vb = resp.getPlotItem().getViewBox()
    dot = resp.mapFromScene(vb.mapViewToScene(tr.resp_points.points()[-1].pos()))
    assert 0 < dot.x() < W and 0 < dot.y() < H
    _drag(resp, dot.x(), max(2, dot.x() - W * 0.6), dot.y())
    advance(win, 0.3)
    assert not any(q.excluded for q in e.trend)
    assert e.response_cleared_s is not None and toasts == ["Response graph cleared. Swipe right to bring the earlier breaths back."]
    assert tr.resp_base.data.size + tr.resp_points.data.size + tr.resp_skip.data.size == 0
    assert "cleared: swipe right to bring the earlier breaths back" in tr.meta.toolTip()
    advance(win, 20)
    assert 0 < tr.resp_base.data.size + tr.resp_points.data.size + tr.resp_skip.data.size < shown + 4  # only the new breaths

    _drag(resp, W * 0.2, W * 0.8, H * 0.5)  # swipe right: brought back
    advance(win, 0.3)
    assert e.response_cleared_s is None and toasts[-1] == "Response graph brought back."
    assert tr.resp_base.data.size + tr.resp_points.data.size + tr.resp_skip.data.size > shown

    for _ in range(4):  # two fingers to the left on a trackpad: cleared, once
        _scroll(resp, -80)
    advance(win, 0.3)
    assert e.response_cleared_s is not None and len(toasts) == 3
    win.grab()


def test_the_review_screens_graph_has_no_swipe():
    pytest.importorskip("PySide6")
    from co2response.ui.response_plot import ResponsePlot

    assert ResponsePlot().on_swipe is None


# ------------------------------------------------------------------ the terminal


def test_a_mouse_drag_across_the_terminal_graph_clears_it(tmp_path, monkeypatch):
    pytest.importorskip("textual")
    import asyncio

    from co2response.tui.app import GraphPanel, MonitorApp

    monkeypatch.setenv("CO2R_HOME", str(tmp_path))

    async def go():
        app = MonitorApp(situation="test_normal", speed=50)
        async with app.run_test(size=(150, 46)) as pilot:
            await pilot.pause(3)
            e = app.engine
            assert app.graph_mode == "response" and len(e.trend) > 10
            g = app.query_one(GraphPanel)
            assert "drag left across to clear" in str(g.border_subtitle)
            w = g.size.width
            await pilot.mouse_down(GraphPanel, offset=(int(w * 0.8), 8))
            await pilot.mouse_up(GraphPanel, offset=(int(w * 0.2), 8))
            await pilot.pause(0.3)
            assert e.response_cleared_s is not None
            assert "cleared: drag right to bring back" in str(g.border_subtitle)
            await pilot.mouse_down(GraphPanel, offset=(int(w * 0.2), 8))
            await pilot.mouse_up(GraphPanel, offset=(int(w * 0.8), 8))
            await pilot.pause(0.3)
            assert e.response_cleared_s is None
            app.engine.shutdown()

    asyncio.run(go())
