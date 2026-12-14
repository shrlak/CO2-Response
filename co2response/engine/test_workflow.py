"""The rebreathing test: its markers and phases, a whole simulated test, and the
MV-against-EtCO2 response (which breaths are fitted, excluded or cleared).

Part of ``MonitorEngine`` (``engine/monitor.py``); it uses the engine's state.
"""

from __future__ import annotations

from ..jsfmt import iso_ms
from ..processing.metrics import (
    BASELINE_LABEL,
    EMERGENCY_LABEL,
    END_LABEL,
    REBREATHING_LABEL,
    CO2Response,
    TestWindow,
    co2_response,
    co2_response_summary,
    marker_kind,
    stability,
    test_window,
)
from ..sim.controls import (
    TEST_BASELINE_SEC,
    TEST_REACTION_SEC,
    TEST_RECOVERY_SEC,
)
from ..sources.simulator import SimulatorSource
from .common import (
    Marker,
    TestState,
    _mss,
    sim_clipping,
)


class RebreathingTest:
    """The rebreathing test and its response, for ``MonitorEngine``."""

    def _start_sim_test(self) -> None:
        """Baseline now; ``_run_sim_test`` turns the "valve", ends the test at the stop
        alarm (or when the CO2 stops rising) and stops after the recovery. Everything is
        timed on the simulated clock, so it runs faster with the simulation's speed."""
        own = self.settings.sim.record_tests and not self.recorder.active
        if own:
            self.start_recording()
        self.start_baseline()
        self._sim_test = {"step": "baseline", "t": None, "due": None, "own_recording": own}

    def _sim_patch(self, **patch) -> None:
        """Change the running simulation as part of a whole test (it stays "not adjusted")."""
        self.set_sim(preset=self.settings.sim.preset, **patch)

    def _end_sim_test(self, why: str = "") -> None:
        st, self._sim_test = self._sim_test, None
        if st is None:
            return
        if st["own_recording"] and self.recorder.active:
            self.stop_recording()
        if why:
            self._add_log(f"Simulated test stopped: {why}")

    def _run_sim_test(self) -> None:
        st = self._sim_test
        if st is None:
            return
        src = self._source
        if not isinstance(src, SimulatorSource) or self._last is None:
            if src is None or not isinstance(src, SimulatorSource):
                self._end_sim_test("the simulator is no longer running")
            return
        t = self._last.t_sec  # simulated seconds
        if st["t"] is None:
            st["t"] = t
        phase = self.test_window()
        rebreathing = phase.start is not None and phase.end is None
        if st["step"] == "baseline":
            if rebreathing:  # the operator pressed Start rebreathing first
                st.update(step="rebreathing", t=t, due=None)
                self._sim_patch(ramp=True)
            elif t - st["t"] >= TEST_BASELINE_SEC:
                self.start_rebreathing()
                self._sim_patch(ramp=True)
                st.update(step="rebreathing", t=t, due=None)
        elif st["step"] == "rebreathing":
            if not rebreathing:  # the operator pressed End test
                self._sim_patch(ramp=False)
                st.update(step="recovery", t=t)
                return
            p = src.core.model.params
            done = self.alarms.is_active("co2Stop") or self.alarms.is_active("testTime") or src.core.model.target_etco2 >= p.ramp_max_mm_hg - 0.01
            if done and st["due"] is None:
                # the "operator" takes a moment to turn the valve back (a few breaths at the top
                # when it is the CO2 itself that stopped rising)
                st["due"] = t + (TEST_REACTION_SEC if self.alarms.is_active("co2Stop") else 4 * TEST_REACTION_SEC)
            if st["due"] is not None and t >= st["due"]:
                self.end_test()
                self._sim_patch(ramp=False)
                st.update(step="recovery", t=t)
        elif st["step"] == "recovery" and t - st["t"] >= TEST_RECOVERY_SEC:
            res = self.co2_response()
            self._add_log("Simulated test finished: " + co2_response_summary(res, lambda v, d: f"{v:.{d}f}"))
            self._end_sim_test()

    def sim_test_text(self) -> str:
        """Where a whole simulated test stands, for the simulation panel ("" if none runs)."""
        st = self._sim_test
        if st is None:
            return ""
        el = self._last.t_sec - st["t"] if self._last is not None and st["t"] is not None else 0.0
        rec = " · recording" if st["own_recording"] else ""
        if st["step"] == "baseline":
            return f"Whole test: baseline {_mss(el)} of {_mss(TEST_BASELINE_SEC)}, then the valve is turned{rec}"
        if st["step"] == "rebreathing":
            return f"Whole test: rebreathing {_mss(el)}, until the stop alarm{rec}"
        return f"Whole test: ended; recovery {_mss(el)} of {_mss(TEST_RECOVERY_SEC)}{rec}"

    def sim_expected(self) -> dict[str, float] | None:
        """What the running simulator is producing now (for comparing with the
        monitor's numbers), or None when the simulator is not the source."""
        if not isinstance(self._source, SimulatorSource):
            return None
        core = self._source.core
        exp = core.model.expected()
        exp["clipping"] = sim_clipping(core, exp)
        return exp

    def add_marker(self, label: str | None = None) -> Marker:
        mid = self._marker_id
        self._marker_id += 1
        m = Marker(mid, self.clock(), (label or "").strip() or f"Event {mid}")
        self.markers.append(m)
        if len(self.markers) > 2000:
            del self.markers[:500]
        self.trend_version += 1
        self.recorder.event(m.t, f"MARK {m.label}")
        self._add_log(f"Marker: {m.label}")
        self._sync_phase()
        if marker_kind(m.label) != "start" and self.alarms.is_active("testTime"):
            self.alarms.set_condition("testTime", False, m.t, "medium", "")
        return m

    def rename_marker(self, mid: int, label: str) -> None:
        m = next((x for x in self.markers if x.id == mid), None)
        if m is None or label.strip() == m.label:
            return
        m.label = label.strip() or m.label
        self.trend_version += 1
        self.recorder.event(self.clock(), f"MARK_RENAMED {mid} {m.label}")
        self._sync_phase()

    def test_window(self) -> TestWindow:
        """The latest test's baseline, rebreathing and end times (wall seconds)."""
        return test_window((m.t / 1000, m.label) for m in self.markers)

    def rebreathing_start(self) -> float | None:
        """Wall-clock seconds of the marker that started the latest rebreathing
        (e.g. "Rebreathing", "CO2 rebreathing started"), or None if there is none."""
        return self.test_window().start

    def _sync_phase(self) -> None:
        """Tell the pipeline whether the bag gas is in the pneumotach right now."""
        w = self.test_window()
        self.pipeline.rebreathing = w.start is not None and w.end is None

    def time_scale(self) -> float:
        """Seconds of the subject's time per second on the wall clock: 1 for a live
        device; the speed of a simulation or a replay running faster than real time.
        The test's own times (the baseline minute, the seconds left out of the fit,
        the rebreathing timer and its limit) are in the subject's time."""
        src = self._source
        if isinstance(src, SimulatorSource):
            return src.run_speed
        return 1.0  # a replay runs the engine on the recording's own time

    def test_state(self, now: float | None = None) -> TestState:
        now = self.clock() if now is None else now
        w = self.test_window()
        t = now / 1000
        k = self.time_scale()
        limit = self.settings.alarms.rebreathing_max_sec
        rec = "" if self.recorder.active else " · NOT RECORDING"
        if w.start is None:
            if w.baseline is None:
                return TestState("idle", w, text="No test running. Press Start baseline once the subject is on the mouthpiece.")
            recent = [(q.etco2, q.mv_breath) for q in self.trend if q.t >= max(w.baseline, t - 60 / k) and q.quality == "ok" and not q.excluded]
            ok, why = stability(recent)
            el = (t - w.baseline) * k
            text = f"BASELINE {_mss(el)} · {'steady' if ok else 'settling'} ({why} in the last minute){rec}"
            return TestState("baseline", w, el, 0.0, ok, why, text)
        if w.end is None:
            el = (t - w.start) * k
            lim = f" of {_mss(limit)}" if limit > 0 else ""
            valve = ""
            if self.valve_available() and self.settings.alarms.auto_valve:
                valve = " · valve to the bag" if self._valve else " · VALVE ON ROOM AIR"
            stage, stage_text = self._rebreathing_stage(el, now)
            return TestState("rebreathing", w, el, limit, text=f"REBREATHING {_mss(el)}{lim}{stage_text}{valve}{rec}", stage=stage)
        el = (w.end - w.start) * k
        return TestState("ended", w, el, limit, text=f"TEST ENDED after {_mss(el)} of rebreathing")

    def _rebreathing_stage(self, el: float, now: float) -> tuple[str, str]:
        """Which part of the start of rebreathing this is: the calibration (the first
        breaths and seconds, watched and not fitted), the rest of the seconds left out of
        the fit, or the response being recorded. Returns (stage, text for the status line)."""
        te = self.settings.test
        res = self.co2_response()
        calibrating = (te.calibration_breaths > 0 or te.calibration_sec > 0) and (res.calibration_end is None or now / 1000 <= res.calibration_end)
        if calibrating:
            done = len(res.calibration)
            if te.calibration_breaths > 0 and res.calibration_end is None:
                return "calibrating", f" · CALIBRATING: breath {min(done + 1, te.calibration_breaths)} of {te.calibration_breaths}"
            left = max(0.0, (res.calibration_end - now / 1000) * self.time_scale())
            return "calibrating", f" · CALIBRATING: {left:.0f} s left"
        if el < te.response_skip_sec:
            return "settling", f" · settling: the fit starts at {_mss(te.response_skip_sec)}"
        return "recording", " · RECORDING RESPONSE"

    def start_baseline(self) -> Marker:
        """Baseline key: breaths from now until rebreathing starts are the baseline."""
        return self.add_marker(BASELINE_LABEL)

    def start_rebreathing(self) -> Marker:
        """Rebreathing key: press it as the valve is turned to the bag (with the valve
        switched from the app, this turns it)."""
        if self.settings.alarms.auto_valve:
            self._set_valve(True)
        return self.add_marker(REBREATHING_LABEL)

    def end_test(self) -> Marker:
        """End key: press it as the valve is turned back to room air (with the valve
        switched from the app, this turns it)."""
        if self.settings.alarms.auto_valve:
            self._set_valve(False)
        return self.add_marker(END_LABEL)

    def emergency_stop(self) -> Marker | None:
        """Emergency stop key: the valve output goes to room air at once (whether or not
        the app normally switches it) and the test is ended. Without a valve output it
        ends the test in the record; the operator turns the valve."""
        now = self.clock()
        sent = self._set_valve(False, "emergency stop")
        self._add_log("EMERGENCY STOP" + (": valve to room air" if sent else ": turn the valve to room air"), "alarm")
        self.recorder.event(now, "EMERGENCY_STOP")
        return self.add_marker(EMERGENCY_LABEL) if self._rebreathing() else None

    def co2_response(self, t0: float = float("-inf")) -> CO2Response:
        """Each breath's own MV vs its EtCO2, over accepted breaths from wall second
        ``t0``: baseline breaths before the rebreathing marker, the line fitted to the
        rebreathing breaths (after the first seconds, before the end of the test, and
        not taken out by hand)."""
        by_key = {q.key: q for q in self.trend if q.t >= t0 and q.quality == "ok"}
        pts = ((q.t, q.etco2, q.mv_breath, q.key) for q in by_key.values())
        # the trend is on the wall clock: at 10x speed, 30 s of the subject's time is 3 s of it
        te = self.settings.test
        k = self.time_scale()
        res = co2_response(pts, self.test_window(), te.response_skip_sec / k, lambda key: by_key[key].excluded, te.calibration_breaths, te.calibration_sec / k)
        if res.skip_sec:
            res.skip_sec = te.response_skip_sec  # reported in the subject's seconds
        return res

    def set_breath_excluded(self, key: int, on: bool = True) -> bool:
        """Take a breath out of the response fit by hand (or put it back). The breath
        stays in the recording, with a BREATH_EXCLUDED / BREATH_INCLUDED event."""
        tp = next((q for q in reversed(self.trend) if q.key == key), None)
        if tp is None or tp.excluded == on:
            return False
        tp.excluded = on
        self.trend_version += 1
        what = "excluded from" if on else "put back into"
        self._add_log(f"Breath at {iso_ms(tp.t * 1000)} (EtCO2 {tp.etco2:.1f} mmHg) {what} the response fit by hand")
        if tp.rec_n is not None:
            self.recorder.event(self.clock(), f"BREATH_EXCLUDED {tp.rec_n} manual" if on else f"BREATH_INCLUDED {tp.rec_n}")
        return True

    def toggle_breath(self, key: int) -> bool:
        tp = next((q for q in reversed(self.trend) if q.key == key), None)
        return tp is not None and self.set_breath_excluded(key, not tp.excluded)

    def response_from(self, t0: float = float("-inf")) -> float:
        """Where the MV-vs-EtCO2 graph starts (wall s): ``t0`` (the trend window), or
        later if the graph was cleared."""
        return t0 if self.response_cleared_s is None else max(t0, self.response_cleared_s)

    def clear_response_graph(self) -> bool:
        """Empty the MV-vs-EtCO2 graph: it shows the breaths from now on, and the line is
        fitted to those. Only the graph changes: the breaths stay in the trend, the
        recording, the review and the report, and ``restore_response_graph`` brings them
        back."""
        self.response_cleared_s = self.clock() / 1000
        self.trend_version += 1
        self._add_log("Response graph cleared: it shows the breaths from now on (swipe right to bring the earlier ones back)")
        return True

    def restore_response_graph(self) -> bool:
        """Undo ``clear_response_graph``: the graph shows the whole trend window again."""
        if self.response_cleared_s is None:
            return False
        self.response_cleared_s = None
        self.trend_version += 1
        self._add_log("Response graph brought back: it shows the whole trend window again")
        return True

    def swipe_response(self, direction: str) -> str:
        """A swipe across the MV-vs-EtCO2 graph: "left" clears it, "right" brings it
        back. Returns what to tell the operator ("" when nothing changed)."""
        if direction == "left":
            self.clear_response_graph()
            return "Response graph cleared. Swipe right to bring the earlier breaths back."
        if direction == "right" and self.restore_response_graph():
            return "Response graph brought back."
        return ""
