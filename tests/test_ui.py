"""The desktop window, driven headless on a fake clock (QT_QPA_PLATFORM=offscreen).

These cover what a person does: start the simulator, read the numbers, see and
acknowledge alarms, calibrate, record, import, review, run the hardware check.
"""

import dataclasses
import sys

import pytest

pytest.importorskip("PySide6")
pytest.importorskip("pytestqt")

from conftest import ROOT  # noqa: E402
from test_engine import Clock  # noqa: E402

from co2response.alarms.audio import SilentAudio  # noqa: E402
from co2response.engine.monitor import MonitorEngine  # noqa: E402
from co2response.settings import SettingsStore  # noqa: E402


@pytest.fixture
def win(qtbot, tmp_path):
    from co2response.ui import theme
    from co2response.ui.app import load_fonts
    from co2response.ui.main_window import MainWindow

    load_fonts()  # the app's own font, as the app loads it: the layout depends on its widths
    theme.current = theme.DARK
    eng = MonitorEngine(store=SettingsStore(tmp_path / "cfg"), audio=SilentAudio(), clock=Clock(), port_lister=lambda: [], sessions_dir=tmp_path / "sessions", prevent_sleep=False)
    w = MainWindow(eng)
    for t in (w.poll_timer, w.tick_timer, w.frame_timer):
        t.stop()  # the test moves time itself
    qtbot.addWidget(w)
    w.resize(1366, 800)
    w.show()
    yield w
    eng.shutdown()


def advance(w, seconds: float) -> None:
    """Move the fake clock forward, running the window's timers as they would fire."""
    e = w.engine
    end = e.clock.t + seconds * 1000
    while e.clock.t < end:
        e.clock.t += 20
        e.poll()
        if e.clock.t % 40 == 0:
            w.monitor.frame()
        if e.clock.t % 250 < 20:
            w._tick()


def test_starts_disconnected_with_a_clear_prompt(win):
    win._tick()
    assert win.monitor.overlay.isVisible()
    assert win.monitor.overlay.title.text() == "No signal source"
    assert "Not connected" in win.strip.msg.text()
    win.monitor.overlay.findChildren(type(win.monitor.overlay.choose))[2].click()  # Start simulator
    advance(win, 1)
    assert not win.monitor.overlay.isVisible()


def test_simulator_drives_waveforms_and_numbers(win):
    win.engine.connect("simulator")
    advance(win, 30)
    t = win.monitor.tiles
    assert 14 <= float(t["rr"].value) <= 16 and "." in t["rr"].value  # RR with one decimal
    assert 36 <= int(t["etco2"].value) <= 39
    assert 460 <= int(t["vt"].value) <= 540
    assert "Simulator" in win.header.status.text()
    assert win.monitor.sweeps["co2"]._buf[~(win.monitor.sweeps["co2"]._buf != win.monitor.sweeps["co2"]._buf)].max() > 30
    assert win.monitor.trend.stack.currentIndex() == 1  # the screen opens on the ventilatory response
    win.monitor.trend.tabs.button(0).click()
    advance(win, 1)
    assert win.monitor.trend.points.data.size >= 5
    win.grab()  # paints without errors


def test_test_alarm_shows_the_high_priority_banner(win):
    win.engine.test_alarm()
    win._tick()
    assert "TEST ALARM" in win.strip.msg.text()
    assert win.strip.pri.text() == "HIGH"
    assert win.header.pill.text() == "ALARM"


def test_co2_ramp_raises_etco2_high_and_acknowledge_silences(win):
    e = win.engine
    e.update_settings(alarms=dataclasses.replace(e.settings.alarms, high_mm_hg=50, stop_mm_hg=None))
    e.connect("simulator")
    e.set_sim(scenario="co2Ramp")
    for _ in range(120):
        advance(win, 1)
        if e.alarms.is_active("co2High"):
            break
    win._tick()
    assert "EtCO2 HIGH" in win.strip.msg.text()
    assert win.monitor.tiles["etco2"].alarm == "high"
    assert win.monitor.sweeps["co2"].in_alarm
    win.strip.action.click()  # ACKNOWLEDGE
    win._tick()
    assert win.header.pill.text().startswith("SILENCED")


def test_the_alarms_key_turns_the_alarms_off_after_asking_and_back_on(win, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    e = win.engine
    e.update_settings(alarms=dataclasses.replace(e.settings.alarms, high_mm_hg=30, stop_mm_hg=None))
    e.connect("simulator")
    advance(win, 1)
    key = win.monitor.k_audio
    assert key.main.text() == "AUDIO ARMED"
    asked: list[str] = []
    answer = [QMessageBox.StandardButton.No]
    monkeypatch.setattr(QMessageBox, "question", lambda parent, title, text: (asked.append(title), answer[0])[1])
    key.click()  # asked, and the answer is no: the alarms stay on
    assert asked == ["Turn the alarms off?"] and not e.alarms.is_disarmed()
    answer[0] = QMessageBox.StandardButton.Yes
    key.click()
    win._tick()
    assert e.alarms.is_disarmed()
    assert win.header.pill.text() == "ALARMS OFF" and key.main.text() == "ALARMS OFF"
    assert "ALARMS OFF" in win.strip.msg.text() and win.strip.action.text() == "TURN ALARMS ON"
    # an alarm is still shown, steady (not flashing), and the window title does not flash
    for _ in range(30):
        advance(win, 1)
        if e.alarms.is_active("co2High"):
            break
    for _ in range(4):
        win._tick()
        assert win.windowTitle().endswith("Monitor")
    assert "EtCO2 HIGH" in win.strip.msg.text() and "alarms off" in win.strip.msg.text()
    assert win.header.pill.text() == "ALARMS OFF"
    # Settings > Alarms says so and turns them back on
    win.open_settings("alarms")
    win._tick()
    page = win.settings_screen.pages["alarms"]
    assert page.off.text() == "Turn alarms back on"
    page.off.click()
    win._tick()
    assert not e.alarms.is_disarmed() and page.off.text() == "Turn alarms off…"
    assert win.header.pill.text() == "ALARM"


def test_light_and_dark_themes(win):
    from PySide6.QtWidgets import QApplication

    from co2response.ui import theme

    win.engine.update_settings(theme="light")
    win._tick()
    assert theme.current is theme.LIGHT
    assert theme.LIGHT.bg in QApplication.instance().styleSheet()
    win.grab()
    win.engine.update_settings(theme="dark")
    win._tick()
    assert theme.current is theme.DARK


def test_manual_calibration_edit_preview_save(win):
    win.engine.connect("simulator")
    advance(win, 1)
    win.open_settings("calibration")
    card = win.settings_screen.pages["calibration"].cards["co2"]
    card.manual.gain.setText("4")
    card.manual.gain.editingFinished.emit()
    advance(win, 0.5)
    assert card.is_dirty and card.dirty.isVisible()
    assert "PREVIEW (UNSAVED)" in [t.k.text() for t in card.live.tiles.values()]
    card.save_btn.click()
    advance(win, 0.5)
    assert win.engine.channels["channels"]["co2"]["calibration"]["gain"] == 4
    assert not card.is_dirty
    assert "saved" in card.meta.text()


def test_two_point_capture_computes_a_line_from_live_readings(win):
    win.engine.connect("simulator")
    advance(win, 1)
    win.open_settings("calibration")
    card = win.settings_screen.pages["calibration"].cards["flow"]
    card.group.button(1).click()
    zs = card.zerospan
    from co2response.ui.settings.calibration import CaptureButton

    zs.findChildren(CaptureButton)[0].click()
    advance(win, 2.2)
    assert card.model.pts[0]["volts"] == card.model.pts[0]["volts"]  # captured (not NaN)
    zs._set(1, "volts", 3.25)
    zs.compute.click()
    assert zs.result.text().startswith("Line through 2 points")
    assert card.is_dirty and card.draft["calibration"]["type"] == "linear"


def test_record_import_review(win, tmp_path):
    e = win.engine
    e.connect("simulator")
    advance(win, 2)
    win.toggle_recording()
    advance(win, 5)
    win.monitor.mark()
    advance(win, 20)
    win.toggle_recording()
    rec = e.library.list()[0]
    text = e.library.path(rec).read_text()
    assert text.startswith("# CO2-Response session,v4") and "MARK Event 1" in text and "RECORDING_STOPPED" in text

    win.open_settings("data")
    page = win.settings_screen.pages["data"]
    page.refresh(e.snapshot(), force=True)
    from co2response.ui.settings.data import FILE

    assert page.table.rowCount() == 1 and page.table.item(0, FILE).text() == rec.file_name
    copy = tmp_path / "reimported.csv"
    copy.write_text(text)
    page.import_files([copy])
    page.refresh(e.snapshot(), force=True)
    assert page.table.rowCount() == 2
    names = [page.table.item(i, FILE).text() for i in range(2)]
    assert "reimported.csv" in names

    bad = tmp_path / "people.csv"
    bad.write_text("name,age\nx,1\n")
    page.import_files([bad])
    assert "Could not import people.csv" in win.toaster.text.text()

    imported = next(r for r in e.library.list() if r.file_name == "reimported.csv")
    win.open_review(imported.id)
    rv = win.review
    assert rv.parsed is not None and rv.parsed.n == 2500
    assert any("MARK Event 1" in rv.events.item(i).text() for i in range(rv.events.count()))
    rv.set_zoom(type(rv.full)(5, 15))
    assert rv.whole_btn.isEnabled() and all(b.isEnabled() for b in rv.range_btns)
    win.grab()
    rv._replay()
    assert e.snapshot().source_kind == "replay"


def test_hardware_check_from_the_connection_page(win):
    win.open_settings("connection")
    page = win.settings_screen.pages["connection"]
    page.refresh(win.engine.snapshot(), force=True)
    assert not page.check.isVisibleTo(page)  # nothing to check until a device is connected
    win.engine.connect("simulator")
    advance(win, 2)
    hc = page.check
    assert hc.isVisibleTo(page)
    hc.run_btn.click()
    advance(win, 11)
    assert hc.verdict.isVisible()
    labels = {hc.table.item(i, 1).text(): hc.table.cellWidget(i, 0).findChild(type(hc.verdict)).text() for i in range(hc.table.rowCount())}
    assert labels["Sample rate"] == "PASS" and labels["Dropped samples"] == "PASS"


def test_every_screen_paints_in_both_themes(win):
    e = win.engine
    e.connect("simulator")
    advance(win, 3)
    for pref in ("dark", "light"):
        e.update_settings(theme=pref)
        win._tick()
        win.show_monitor()
        win.monitor.show_drawer()
        win.grab()
        win.monitor.drawer.hide()
        win.monitor.trend.tabs.button(1).click()
        advance(win, 1)
        win.grab()
        for tab in ("connection", "calibration", "alarms", "data", "display"):
            win.open_settings(tab)
            advance(win, 0.3)
            win.grab()


def test_sample_session_replays_through_the_window(win):
    from co2response.storage.session_file import read_session

    s = read_session(ROOT / "sample-data" / "synthetic_session.csv")
    assert win.engine.connect("replay", session=s, file_name="synthetic_session.csv", speed=10)
    advance(win, 19)
    assert win.engine.snapshot().replay_at_end  # the whole recording played, and it stays on the monitor
    assert len(win.engine.breaths) >= 30
    # the recording's markers are replayed, so the test is split and fitted as it was live
    assert [m.label for m in win.engine.markers] == ["Baseline", "CO2 rebreathing started", "End of test"]
    assert win.engine.snapshot().test.phase == "ended"


def test_simulation_panel_sets_the_monitor_and_graphs_enlarge(win):
    from co2response.sim.controls import SLIDERS, slider_index

    m, e = win.monitor, win.engine
    win._tick()
    assert not m.sim.isVisible()
    m.k_sim.click()
    assert m.sim.isVisible() and m.sim.start_box.isVisible()  # the simulator is not running yet
    m.sim.sit_buttons["hypoventilation"].click()  # starts it with the situation's values
    advance(win, 45)
    assert e.snapshot().source_kind == "simulator"
    assert m.tiles["rr"].value == "6.0"
    assert 60 <= int(m.tiles["etco2"].value) <= 66
    assert e.alarms.is_active("co2High")
    assert m.sim.set_labels["rr"].text() == "6" and m.sim.mon_labels["rr"].text() == "6"
    assert m.sim.sit_buttons["hypoventilation"].isChecked() and not m.sim.start_box.isVisible()

    # the speed slider runs simulated time faster; it is not a change to the situation
    m.sim.sliders["speed"].slider.setValue(slider_index(SLIDERS["speed"], 5))
    assert e.settings.sim.speed == 5 and not e.settings.sim.adjusted
    win._tick()
    assert "5× speed" in win.header.status.text()

    # a slider changes the running simulator; the monitor follows (at 5×, in a few seconds)
    m.sim.sliders["rr"].slider.setValue(slider_index(SLIDERS["rr"], 20))
    assert e.settings.sim.rr == 20 and e.settings.sim.adjusted
    win._tick()
    assert "(adjusted)" in m.sim.current.text()
    advance(win, 6)
    assert m.tiles["rr"].value == "20.0"
    m.sim.switches["apnea"].setChecked(True)
    advance(win, 25)
    assert e.alarms.is_active("apnea")

    # enlarging a graph hides the others; Esc brings them back
    m.sweeps["co2"].expand.click()
    assert m.focus == "co2" and m.sweeps["co2"].isVisible()
    assert not m.sweeps["flow"].isVisible() and not m.trend.isVisible()
    win.grab()
    win._escape()
    assert m.focus is None and m.sweeps["flow"].isVisible() and m.trend.isVisible()
    m.trend.expand.click()
    assert m.focus == "trend" and not m.rows.isVisible() and m.trend.isVisible()
    m.trend.expand.click()
    assert m.focus is None and m.rows.isVisible()
    m.k_sim.click()
    assert not m.sim.isVisible()
    win.open_settings("connection")
    win.open_simulation()
    assert win.stack.currentWidget() is m and m.sim.isVisible()


def test_test_keys_run_a_rebreathing_test_and_a_click_takes_a_breath_out(win):
    m, e = win.monitor, win.engine
    e.connect("simulator")
    advance(win, 12)
    tr = m.trend
    assert tr.k_baseline.isEnabled() and tr.k_start.isEnabled() and not tr.k_end.isEnabled()
    assert "No test running" in tr.test_text.toolTip()
    tr.k_baseline.click()
    advance(win, 30)
    assert tr.test_text.toolTip().startswith("BASELINE 0:30")
    tr.k_start.click()
    e.set_sim(scenario="co2Ramp")
    advance(win, 60)
    assert tr.test_text.toolTip().startswith("REBREATHING 1:00") and tr.k_end.isEnabled() and not tr.k_start.isEnabled()
    tr.tabs.button(1).click()
    advance(win, 1)
    n_fit, n_skip = tr.resp_points.data.size, tr.resp_skip.data.size
    assert n_fit >= 5 and n_skip >= 5 and tr.resp_base.data.size >= 5
    # a click on a fitted breath takes it out of the fit; a click on its cross puts it back
    tr._point_clicked(tr.resp_points, tr.resp_points.points()[:1])
    advance(win, 0.3)
    assert tr.resp_out.data.size == 1 and "1 excluded by hand" in tr.meta.toolTip()
    tr._point_clicked(tr.resp_out, tr.resp_out.points()[:1])
    advance(win, 0.3)
    assert tr.resp_out.data.size == 0
    tr.k_end.click()
    advance(win, 2)
    assert tr.test_text.toolTip().startswith("TEST ENDED") and not tr.k_end.isEnabled()
    assert [mk.label for mk in e.markers] == ["Baseline", "Rebreathing", "End of test"]
    win.grab()


def test_trend_tab_plots_mv_and_rr_and_shows_both_co2_limits(win):
    m, e = win.monitor, win.engine
    e.connect("simulator")
    advance(win, 30)
    tr = m.trend
    tr.tabs.button(0).click()
    advance(win, 1)
    assert tr.stop_line.isVisible() and tr.stop_line.value() == 65 and tr.high_line.value() == 60
    assert m.tiles["etco2"].limits[0] == "60 / 65"
    # behind the EtCO2 dots, the CO2 waveform: every breath rises to its dot and falls back
    xs, ys = tr.trace.getData()
    dots = tr.points.getData()[1]
    assert tr.trace.isVisible() and len(dots) >= 5 and len(xs) > 20 * len(dots)
    assert ys.min() < 5 and ys.max() >= dots.max() - 1 and "CO2 waveform" in tr._meta_text
    for series, text, lo, hi in (("mv", "MV TREND", 6.5, 8.5), ("rr", "RR TREND", 14, 16)):
        e.update_settings(trend_series=series)
        advance(win, 1)
        assert tr.tabs.button(0).text() == text
        assert not tr.high_line.isVisible() and not tr.stop_line.isVisible()
        ys = tr.points.getData()[1]
        assert len(ys) >= 4 and lo < ys[-1] < hi
        win.grab()
    e.update_settings(trend_series="etco2")
    advance(win, 1)
    assert tr.tabs.button(0).text() == "ETCO2 TREND" and tr.high_line.isVisible()


def test_settings_forms_come_from_the_shared_field_lists(win):
    from co2response.forms import ALARM_FIELDS, PROCESSING_FIELDS, TEST_FIELDS

    e = win.engine
    win.open_settings("alarms")
    form = win.settings_screen.pages["alarms"].form
    assert set(form.controls) == {f.name for f in ALARM_FIELDS}
    # the stop limit: a switch, and its number while it is on
    form.switches["stop"].setChecked(False)
    assert e.settings.alarms.stop_mm_hg is None and not form.controls["stop"].isVisibleTo(form)
    form.switches["stop"].setChecked(True)
    assert e.settings.alarms.stop_mm_hg == 65
    form.controls["stop"].setText("62")
    form.controls["stop"]._commit()
    assert e.settings.alarms.stop_mm_hg == 62
    form.controls["high"].setText("64")
    form.controls["high"]._commit()
    assert (e.settings.alarms.high_mm_hg, e.settings.alarms.stop_mm_hg) == (64, 64)  # stop is never below the warning

    win.open_settings("display")
    proc = win.settings_screen.pages["display"].proc_form
    assert set(proc.controls) == {f.name for f in PROCESSING_FIELDS}
    proc.controls["co2delay"].setText("800")
    proc.controls["co2delay"]._commit()
    assert e.pipeline.co2_delay_sec == pytest.approx(0.8)

    win.open_settings("data")
    page = win.settings_screen.pages["data"]
    assert set(page.test_form.controls) == {f.name for f in TEST_FIELDS}
    page.test_form.controls["weight"].setText("61.5")
    page.test_form.controls["weight"]._commit()
    assert e.settings.test.weight_kg == 61.5
    page.test_form.controls["weight"].setText("")
    page.test_form.controls["weight"]._commit()
    assert e.settings.test.weight_kg is None
    advance(win, 0.3)
    win.grab()


def saved_sessions(e, n_pilot=1):
    """Sessions in the library, each with its own file, study code, start and length."""
    import shutil

    from co2response.storage.library import SessionRecord

    lib = e.library
    lib.folder.mkdir(parents=True, exist_ok=True)
    rows = [("STUDY-01", 1_765_300_000_000, 180, "complete"), ("STUDY-01", 1_765_300_600_000, 42, "interrupted"), ("STUDY-01", 1_765_301_200_000, 300, "imported")]
    rows += [("PILOT", 1_765_290_000_000 + i * 60_000, 95, "complete") for i in range(n_pilot)]
    for i, (study, started, dur, status) in enumerate(rows):
        name = f"co2r_{study}_{i}.csv"
        shutil.copyfile(ROOT / "sample-data" / "synthetic_session.csv", lib.folder / name)
        lib.put(SessionRecord(f"s{i}", name, study, started, started + dur * 1000, status, "Recorded", 1000 + i, started + dur * 1000, {"duration_s": dur, "breaths": dur // 4}))
    e.library_changed()


def test_the_recordings_page_uses_the_width_and_finds_sessions(win, qtbot):
    from PySide6.QtWidgets import QApplication

    from co2response.ui.settings.data import ACTIONS, BREATHS, FILE, STARTED, STUDY
    from co2response.ui.widgets import size_text

    e = win.engine
    saved_sessions(e)
    win.resize(2000, 1100)
    win.open_settings("data")
    page = win.settings_screen.pages["data"]
    QApplication.processEvents()
    page.refresh(e.snapshot(), force=True)
    t = page.table

    def column(c):
        return [t.item(i, c).text() for i in range(t.rowCount())]

    def fits():
        shown = [c for c in range(t.columnCount()) if not t.isColumnHidden(c)]
        return sum(t.columnWidth(c) for c in shown) <= t.viewport().width() and ACTIONS in shown

    # a wide window: the form beside the sessions, every column (and every button) in view
    assert page.width() > 1500 and page._side_by_side
    assert page.rec_card.geometry().right() < page.list_card.geometry().left()
    widths = f"room {t.viewport().width()}, page {page.width()}, columns " + ", ".join(
        f"{t.horizontalHeaderItem(c).text()!r} {t.columnWidth(c)}/{t.sizeHintForColumn(c)}/{t.horizontalHeader().sectionSizeHint(c)}" for c in range(t.columnCount())
    )
    assert fits() and not t.isColumnHidden(FILE), widths
    assert page.list_card.meta.text().startswith("4 sessions · ")
    assert column(STUDY) == ["STUDY-01", "STUDY-01", "STUDY-01", "PILOT"]  # newest first
    assert column(STARTED)[0].endswith(":00:00") or len(column(STARTED)[0]) == len("09 Dec 2026 12:30:53")  # to the second
    for b in t.cellWidget(0, ACTIONS).findChildren(type(page.rec_btn)):
        assert b.width() >= b.sizeHint().width()  # no button squeezed

    # sort by a column, the other way on a second click
    page._sort_by(STUDY)
    assert column(STUDY)[0] == "PILOT"
    page._sort_by(STUDY)
    assert column(STUDY)[0] == "STUDY-01"
    page._sort_by(BREATHS)
    assert column(BREATHS) == ["75", "45", "23", "10"]  # most first

    # filter by study code, file, date or status
    page.filter.setText("pilot")
    assert t.rowCount() == 1 and t.item(0, FILE).text() == "co2r_PILOT_3.csv"
    page.filter.setText("recovered")
    assert t.rowCount() == 1 and t.item(0, BREATHS).text() == "10"
    page.filter.setText("nothing like this")
    assert t.rowCount() == 0 and not t.isVisibleTo(page) and "No sessions match" in page.empty.text()
    page.filter.clear()
    assert t.rowCount() == 4

    # a double click opens the session
    opened = []
    win.open_review = opened.append
    t.cellDoubleClicked.emit(0, STUDY)
    assert opened == [page.row_ids[0]]

    # narrower windows: one above the other; the file name goes, then the study code (both in
    # the tooltip), and the buttons stay in view
    for width in (1366, 1100):  # 1100: about as narrow as the window goes
        win.resize(width, 700)
        QApplication.processEvents()
        page.refresh(e.snapshot(), force=True)
        assert not page._side_by_side and page.rec_card.geometry().bottom() < page.list_card.geometry().top()
        assert fits() and not (t.isColumnHidden(STUDY) and not t.isColumnHidden(FILE)), width
        assert t.isColumnHidden(FILE) == (width < 1366), width
    assert t.item(0, BREATHS).toolTip().startswith("co2r_") and "study STUDY-01" in t.item(0, BREATHS).toolTip()
    assert size_text(63.03e9) == "63.0 GB" and size_text(17.5e6) == "17.5 MB"


def test_a_recording_in_the_list_counts_up_without_building_the_list_again(win):
    from co2response.ui.settings.data import ACTIONS, LENGTH

    e = win.engine
    saved_sessions(e)
    e.connect("simulator")
    advance(win, 1)
    win.toggle_recording()
    win.open_settings("data")
    page = win.settings_screen.pages["data"]
    advance(win, 3)
    row = page._recording_row
    assert row is not None and "Recording" in page.rec_text.text() and page.rec_btn.text() == "Stop and save file"
    buttons, before = page.table.cellWidget(row, ACTIONS), page.table.item(row, LENGTH).text()
    advance(win, 5)
    assert page.table.cellWidget(row, ACTIONS) is buttons  # the same row widgets: nothing rebuilt
    assert page.table.item(row, LENGTH).text() != before
    win.toggle_recording()
    advance(win, 0.5)
    assert page._recording_row is None and page.list_card.meta.text().startswith("5 sessions")


def test_review_shows_the_response_and_saves_the_report(win, tmp_path, monkeypatch):
    import pypdf
    from PySide6.QtWidgets import QFileDialog

    e = win.engine
    rec, _ = e.library.import_file(ROOT / "sample-data" / "synthetic_session.csv")
    e.library_changed()
    win.open_review(rec.id)
    rv = win.review
    from co2response.ui.widgets import Stat

    stats = {st.k.text(): st.v.text() for st in rv.findChildren(Stat)}
    assert stats["CO2 RESPONSE"].startswith("slope 0.29 L/min/mmHg, r 1.00") and stats["BASELINE"].startswith("EtCO2 38.0 mmHg")
    out = tmp_path / "report.pdf"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **k: (str(out), ""))
    from co2response.ui.settings.data import export_report

    # a click on a fitted breath takes it out of the fit and saves that in the session file
    n_fit = rv.resp.fitted.data.size
    assert n_fit >= 15 and rv.resp.base.data.size >= 6 and "Click a breath" in rv.resp_note.text()
    key = rv.resp.fitted.points()[2].data()
    rv.resp.point_clicked(rv.resp.fitted, rv.resp.fitted.points()[2:3])
    assert rv.resp.fitted.data.size == n_fit - 1 and rv.resp.out.data.size == 1
    assert f"BREATH_EXCLUDED {key:g} manual" in e.library.text(rec.id).splitlines()[-1]
    assert "1 excluded by hand" in rv.resp_note.text() and f"(n {n_fit - 1})" in {st.k.text(): st.v.text() for st in rv.findChildren(Stat)}["CO2 RESPONSE"]
    win.open_review(rec.id)  # it is still out when the session is opened again
    rv = win.review
    assert rv.resp.out.data.size == 1
    rv.resp.point_clicked(rv.resp.out, rv.resp.out.points()[:1])  # and a click on its cross puts it back
    assert rv.resp.out.data.size == 0 and "BREATH_INCLUDED" in e.library.text(rec.id).splitlines()[-1]
    export_report(win, rec.file_name, rv.parsed)
    pdf = pypdf.PdfReader(str(out))
    text = pdf.pages[0].extract_text()
    assert len(pdf.pages) == 3 and "Response slope" in text and "RESEARCH USE ONLY" in text
    assert "Every second" in pdf.pages[1].extract_text()  # the 3-minute sample: a page for every 2 minutes


def test_a_long_recording_opens_in_steps_while_the_monitor_keeps_running(win, qtbot, monkeypatch):
    e = win.engine
    rec, _ = e.library.import_file(ROOT / "sample-data" / "synthetic_session.csv")
    monkeypatch.setattr(type(e.library), "BIG_SESSION_BYTES", 100_000)  # treat the sample as a long recording
    polls = []
    win.poll_timer.timeout.connect(lambda: polls.append(1))
    win.poll_timer.start()  # the monitor's own 20 ms timer
    win.open_review(rec.id)
    rv = win.review
    assert rv.parsed is None and polls == []  # not parsed in one go
    qtbot.waitUntil(lambda: rv.parsed is not None, timeout=30_000)
    win.poll_timer.stop()
    assert rv.parsed.n > 17900 and len(rv.plots) == 3 and not rv.opening.isVisible()
    assert len(polls) >= 1  # the monitor was polled while the file was being read
    # a file that has gone shows why instead of a blank screen
    e.library.path(rec).unlink()
    win.open_review(rec.id)
    qtbot.wait(300)
    assert win.review.parsed is None and not hasattr(win.review, "plots")


def test_a_whole_simulated_test_from_the_panel_fills_the_trends_and_the_response_plot(win):
    m, e = win.monitor, win.engine
    win._tick()
    m.k_sim.click()
    m.sim.sliders["speed"].slider.setValue(10 - 1)  # 10x: the slider counts from 1
    assert e.settings.sim.speed == 10
    m.sim.switches["record_tests"].setChecked(True)
    assert e.settings.sim.record_tests and not e.settings.sim.adjusted
    m.sim.sit_buttons["test_normal"].click()
    advance(win, 1)
    assert m.sim.progress.isVisible() and m.sim.progress.text().startswith("Whole test: baseline")
    assert m.trend.test_text.toolTip().startswith("BASELINE 0:1")  # the test's timer runs on the simulated clock
    for _ in range(60):
        advance(win, 1)
        if e._sim_test is None:
            break
    assert e._sim_test is None and not m.sim.progress.isVisible()
    tr = m.trend
    assert tr.test_text.toolTip().startswith("TEST ENDED after")
    # every graph has the test in it: the three trends, and the response plot with its line
    tr.tabs.button(0).click()
    for series, top in (("etco2", 64), ("mv", 12), ("rr", 18)):
        e.update_settings(trend_series=series)
        advance(win, 0.3)
        assert max(tr.points.getData()[1]) > top, series
    assert len(tr.marker_lines) == 3
    tr.tabs.button(1).click()
    advance(win, 0.3)
    assert tr.resp_points.data.size >= 20 and tr.resp_base.data.size >= 6 and tr.resp_skip.data.size >= 5
    assert len(tr.resp_fit.getData()[0]) == 2 and "slope 0." in tr.meta.toolTip()
    # recorded, so the review and the report have it too
    rec = e.library.list()[0]
    assert rec.status == "complete" and rec.stats["markers"] == 3
    win.open_review(rec.id)
    from co2response.ui.widgets import Stat

    stats = {st.k.text(): st.v.text() for st in win.review.findChildren(Stat)}
    assert stats["CO2 RESPONSE"].startswith("slope 0.")
    win.grab()


def test_emergency_stop_key_ends_the_test(win):
    m, e = win.monitor, win.engine
    e.connect("simulator")
    advance(win, 5)
    tr = m.trend
    assert not tr.k_emergency.isEnabled()
    tr.k_start.click()
    advance(win, 2)
    assert tr.k_emergency.isEnabled()
    tr.k_emergency.click()
    advance(win, 1)
    assert not tr.k_emergency.isEnabled() and e.markers[-1].label == "End of test (emergency stop)"
    assert tr.test_text.toolTip().startswith("TEST ENDED")
    # the valve switch is one of the alarm settings, built from the shared field list
    win.open_settings("alarms")
    form = win.settings_screen.pages["alarms"].form
    form.controls["autovalve"].setChecked(True)
    assert e.settings.alarms.auto_valve
    win.show_monitor()
    tr.k_start.click()
    advance(win, 1)
    assert e.source.core.valve_to_bag and "valve to the bag" in tr.test_text.toolTip()
    tr.k_end.click()
    advance(win, 1)
    assert not e.source.core.valve_to_bag


def test_a_labchart_export_is_imported_from_the_data_page(win, tmp_path):
    import sys

    sys.path.insert(0, str(ROOT / "tests"))
    from test_labchart import export

    from co2response.storage.session_file import read_session
    from co2response.ui.widgets import Stat

    src = tmp_path / "chop-patient-x.txt"
    src.write_text(export(read_session(ROOT / "sample-data" / "synthetic_session.csv")), encoding="utf-8")
    win.open_settings("data")
    page = win.settings_screen.pages["data"]
    page.import_files([src])
    rec = win.engine.library.list()[0]
    assert rec.file_name == "chop-patient-x.csv" and rec.source.startswith("Imported · LabChart import")
    win.open_review(rec.id)
    stats = {st.k.text(): st.v.text() for st in win.review.findChildren(Stat)}
    assert stats["CO2 RESPONSE"].startswith("slope 0.") and stats["BASELINE"].startswith("EtCO2 38.")
    assert win.review.resp.fitted.data.size >= 15


def test_header_shows_how_long_the_program_has_run_and_the_test_time(win):
    e, tr = win.engine, win.monitor.trend
    e.connect("simulator")
    advance(win, 30)
    assert win.header.runtime.text().startswith("Running 00:00:") and "TEST" not in win.header.runtime.text()
    tr.k_baseline.click()
    advance(win, 20)
    tr.k_start.click()
    advance(win, 75)
    text = win.header.runtime.text()
    assert "Running 00:02:" in text or "Running 00:01:" in text  # the program's time keeps counting
    assert "REBREATHING TEST 1:" in text  # and the test's own time, from when the valve was turned


def test_replay_bar_and_continuing_a_recording_from_the_review(win, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QFileDialog, QPlainTextEdit

    e, m = win.engine, win.monitor
    rec, _ = e.library.import_file(ROOT / "sample-data" / "synthetic_session.csv")
    e.library_changed()
    win.open_review(rec.id)
    rv = win.review
    # the in-depth analysis is on the review screen, and exports as two CSV files
    box = rv.findChild(QPlainTextEdit)
    assert box is not None and "RESPONSE" in box.toPlainText() and "Ti/Ttot" in box.toPlainText()
    out = tmp_path / "x_analysis.csv"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **k: (str(out), ""))
    rv._export_analysis()
    assert out.read_text().startswith("section,metric,value,unit,note") and (tmp_path / "x_breath_detail.csv").exists()

    # no replay controls during a live or simulated test
    e.connect("simulator")
    advance(win, 2)
    win._tick()
    assert not m.replay_bar.isVisible() and not e.can_pause and not e.set_paused(True)
    e.disconnect()

    # a recorded file: the bar under the waveforms, the whole recording, pause and play, speed, close
    win.open_review(rec.id)
    win.review._replay()
    advance(win, 5)
    win._tick()
    bar = m.replay_bar
    assert bar.isVisible() and "REPLAY" in bar.text.text() and "/ 3:00" in bar.text.text()
    bar.play.click()
    win._tick()
    assert e.paused and "PAUSED" in bar.text.text() and "Play" in bar.play.text()
    advance(win, 5)
    assert e.snapshot().replay_pos_s == pytest.approx(5, abs=0.3)  # paused: it stays put
    bar.play.click()
    assert not e.paused
    bar.speed.group.button(4).click()  # 10x
    assert e.snapshot().replay_speed == 10
    # the timeline: drag to the middle of the recording
    bar.timeline.setValue(500)
    bar._seek()
    advance(win, 0.5)
    assert 85 <= e.snapshot().replay_pos_s <= 100
    # back to the start: the monitor starts again from the beginning
    bar.restart.click()
    advance(win, 0.2)
    assert e.snapshot().replay_pos_s < 5 and len(e.trend) <= 2
    # show all: the whole recording, every breath and marker, stays on the monitor
    bar.whole.click()
    advance(win, 1)
    win._tick()
    s = e.snapshot()
    assert s.replay_at_end and "END OF RECORDING" in bar.text.text() and bar.timeline.value() == 1000
    assert len(e.trend) == 48 and [mk.label for mk in e.markers] == ["Baseline", "CO2 rebreathing started", "End of test"]
    assert not m.overlay.isVisible()  # the whole recording stays visible, not hidden by the connect card
    bar.stop.click()
    win._tick()
    assert not bar.isVisible()

    # continue recording the session: a new file, the old breaths back on the monitor
    win.open_review(rec.id)
    win.review._resume()
    assert e.recorder.active and e.recorder.file_name.endswith("_resumed.csv") and len(e.trend) >= 40
    assert win.stack.currentWidget() is m
    assert e.stop_recording().path.name.endswith("_resumed.csv")


def test_a_typed_alarm_limit_is_in_effect_without_pressing_enter(win, qtbot):
    from PySide6.QtCore import Qt

    from co2response.ui.alarm_form import AlarmForm

    e = win.engine
    form = AlarmForm(e)
    qtbot.addWidget(form)
    form.show()
    box = form.controls["high"]
    box.setFocus()
    box.selectAll()
    qtbot.keyClicks(box, "1")  # half-typed and outside the range (5 to 150): not applied
    qtbot.wait(box.LIVE_MS + 200)
    assert e.settings.alarms.high_mm_hg != 1
    qtbot.keyClicks(box, "5")
    qtbot.wait(box.LIVE_MS + 200)
    assert e.settings.alarms.high_mm_hg == 15  # applied while the box still has focus
    assert box.text() == "15"
    qtbot.keyClick(box, Qt.Key.Key_Return)
    assert e.settings.alarms.high_mm_hg == 15


# ------------------------------------------------------------------ updating from inside the app


def test_a_newer_version_shows_an_update_button_and_settings_says_so(win):
    from co2response import __version__

    assert not win.header.update_btn.isVisibleTo(win)
    win.set_update_available("v99.0.0")
    assert win.header.update_btn.isVisibleTo(win) and win.header.update_btn.text() == "Update to v99.0.0"
    win.open_settings("display")
    win._tick()
    page = win.settings_screen.pages["display"]
    assert f"This is CO2-Response {__version__} (copy of the repository). Version v99.0.0 is out." == page.update_status.text()
    assert page.update_button.text() == "Update to v99.0.0…" and page.update_button.isEnabled()
    win.set_update_available(None)
    win._tick()
    assert not win.header.update_btn.isVisibleTo(win) and page.update_button.text() == "Check for updates…"
    assert "is out" not in page.update_status.text()


def test_update_now_never_during_a_recording_and_restarts_after_closing(win, monkeypatch):
    from co2response.ui import updates

    asked = []
    monkeypatch.setattr(updates, "prepare_update", lambda parent=None: asked.append(1) or "the job")
    win.engine.connect("simulator")
    win.toggle_recording()
    win.update_now()
    assert asked == [] and "never updates during a recording" in win.toaster.text.text()
    win.open_settings("display")
    win._tick()
    assert not win.settings_screen.pages["display"].update_button.isEnabled()
    win.toggle_recording()
    win.update_now()
    assert asked == [1] and win.pending_update == "the job" and not win.isVisible()  # closed: ui.app.run installs it and starts again


def test_update_now_asks_first_and_says_when_it_is_up_to_date(qtbot, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    from co2response.ui import updates

    class Job:
        kind, tag, total, done, ready, message = "app", None, 0, 0, False, "CO2-Response 0.1 is up to date."

        def __init__(self, ready):
            self.ready = ready
            self.tag = "v9.0.0" if ready else None

        def prepare(self):
            return self.ready

        def cancel(self):
            pass

    told = []
    monkeypatch.setattr(QMessageBox, "information", lambda parent, title, text: told.append(text))
    assert updates.prepare_update(None, Job(False)) is None and told == ["CO2-Response 0.1 is up to date."]
    questions = []
    job = Job(True)
    assert updates.prepare_update(None, job, ask=lambda title, text: questions.append(text) or True) is job
    assert "v9.0.0 is downloaded" in questions[0] and "restart now?" in questions[0]
    told.clear()
    assert updates.prepare_update(None, job, ask=lambda title, text: False) is None
    assert "installs the next time" in told[0]  # standalone: it stays downloaded for the next close or start


def test_after_closing_the_update_is_installed_and_the_app_started_again(qtbot, monkeypatch):
    from types import SimpleNamespace

    from co2response import updater
    from co2response.ui import app as ui_app
    from co2response.ui import updates

    job = SimpleNamespace(kind="pip", tag="v9.0.0", installed=False, message="")

    def install():
        job.installed, job.message = True, "Updated: CO2-Response 9.0.0."

    job.install = install
    started = []
    monkeypatch.setattr(updater, "launch_args", ["--sim"])
    monkeypatch.setattr(updater, "restart", lambda cmd, platform=None, console=False: started.append(cmd) or 0)
    assert updates.install_update(job) and job.installed
    job.installed = False
    assert ui_app.restart_with_update(job) == 0
    assert started == [[sys.executable, "-m", "co2response", "--sim"]]
