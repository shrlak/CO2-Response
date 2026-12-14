"""The hardware around the board: a Capnostream 35 or Sensirion's flow cable as extra
sources, the board's button, reed switch, alarm LED, buzzer and valve, the hardware
check, calibration captures, and the checks of the sensors against each other (the
volume mismatch, the CO2 delay, stale calibrations).

Part of ``MonitorEngine`` (``engine/monitor.py``); it uses the engine's state.
"""

from __future__ import annotations

import dataclasses
import math
import time
from typing import TYPE_CHECKING, Callable

from ..channels import (
    CHANNEL_IDS,
)
from ..jsfmt import parse_iso_ms
from ..processing.metrics import (
    END_LABEL,
    REBREATHING_LABEL,
    median,
    suggest_co2_delay_ms,
)
from ..processing.pipeline import Processed
from ..sources.base import Source, StatusEvent
from ..sources.capnostream import CapnoDecoder, CapnoMerge, CapnostreamSource, SimulatedCapnostream, mmhg_to_line_pct
from ..sources.flow_cable import FlowCableSource, FlowMerge
from ..sources.simulator import SimulatorSource
from .common import (
    LEAK_BREATHS,
    NAN,
    VALVE_ANSWER_MS,
    CaptureResult,
    _age,
)
from .link_test import CheckResult, LinkStats, LinkTestCollector, analyze_link_test

if TYPE_CHECKING:
    from .monitor import MonitorEngine


class HardwareCheckJob:
    """A running hardware check. The engine finishes it after ``seconds``; ``cancel`` ends it early."""

    def __init__(self, engine: "MonitorEngine", seconds: float) -> None:
        self.engine = engine
        self.seconds = seconds
        self.collector = LinkTestCollector(engine.effective_channels)
        self._start = (engine._seq.received, engine._seq.dropped, engine._bad_lines, engine._adc_error_count)
        self._off = engine.on_sample(lambda p: self.collector.sample(p.t_sec, p.volts))
        self.t0 = engine.clock()
        self.results: list[CheckResult] | None = None

    @property
    def done(self) -> bool:
        return self.results is not None

    @property
    def progress(self) -> float:
        if self.done:
            return 1.0
        return min(1.0, (self.engine.clock() - self.t0) / (self.seconds * 1000))

    def cancel(self) -> None:
        self._finish()

    def _update(self) -> None:
        if not self.done and self.progress >= 1:
            self._finish()

    def _finish(self) -> None:
        if self.done:
            return
        e = self.engine
        self._off()
        received, dropped, bad, adc = self._start
        stats = LinkStats(
            seconds=(e.clock() - self.t0) / 1000,
            span_sec=self.collector.span_sec,
            received=e._seq.received - received,
            dropped=e._seq.dropped - dropped,
            bad_lines=e._bad_lines - bad,
            info=e._info,
            adc_errors=e._adc_error_count - adc + (1 if e.alarms.is_active("adcError") else 0),
            i2c_scan=e._i2c_scan,
            adc_detail=e._adc_detail,
            channels=self.collector.stats(),
        )
        self.results = analyze_link_test(stats, e.effective_channels, e.settings.processing.barometric_mm_hg)
        e._jobs.discard(self)
        e._add_log(f"Hardware check ({self.seconds:g} s): " + "; ".join(f"{r.label} {r.status}" for r in self.results))


class Hardware:
    """The hardware around the board, for ``MonitorEngine``."""

    def _start_capno(self, src: Source) -> None:
        """Open the Capnostream (or a simulated one) and start merging its CO2 in."""
        c = self.settings.capno
        p = self.settings.processing
        if isinstance(src, SimulatorSource):
            capno: Source = SimulatedCapnostream(src.core, c.delay_ms / 1000)
            core = src.core
            clock = lambda: core.device_s  # noqa: E731  (the simulated device's clock)
        elif not c.port or c.port == "sim":
            self._add_log("Capnostream: choose its port (a simulated one works only with the simulator)", "error")
            capno, clock = None, time.monotonic
        else:
            capno, clock = CapnostreamSource(c.port, c.baud), time.monotonic
        self._merge = CapnoMerge(CapnoDecoder(c.fields, c.units, p.barometric_mm_hg), clock, mmhg_to_line_pct(p.barometric_mm_hg, p.water_vapor))
        if capno is None:
            return
        try:
            capno.start()
        except Exception as e:  # noqa: BLE001
            self._add_log(str(e) or "Could not open the Capnostream", "error")
            return
        self._capno_src = capno
        self._add_log(f"CO2 from {capno.label}: its CO2 delay {c.delay_ms:g} ms is applied to the flow")
        self.recorder.event(self.clock(), f"CO2_SOURCE {capno.label}")

    def _restart_capno(self) -> None:
        """Changed Capnostream settings, in effect at once on the open connection:
        its link is reopened (or closed) and the flow's CO2 delay follows."""
        src = self._source
        if src is None or src.kind not in ("serial", "bridge"):
            return
        self._stop_capno()
        self._capno_on = self.settings.capno.enabled
        if self._capno_on:
            self._start_capno(src)
        else:
            self._add_log("Capnostream off: CO2 from the board")
            self.recorder.event(self.clock(), "CO2_SOURCE board")
        self.pipeline.set_options(self._processing_options())

    def _stop_capno(self) -> None:
        capno, self._capno_src, self._merge = self._capno_src, None, None
        self._capno_on = False
        if capno is not None:
            try:
                capno.stop()
            except Exception:  # noqa: BLE001
                pass

    def _merged(self, items: list) -> list:
        """The board's items with the Capnostream's CO2 in its data lines."""
        m = self._merge
        capno = self._capno_src
        if capno is not None:
            for item in capno.poll():
                if isinstance(item, str):
                    m.capno_line(item)
                elif isinstance(item, StatusEvent):
                    self._add_log(item.detail or "Capnostream disconnected", "error")
                    self._capno_src = None  # its CO2 now reads "not answering"
                    try:
                        capno.stop()
                    except Exception:  # noqa: BLE001
                        pass
                    break
        out = m.board_items(items)
        if not m.board_ok and not getattr(m, "_warned", False):
            m._warned = True  # type: ignore[attr-defined]
            self._add_log("Capnostream: this board sends volts, not units; the Capnostream's CO2 is used with the Uno R4 board only", "error")
        return out

    def _start_flow_cable(self) -> None:
        """Open the evaluation cable and start putting its flow into the board's lines."""
        c = self.settings.flow_cable
        if not c.port:
            self._add_log("Flow cable: choose its port (Settings > Connection)", "error")
            return
        src = FlowCableSource(c.port)
        try:
            src.start()
        except Exception as e:  # noqa: BLE001
            self._add_log(str(e) or "Could not open the flow cable", "error")
            return
        self._flow_src = src
        self._flow_merge = FlowMerge(time.monotonic, c.sign)
        self._add_log(f"Flow from {src.label}")
        self.recorder.event(self.clock(), f"FLOW_SOURCE {src.label}")

    def _stop_flow_cable(self) -> None:
        src, self._flow_src, self._flow_merge = self._flow_src, None, None
        if src is not None:
            try:
                src.stop()
            except Exception:  # noqa: BLE001
                pass

    def _flow_merged(self, items: list) -> list:
        """The board's items with the cable's flow in its data lines."""
        m = self._flow_merge
        assert m is not None
        src = self._flow_src
        if src is not None:
            had = m.info
            for ev in m.cable_items(src.poll()):
                self._add_log(ev.detail or "Flow cable disconnected", "error")
                self._flow_src = None  # its flow now reads "not answering"
                try:
                    src.stop()
                except Exception:  # noqa: BLE001
                    pass
            if m.info is not None and had is None:
                i = m.info
                ps = "" if i.pressure == "none" else f"; airway pressure ({i.pressure}) recorded as v2, cmH2O"
                self._add_log(f"Flow cable: {i.sensor}, serial {i.serial} ({i.mode}){ps}")
                self.recorder.event(self.clock(), self._flow_sensor_event(i))
        return m.board_items(items)

    @staticmethod
    def _flow_sensor_event(i) -> str:
        return f"FLOW_SENSOR {i.sensor} SN={i.serial} PRESSURE={i.pressure}{'' if i.pressure == 'none' else ' v2=cmH2O'}"

    @property
    def flow_cable(self) -> FlowMerge | None:
        """The flow cable link while one is in use."""
        return self._flow_merge

    @property
    def capnostream(self) -> CapnoMerge | None:
        """The Capnostream link while one is in use."""
        return self._merge

    def _on_button(self, now: float) -> None:
        """The stop / marker button on the board. During rebreathing it stops the test
        (the valve goes back to room air where the board can move it); at any other
        time it places an event marker, like the Mark event key."""
        self.recorder.event(now, "BUTTON")
        if self._rebreathing():
            self._add_log("Stop button pressed on the board", "alarm")
            self.emergency_stop()
        else:
            self._add_log("Marker button pressed on the board")
            self.add_marker()

    def _on_reed(self, at_bag: bool, now: float) -> None:
        """The reed switch on the valve handle: the operator turned the valve by hand.
        To the bag starts the rebreathing phase; back to room air ends the test."""
        self._valve = at_bag
        self.recorder.event(now, f"VALVE {'BAG' if at_bag else 'AIR'} (reed switch)")
        self._add_log(f"Valve handle turned to {'the bag' if at_bag else 'room air'}")
        if at_bag and not self._rebreathing():
            self.add_marker(REBREATHING_LABEL)
        elif not at_bag and self._rebreathing():
            self.add_marker(END_LABEL)

    def _drive_alarm_output(self, now: float) -> None:
        """Tell the board's alarm LED and buzzer what the monitor is alarming about:
        2 = a high-priority alarm (stop limit, apnea), 1 = a medium one (the warning
        limit, a technical fault), 0 = nothing. Silenced alarms keep the LED on (1)
        but stop the buzzer; with the alarms turned off, both stay off (0). Sent on a
        change, and repeated every 5 s so a board that missed one still follows."""
        src = self._source
        if src is None or not (self._info or {}).get("ALARM"):
            return
        pri = self.alarms.active_priority()
        level = 2 if pri == "high" else 1 if pri == "medium" else 0
        if level == 2 and self.alarms.is_silenced(now):
            level = 1
        if self.alarms.is_disarmed():
            level = 0
        if level != self._alarm_out or now - self._alarm_out_at >= 5000:
            self._alarm_out, self._alarm_out_at = level, now
            src.send(f"ALARM {level}")

    def valve_available(self) -> bool:
        return self._source is not None and bool((self._info or {}).get("VALVE"))

    def _rebreathing(self) -> bool:
        w = self.test_window()
        return w.start is not None and w.end is None

    def _valve_reported(self, to_bag: bool, now: float) -> None:
        """The board says where its valve output is: its answer to a command, or a move
        of its own (its watchdog returns the valve to room air). An answer to a command
        that newer commands have already overtaken says nothing about where the valve
        will end up, so it is not believed; the answer to the newest command is."""
        while self._valve_asked and now - self._valve_asked[0] > VALVE_ANSWER_MS:
            self._valve_asked.popleft()  # that answer was lost
        if self._valve_asked:
            self._valve_asked.popleft()
        if self._valve_asked or to_bag == self._valve:
            return
        self._valve = to_bag
        self.recorder.event(now, f"VALVE {'BAG' if to_bag else 'AIR'} (reported by the device)")

    def _set_valve(self, to_bag: bool, why: str = "") -> bool:
        """Command the valve output. Returns False when the device has none."""
        src = self._source
        if src is None or not self.valve_available():
            return False
        src.send(f"VALVE {1 if to_bag else 0}")
        now = self.clock()
        while self._valve_asked and now - self._valve_asked[0] > VALVE_ANSWER_MS:
            self._valve_asked.popleft()
        self._valve_asked.append(now)
        changed = self._valve != to_bag
        self._valve = to_bag
        if changed or why:
            text = f"VALVE {'BAG' if to_bag else 'AIR'}" + (f" ({why})" if why else "")
            self._add_log(f"Valve to {'the bag' if to_bag else 'room air'}" + (f": {why}" if why else ""))
            self.recorder.event(self.clock(), text)
        if isinstance(src, SimulatorSource) and self.settings.sim.ramp != to_bag:
            self._sim_patch(ramp=to_bag)  # in the simulation the valve decides whether CO2 rises
        return True

    def volume_mismatch_pct(self) -> float:
        """(inspired − expired) / inspired volume over the last few clean breaths, %."""
        last = [b for b in self.good[-LEAK_BREATHS:] if math.isfinite(b.vt_ml) and math.isfinite(b.vte_ml)]
        vi = sum(b.vt_ml for b in last)
        if len(last) < LEAK_BREATHS or vi <= 0:
            return NAN
        return (vi - sum(b.vte_ml for b in last)) / vi * 100

    def co2_lag_sec(self) -> float:
        """How long after expiration begins the CO2 rises, s: the median of the last
        10 clean breaths. Beyond the 0.1-0.3 s of dead-space washout, it is the CO2
        sensor's delay that the CO2 delay setting should cancel."""
        return median([b.co2_lag_sec for b in self.good[-10:]])

    def suggested_co2_delay_ms(self) -> float:
        """The CO2 delay that would line each breath's CO2 up with its flow, ms, from the
        last clean breaths: the delay in use plus how much later than dead-space washout
        (``CO2_WASHOUT_SEC``) the CO2 still rises. NaN until at least 5 breaths have a lag."""
        return suggest_co2_delay_ms([b.co2_lag_sec for b in self.good[-10:]], self.pipeline.co2_delay_sec * 1000)

    def use_suggested_co2_delay(self) -> float | None:
        """Put the suggested CO2 delay into the settings (the Capnostream's own delay
        while it is the CO2 source). Returns it, or None if there is no suggestion yet."""
        ms = self.suggested_co2_delay_ms()
        if not math.isfinite(ms):
            return None
        if self._capno_on:
            self.update_settings(capno=dataclasses.replace(self.settings.capno, delay_ms=ms))
        else:
            self.update_settings(processing=dataclasses.replace(self.settings.processing, co2_delay_ms=ms))
        self._add_log(f"CO2 signal delay set to {ms:.0f} ms, measured from the last breaths")
        return ms

    def stale_calibrations(self, now: float | None = None) -> list[str]:
        """Channels whose calibration was never done, or is older than the limit."""
        limit_h = self.settings.alarms.calibration_max_age_h
        if limit_h <= 0:
            return []
        now = self.clock() if now is None else now
        out = []
        for cid in CHANNEL_IDS:
            ch = self.effective_channels["channels"][cid]
            at = parse_iso_ms(ch.get("calibratedAt") or "")
            name = ch.get("label") or cid
            if not math.isfinite(at):
                out.append(f"{name} never calibrated (default values)")
            elif now - at > limit_h * 3600_000:
                out.append(f"{name} calibrated {_age(now - at)} ago")
        return out

    def _has_watchdog(self) -> bool:
        return bool((self._info or {}).get("WD"))

    def run_hardware_check(self, seconds: float) -> HardwareCheckJob:
        if self._status != "connected":
            raise RuntimeError("Connect the Arduino (or the simulator) first.")
        job = HardwareCheckJob(self, seconds)
        self._jobs.add(job)
        return job

    def on_sample(self, fn: Callable[[Processed], None]) -> Callable[[], None]:
        """Call ``fn`` with every processed sample. Returns a function that unsubscribes."""
        self._sample_listeners.append(fn)

        def off() -> None:
            if fn in self._sample_listeners:
                self._sample_listeners.remove(fn)

        return off

    def capture_average(self, cid: str, seconds: float, done: Callable[[CaptureResult | None, str | None], None]) -> None:
        """Average one channel's raw volts and calibrated value over ``seconds``; then
        ``done(result, None)``, or ``done(None, message)`` if nothing arrived."""
        index = int(self.effective_channels["channels"][cid]["index"])
        acc = [0.0, 0, 0.0, 0]

        def on(p: Processed) -> None:
            v = p.clean[index] if index < len(p.clean) else NAN
            if math.isfinite(v):
                acc[0] += v
                acc[1] += 1
            y = p.co2_pct if cid == "co2" else p.flow_lpm if cid == "flow" else p.pneumo_pa
            if math.isfinite(y):
                acc[2] += y
                acc[3] += 1

        off = self.on_sample(on)

        def finish() -> None:
            off()
            if not acc[1]:
                done(None, "No data arrived. Connect the device (or the simulator) first.")
            else:
                done(CaptureResult(acc[0] / acc[1], acc[2] / acc[3] if acc[3] else NAN, acc[1]), None)

        self.call_later(seconds * 1000, finish)
