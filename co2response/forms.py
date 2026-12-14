"""The settings forms, described once.

The desktop window (``ui/spec_form.py``) and the browser page (``web/spec_form.py``)
both build their alarm, lab-condition and subject forms from the lists here, so a
setting is added, worded and limited in one place and the two front ends cannot drift
apart. Nothing here touches a user interface.

Each ``Field`` edits one attribute of a settings dataclass (``AlarmSettings``,
``ProcessingOptions``, ``BarometerSettings`` or ``TestSettings``):

- ``number``    a number between ``lo`` and ``hi``
- ``toggle``    a switch
- ``choice``    one of a few values, shown as segmented buttons
- ``optional``  a number that can be switched off (stored as None): a switch row, and
                under it the number row (``value_label``) while it is on
- ``blank``     a number that may be left empty (stored as None)
- ``text``      a line of text (stored without the spaces around it)
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Callable


@dataclass(frozen=True)
class Field:
    #: the attribute it edits
    key: str
    label: str
    kind: str = "number"
    unit: str = ""
    lo: float = -1e9
    hi: float = 1e9
    step: float = 1
    hint: str = ""
    #: stored as a whole number
    integer: bool = False
    #: shown value = stored value × scale (deadband: stored L/min, shown L/s)
    scale: float = 1
    #: decimals kept of the shown value
    digits: int = 3
    #: 'optional': the value it starts with when switched on, and the number row's label
    default: float = 0
    value_label: str = ""
    #: 'choice': (value, text) pairs, and the hint for each value
    options: tuple = ()
    hints: dict = field(default_factory=dict)
    #: the row is shown only while this is true for the settings object
    when: Callable[[Any], bool] | None = None
    #: short name for element ids and widget attributes (defaults to ``key``)
    id: str = ""
    #: extra text after the hint, worked out from a live snapshot (e.g. a measured value)
    live: Callable[[Any], str] | None = None

    @property
    def name(self) -> str:
        return self.id or self.key

    def shown(self, obj: Any) -> bool:
        return self.when is None or bool(self.when(obj))

    def to_display(self, stored: float | None) -> float | None:
        if stored is None or not math.isfinite(stored):
            return None
        return round(stored * self.scale, self.digits)

    def to_stored(self, shown: float) -> float:
        """Clamp a typed value and convert it to what is stored."""
        v = min(self.hi, max(self.lo, shown)) / self.scale
        return round(v) if self.integer else v

    def hint_for(self, obj: Any) -> str:
        if self.kind == "choice":
            return self.hints.get(getattr(obj, self.key), self.hint)
        return self.hint


def _lag_note(snapshot: Any) -> str:
    """What the monitor measures right now, to help choose the CO2 delay."""
    lag = getattr(getattr(snapshot, "numbers", None), "co2_lag_sec", math.nan)
    if lag is None or not math.isfinite(lag):
        return ""
    more = " Longer than that is the sensor's delay." if lag > 0.45 else ""
    sug = getattr(snapshot, "suggested_co2_delay_ms", math.nan)
    if sug is not None and math.isfinite(sug):
        more += f" The last breaths suggest {sug:.0f} ms (Use measured delay)."
    return f" Measured now: CO2 rises {lag:.2f} s after expiration begins; 0.1–0.3 s is normal dead-space washout.{more}"


def _barometer_note(snapshot: Any) -> str:
    text = getattr(snapshot, "barometer", "") or ""
    return f" {text}" if text else ""


ALARM_FIELDS: tuple[Field, ...] = (
    Field(
        "high_mm_hg",
        "Warning limit (high CO2)",
        unit="mmHg",
        lo=5,
        hi=150,
        hint="Drawn as the dashed line on the capnogram and trend. A medium-priority alarm while a stop limit is set; high priority on its own.",
        id="high",
    ),
    Field(
        "stop_mm_hg",
        "Stop limit",
        "optional",
        unit="mmHg",
        lo=5,
        hi=150,
        default=65,
        value_label="Stop the test at",
        hint="A high-priority STOP TEST alarm as soon as CO2 stays at or above this for half a second, or one breath ends above it. It does not wait for a second breath, and it sounds even if the warning was silenced.",
        id="stop",
    ),
    Field(
        "low_mm_hg",
        "Low CO2 limit",
        "optional",
        unit="mmHg",
        lo=0,
        hi=100,
        default=25,
        value_label="Low limit",
        hint="Optional. Helps catch apnea, a leak or a disconnected sample line.",
        id="low",
    ),
    Field("apnea_sec", "Apnea alarm after", unit="s", lo=0, hi=120, hint="High-priority alarm when no breath is detected for this long. 0 turns it off.", id="apnea"),
    Field(
        "rebreathing_max_sec",
        "Rebreathing time limit",
        unit="s",
        lo=0,
        hi=1800,
        step=10,
        hint="Medium alarm when this long has passed since the Rebreathing marker and the test has not been ended. 0 turns it off.",
        id="testmax",
    ),
    Field("silence_sec", "Silence duration", unit="s", lo=10, hi=120, hint="Audio comes back on by itself after this. Maximum 120 s.", id="silence"),
    Field(
        "auto_valve",
        "Switch the valve from the app",
        "toggle",
        hint="With a valve driver on the board's valve output: to the bag at Start rebreathing, and back to room air at End test, at the stop alarm, "
        "on apnea and at an emergency stop. The board also returns the valve to room air by itself if the app stops. Off: the operator turns a manual valve.",
        id="autovalve",
        live=lambda s: " The connected device has no valve output." if getattr(s, "status", "") == "connected" and getattr(s, "valve", None) is None else "",
    ),
)

PROCESSING_FIELDS: tuple[Field, ...] = (
    Field(
        "barometric_mm_hg",
        "Barometric pressure",
        unit="mmHg",
        lo=500,
        hi=800,
        hint="Converts % CO2 to mmHg, so it scales every CO2 number and alarm: 760 where it is really 735 reads 3.4 % high. Typing a value turns the lookup below off.",
        id="pb",
        live=_barometer_note,
    ),
    Field(
        "co2_delay_ms",
        "CO2 signal delay",
        unit="ms",
        lo=0,
        hi=5000,
        step=10,
        hint="How late the CO2 signal is behind the flow (the sample line of a sidestream analyser). The flow is held back by this much so each breath's CO2 lines up with it. 0 for a mainstream sensor.",
        id="co2delay",
        live=_lag_note,
    ),
)

BAROMETER_FIELDS: tuple[Field, ...] = (
    Field(
        "auto",
        "Look up the barometric pressure",
        "toggle",
        hint="The current pressure where the lab is, from the weather (Open-Meteo): when the app starts, then every 30 min, never during a recording. "
        "Sends the location, rounded to about 1 km, to Open-Meteo; with no place entered and no location from this computer, the internet address goes to GeoJS to find the city.",
        id="pbauto",
    ),
    Field(
        "place",
        "Lab location",
        "text",
        hint="A town (Pittsburgh, PA) or latitude, longitude (40.443, -79.943). Empty: where this computer is.",
        when=lambda b: b.auto,
        id="pbplace",
    ),
    Field(
        "use_device_location",
        "Use this computer's location",
        "toggle",
        hint="Location services (GPS or Wi-Fi) where the browser or the computer has them and allows it; otherwise the city of the internet address.",
        when=lambda b: b.auto and not b.place,
        id="pbdevice",
    ),
    Field(
        "elevation_m",
        "Lab elevation",
        "blank",
        unit="m",
        lo=-450,
        hi=5000,
        hint="Height above sea level, floor included (about 4 m a storey). The pressure falls about 0.09 mmHg per metre, so this matters more than the place. Empty: the ground's height at the location.",
        when=lambda b: b.auto,
        id="pbelev",
    ),
)

TEST_FIELDS: tuple[Field, ...] = (
    Field("height_cm", "Subject height", "blank", unit="cm", lo=30, hi=250, hint="Height and weight go in the file header so the slope can be normalized for body size. Leave empty if not needed.", id="height"),
    Field("weight_kg", "Subject weight", "blank", unit="kg", lo=1, hi=400, id="weight"),
    Field("age_years", "Subject age", "blank", unit="years", lo=0, hi=120, hint="Age in years only. Never a date of birth, a name or an MRN.", id="age"),
)


def patch_for(f: Field, obj: Any, shown: float | None = None, on: bool | None = None, choice: Any = None, text: str | None = None) -> dict:
    """The settings change for an edit of field ``f``: a typed number (``shown``), a
    switch (``on``), a choice or a line of text. Empty when nothing would change."""
    cur = getattr(obj, f.key)
    if f.kind == "text":
        new: Any = cur if text is None else str(text).strip()
    elif f.kind == "toggle":
        new = bool(on)
    elif f.kind == "choice":
        new = choice
    elif f.kind == "optional" and on is not None:
        new = (cur if cur is not None else f.default) if on else None
    elif shown is None:
        new = None if f.kind == "blank" else cur
    else:
        new = f.to_stored(shown)
    return {} if new == cur else {f.key: new}
