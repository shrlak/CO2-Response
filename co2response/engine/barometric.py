"""The barometric pressure kept up to date from the weather where the monitor is
(``co2response/barometer.py`` does the looking up; each front end sets the fetcher).

Part of ``MonitorEngine`` (``engine/monitor.py``); it uses the engine's state.
"""

from __future__ import annotations

import dataclasses
import queue
from datetime import datetime, timezone

from .. import barometer


class Barometric:
    """The barometric pressure lookup, for ``MonitorEngine``."""

    def _barometer_tick(self) -> None:
        """Take in a finished lookup, use a pressure that waited for a recording to end,
        and start the next lookup when it is due."""
        real = self._real_clock()
        b = self.barometer
        while True:
            try:
                gen, reading, error = self._barometer_results.get_nowait()
            except queue.Empty:
                break
            if not b.finished(real, reading, error, gen):
                continue  # asked before the lab's location changed: asked again below
            if reading is not None:
                self._offer_barometer(reading)
            else:
                self._add_log(f"Barometric pressure not looked up: {error}")
        if b.pending is not None and not self.recorder.active:
            reading, b.pending = b.pending, None
            self._offer_barometer(reading)
        if self.settings.barometer.auto and self.barometer_fetch is not None and b.due(real):
            st = self.settings.barometer
            req = barometer.Request(st.place, st.elevation_m, st.use_device_location, self.device_location if st.use_device_location else None)
            gen = b.started()
            try:
                self.barometer_fetch(req, lambda r, e: self._barometer_results.put((gen, r, e)))
            except Exception as ex:  # noqa: BLE001 - never let the lookup stop the monitor
                b.finished(real, None, str(ex) or type(ex).__name__, gen)

    def _offer_barometer(self, reading: barometer.Reading) -> None:
        """Use a looked-up pressure: at once, or after the recording (one recording, one
        pressure)."""
        if not self.settings.barometer.auto:
            return
        if self.recorder.active:
            self.barometer.pending = reading
            return
        prev = self.settings.processing.barometric_mm_hg
        changed = abs(reading.mm_hg - prev) >= 0.05
        self._setting_barometer = True
        try:
            self.update_settings(
                processing=dataclasses.replace(self.settings.processing, barometric_mm_hg=reading.mm_hg),
                barometer=dataclasses.replace(self.settings.barometer, last=reading.describe(), last_at=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")),
            )
        finally:
            self._setting_barometer = False
        if changed:
            self._add_log(f"Barometric pressure {reading.describe()} (was {prev:g} mmHg)")

    def look_up_barometer(self) -> bool:
        """Look the pressure up now (Settings > General > Look up now). False if this
        front end cannot, or the lookup is off."""
        if self.barometer_fetch is None or not self.settings.barometer.auto:
            return False
        self.barometer.soon()
        self._barometer_tick()
        return True

    def barometer_status(self) -> str:
        """Where the pressure in use comes from, in a sentence or two."""
        st, b = self.settings.barometer, self.barometer
        pb = self.settings.processing.barometric_mm_hg
        if not st.auto:
            return f"Using {pb:g} mmHg, entered by hand."
        if self.barometer_fetch is None:
            return f"Using {pb:g} mmHg. Looking it up is not available here: enter the lab's pressure."
        parts = []
        if b.reading is not None:
            parts.append(f"Looked up: {b.reading.describe()}, weather at {b.reading.weather_time[11:16]} UTC.")
        elif st.last:
            parts.append(f"Using {pb:g} mmHg (last looked up: {st.last}, {st.last_at.replace('T', ' ').rstrip('Z')} UTC).")
        else:
            parts.append(f"Using {pb:g} mmHg until the first lookup.")
        if b.busy:
            parts.append("Looking it up…")
        elif b.error:
            parts.append(f"The last lookup failed ({b.error}); trying again in a few minutes.")
        if b.pending is not None:
            parts.append(f"A new value, {b.pending.mm_hg:.1f} mmHg, is used when the recording stops.")
        if b.reading is not None and b.reading.source == "ip" and st.elevation_m is None:
            parts.append("The location is only the city's: enter the lab's elevation for a closer value.")
        return " ".join(parts)
