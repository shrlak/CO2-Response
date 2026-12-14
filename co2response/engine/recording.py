"""Recording: starting and stopping a session file, continuing a saved one, and the
exports of the live session.

Part of ``MonitorEngine`` (``engine/monitor.py``); it uses the engine's state.
"""

from __future__ import annotations

import math
from datetime import datetime
from pathlib import Path

from .. import __version__
from ..jsfmt import iso_ms
from ..sources.replay import ReplaySource
from ..storage.library import SessionRecord
from ..storage.session_file import ParsedSession, SessionMeta, session_file_name, session_markers
from .common import (
    MAX_TREND,
    Marker,
    StopResult,
    TrendPoint,
)


class Recording:
    """Recording sessions, for ``MonitorEngine``."""

    def resume_session(self, session: ParsedSession, file_name: str) -> SessionRecord | None:
        """Continue a saved recording: its breaths, markers and CO2 trend go back on the
        monitor (so the trends, the response graph and the test phase carry on), and a
        new recording starts that holds the whole earlier file followed by everything
        from now on. The earlier file is not changed.

        The new file is ``<name>_resumed.csv``. Its ``time_s`` carries on 1 s after the
        end of the earlier part; ``wall_time_iso`` is the real time of day, and the
        ``RECORDING_RESUMED`` event says how long the real gap was. Connect the board (or
        the simulator) before or after: the recording waits for data either way."""
        if self.recorder.active:
            raise ValueError("Stop the current recording first.")
        if isinstance(self._source, ReplaySource):
            self._stop_source("Resuming a recording")
        now = self.clock()
        last = max(session.duration_s, session.events[-1].time_s if session.events else 0.0, session.breaths[-1].time_s if session.breaths else 0.0)
        gap_s = 1.0
        # the moment the earlier recording "started" on this engine's clock, so its times
        # land just before now and the new rows carry on from them
        t0 = now - (last + gap_s) * 1000
        real_gap = (self._real_clock() - (session.started_ms + last * 1000)) / 1000

        # ---- the monitor: the earlier breaths and markers
        self.trend.clear()
        self.markers.clear()
        self.alarm_starts.clear()
        for b in session.breaths:
            q = b.quality or "ok"
            excluded = q == "excluded"
            self._trend_key += 1
            n = int(b.n) if math.isfinite(b.n) else None
            mv_b = b.mv_breath
            rr = 60 / b.period_s if math.isfinite(b.period_s) and b.period_s > 0 else b.rr
            self.trend.append(TrendPoint((t0 + b.time_s * 1000) / 1000, b.etco2, b.mv, b.vt, rr, "ok" if excluded else q, mv_b, self._trend_key, n, excluded))
        del self.trend[: max(0, len(self.trend) - MAX_TREND)]
        self.co2_trace.clear()
        self.co2_trace.load(t0 / 1000 + session.time_s, session.co2_mmhg)
        self.co2_trace.end_piece()
        for ts, label in session_markers(session.events):
            self.markers.append(Marker(self._marker_id, t0 + ts * 1000, label))
            self._marker_id += 1
        self._sync_phase()
        self.trend_version += 1

        # ---- the recording
        rec = self.recorder.resume(session, file_name, t0, __version__)
        self.resumed_from = file_name
        if session.channels and session.channels != self.effective_channels:
            self.recorder.event(now, "CALIBRATION_CHANGED (the resumed part uses the calibration in use now, not the one in this file's header)")
        src = self._source
        self.recorder.event(now, f"RECORDING_RESUMED from={file_name} gap_s={real_gap:.0f} source={src.label if src else 'none'}")
        where = "" if rec else f" (in memory: cannot write to {self.library.folder})"
        self._add_log(f"Resumed {file_name} into {self.recorder.file_name}{where}: {len(session.breaths)} breaths and {len(self.markers)} markers back on the monitor")
        self.library_changed()
        return rec

    def start_recording(self) -> SessionRecord | None:
        src = self._source
        rec = self.recorder.start(
            SessionMeta(
                study_code=self.settings.study_code,
                started_ms=0,
                app_version=__version__,
                source=src.label if src else "none",
                firmware=(self._info or {}).get("FW", "unknown"),
                rate_hz=self._rate(),
                channels=self.effective_channels,
                processing=self._processing_options(),
                alarm_settings=self.settings.alarms,
                test=self.settings.test,
            )
        )
        where = "" if rec else f" (in memory: cannot write to {self.library.folder})"
        self._add_log(f"Recording {self.recorder.file_name}{where}")
        now = self.clock()
        self.recorder.event(now, f"RECORDING_STARTED source={src.label if src else 'none'}")
        for r in self.alarms.list():
            if r.state == "active" and r.priority != "advisory":
                self.recorder.event(now, f"ALARM_ACTIVE_AT_START {r.id} {r.priority} {r.message}")
        if src is not None and src.kind in ("serial", "bridge"):
            for text in self.stale_calibrations(now):
                self.recorder.event(now, f"CALIBRATION_STALE {text}")
        reading = self.barometer.reading
        if self.settings.barometer.auto and reading is not None and abs(reading.mm_hg - self.settings.processing.barometric_mm_hg) < 0.05:
            self.recorder.event(now, reading.event_text())
        else:
            self.recorder.event(
                now, f"BAROMETER {self.settings.processing.barometric_mm_hg:g} mmHg {'entered by hand' if not self.settings.barometer.auto else 'not looked up yet'}"
            )
        fm = self._flow_merge
        if fm is not None and fm.info is not None:
            # where the flow (and the airway pressure in v2) of this recording come from
            self.recorder.event(now, self._flow_sensor_event(fm.info))
        self.library_changed()
        return rec

    def stop_recording(self) -> StopResult:
        """Stop and finish the session file. It is already on disk in the sessions folder."""
        file_name = self.recorder.file_name
        self.recorder.event(self.clock(), "RECORDING_STOPPED")
        rec, memory_text = self.recorder.stop()
        self._add_log("Recording stopped")
        self.library_changed()
        if memory_text is None:
            return StopResult(file_name, self.library.path(rec) if rec else None, rec)
        # the sessions folder failed: save the whole file somewhere else
        for folder in (Path.home(), Path.cwd()):
            try:
                path = folder / file_name
                path.write_text(memory_text, encoding="utf-8", newline="")
                self._add_log(f"Session file saved to {path} (sessions folder not writable)", "error")
                return StopResult(file_name, path, rec, self.recorder.write_error)
            except OSError:
                continue
        self._add_log(f"Could not save {file_name}", "error")
        return StopResult(file_name, None, rec, self.recorder.write_error or "could not write the file")

    def shutdown(self) -> StopResult | None:
        """Close cleanly: finish any recording and release the device."""
        result = self.stop_recording() if self.recorder.active else None
        self._awaiting_reconnect = False
        self._stop_source("App closed")
        return result

    def trend_csv(self) -> str:
        def f(v: float, d: int) -> str:
            return f"{v:.{d}f}" if math.isfinite(v) else ""

        rows = ["wall_time_iso,etco2_mmHg,rr_bpm,vt_ml,mv_lpm,mv_breath_lpm,quality"]
        rows += [
            ",".join((iso_ms(p.t * 1000), f(p.etco2, 1), f(p.rr, 1), f(p.vt, 0), f(p.mv, 2), f(p.mv_breath, 2), "excluded" if p.excluded and p.quality == "ok" else p.quality))
            for p in self.trend
        ]
        return "\n".join(rows) + "\n"

    def log_text(self) -> str:
        return "".join(f"{iso_ms(line.t)}\t{line.level}\t{line.text}\n" for line in self.log)

    def next_file_name(self) -> str:
        return session_file_name(self.settings.study_code, datetime.now())
