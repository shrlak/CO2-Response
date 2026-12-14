"""What the parts of the monitor engine share: limits, small helpers and the state the
front ends read (``Snapshot`` and the records in it).
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from ..alarms.engine import AlarmRecord
from ..channels import DEFAULT_CHANNELS, DEFAULT_DIGITAL_CHANNELS
from ..processing.calibration import invert_calibration
from ..processing.metrics import (
    TestWindow,
)
from ..settings import (
    Settings,
)
from ..sim.core import Encoders
from ..storage.library import SessionRecord

NAN = float("nan")


MAX_TREND = 20000


MAX_WAVE = 6000


#: no "Capnostream not answering" alarm before its first CO2 for this long after connecting (ms)
CAPNO_WARMUP_MS = 45_000


TECHNICAL = (
    "noData",
    "apnea",
    "railCo2",
    "railFlow",
    "railPneumo",
    "adcError",
    "boardRestart",
    "firmware",
    "dropped",
    "checksum",
    "noisyBreaths",
    "leak",
    "calibration",
    "testTime",
)


#: the alarms that turn the valve back to room air when the app switches the valve
AUTO_STOP = {"co2Stop": "stop limit", "apnea": "apnea"}


#: breaths compared for the inspired-against-expired volume check
LEAK_BREATHS = 5


#: the notice shown while the operator has turned the alarms off
ALARMS_OFF_MESSAGE = "ALARMS OFF: nothing sounds, flashes or lights the board until they are turned back on"


#: the question every front end asks before turning the alarms off (title, text)
ALARMS_OFF_QUESTION = (
    "Turn the alarms off?",
    "No alarm will sound, flash or light the board's LED or buzzer, however high the CO2 goes,"
    " until you turn them back on. There is no time limit, and a new alarm does not turn them"
    " back on. Alarms are still shown on the screen and written to the recording.",
)


#: how often the host tells the device it is alive (firmware with a watchdog), ms
HEARTBEAT_MS = 1000


#: a valve command the board has not answered within this long was not heard, ms
VALVE_ANSWER_MS = 2000


def _now_ms() -> int:
    return int(time.time() * 1000)


def _mss(sec: float) -> str:
    t = max(0, int(sec))
    return f"{t // 60}:{t % 60:02d}"


def _age(ms: float) -> str:
    h = ms / 3600_000
    return f"{h:.0f} h" if h < 48 else f"{h / 24:.0f} days"


@dataclass
class Numbers:
    co2_live: float = NAN
    #: the latest clean breath's own EtCO2 (no averaging over breaths)
    etco2: float = NAN
    rr: float = NAN
    fico2: float = NAN
    flow: float = NAN
    peak_flow: float = NAN
    pneumo_flow: float = NAN
    pneumo_pa: float = NAN
    vt: float = NAN
    mv: float = NAN
    volts: list[float] = field(default_factory=list)
    #: why the latest breath was left out of the numbers, if it was
    rejected: str = ""
    #: expired volume of the latest breath, mL
    vte: float = NAN
    #: (inspired − expired) / inspired volume over the last few breaths, %
    volume_mismatch_pct: float = NAN
    #: how long after expiration begins the CO2 rises, s (median of recent breaths)
    co2_lag_sec: float = NAN


@dataclass
class TrendPoint:
    #: wall clock, s
    t: float
    etco2: float
    mv: float
    vt: float
    rr: float
    #: the breath's quality; only "ok" points are drawn (see processing/denoise.py)
    quality: str = "ok"
    #: the breath's own minute ventilation (VT x 60 / period): what the response is fitted to
    mv_breath: float = NAN
    #: identifies the point (for taking it out of the response fit by hand)
    key: int = 0
    #: the breath's number in the recording, if one was running
    rec_n: int | None = None
    #: taken out of the response fit by hand
    excluded: bool = False


@dataclass
class Marker:
    id: int
    #: wall clock, ms
    t: float
    label: str


@dataclass
class TestState:
    """Where the rebreathing test stands, from its markers (see ``test_window``)."""

    __test__ = False  # not a pytest class

    #: 'idle' | 'baseline' | 'rebreathing' | 'ended'
    phase: str
    window: TestWindow
    #: seconds in the current phase (rebreathing: since the valve was turned)
    elapsed_sec: float = 0.0
    #: the rebreathing time limit, s (0 = none)
    limit_sec: float = 0.0
    #: baseline only: is breathing steady enough to start, and why
    stable: bool = False
    stable_text: str = ""
    #: one line for the screen
    text: str = ""
    #: rebreathing only: 'calibrating' (the first breaths are watched, not fitted), 'settling'
    #: (calibrated, still inside the seconds left out of the fit) or 'recording' (the
    #: response is being recorded); '' outside rebreathing
    stage: str = ""

    # which of the three test keys make sense now
    @property
    def can_baseline(self) -> bool:
        return self.phase != "rebreathing"

    @property
    def can_start(self) -> bool:
        return self.phase != "rebreathing"

    @property
    def can_end(self) -> bool:
        return self.phase == "rebreathing"

    @property
    def can_emergency(self) -> bool:
        return self.phase == "rebreathing"


@dataclass
class LogLine:
    t: float
    text: str
    level: str = "info"  # 'info' | 'alarm' | 'error'


@dataclass
class RecordingState:
    active: bool
    started_at: float
    file_name: str
    bytes: int
    stored: bool
    write_error: str | None
    library_version: int
    folder: str


@dataclass
class Snapshot:
    now: float
    status: str  # 'idle' | 'connecting' | 'connected' | 'error'
    status_detail: str
    source_kind: str | None
    source_label: str
    info: dict[str, str] | None
    rate_hz: float
    measured_rate_hz: float
    received: int
    dropped: int
    drop_rate: float
    bad_lines: int
    numbers: Numbers
    stale: dict[str, bool]
    breath_stale: bool
    alarms: list[AlarmRecord]
    silence_ms: float
    audio_armed: bool
    audio_backend: str
    recording: RecordingState
    frozen: bool
    trend_version: int
    settings: Settings
    channels: dict
    using_file_calibration: bool
    replay_progress: float | None
    #: a previously used Arduino that is plugged in and can be reopened in one click
    known_port: str | None
    awaiting_reconnect: bool
    i2c_scan: str | None
    test: TestState = field(default_factory=lambda: TestState("idle", TestWindow(None, None, None)))
    #: where the board's valve output stands: 'bag', 'air', or None if the device has none
    valve: str | None = None
    #: the operator turned the alarms off (``MonitorEngine.disarm_alarms``): nothing sounds,
    #: flashes or lights the board until they are turned back on
    alarms_off: bool = False
    #: the board in use: 'digital' (Uno R4, SFM3300-250-D + SprintIR-R, units on the line) or
    #: 'analog' (ADS1115, volts on the line)
    hardware: str = "analog"
    #: one flow sensor does everything, so there is one flow waveform, not two
    single_flow: bool = False
    #: the Capnostream's own numbers (etco2, fico2, rr, spo2, pr) while one is the CO2
    #: source, from its last 5 s; None without one
    capno: dict | None = None
    #: when the program started (same clock as ``now``)
    started_at: float = 0.0
    #: a replayed recording is paused; see ``MonitorEngine.set_paused``
    paused: bool = False
    #: the source can be paused: only a replayed recording (never a live device or the simulator)
    can_pause: bool = False
    #: a replay has played the whole recording and is showing all of it
    replay_at_end: bool = False
    #: a replay's speed, and how far into the recording it has played (s) and how long it is
    replay_speed: float | None = None
    replay_pos_s: float | None = None
    replay_len_s: float | None = None
    #: the recording continues an earlier session file (its name), if it was resumed
    resumed_from: str | None = None
    #: where the barometric pressure comes from, for the settings screen ("" = typed in)
    barometer: str = ""
    #: the CO2 delay the breaths say is right, ms (NaN: not enough clean breaths yet)
    suggested_co2_delay_ms: float = math.nan


class EngineClock:
    """The engine's clock, ms. Normally the computer's clock (``base``, plus an offset
    that keeps it running on smoothly after a replay); while a recording is replayed it
    is the recording's own time (``follow``), so the trends, the test timers and the
    alarm delays come out as they were at any replay speed, paused, or jumped forward.

    Attributes it does not have itself (``t`` of a test's fake clock) are the base clock's."""

    def __init__(self, base: Callable[[], float]) -> None:
        object.__setattr__(self, "base", base)
        object.__setattr__(self, "offset", 0.0)
        object.__setattr__(self, "following", None)

    def __call__(self) -> float:
        f = self.following
        return f if f is not None else self.base() + self.offset

    def follow(self, t_ms: float) -> None:
        object.__setattr__(self, "following", t_ms)

    def release(self) -> None:
        """Back on the computer's clock, carrying on from where the followed time was."""
        f = self.following
        if f is not None:
            object.__setattr__(self, "offset", max(self.offset, f - self.base()))
            object.__setattr__(self, "following", None)

    def __getattr__(self, name: str):
        return getattr(self.base, name)

    def __setattr__(self, name: str, value) -> None:
        if name in ("base", "offset", "following"):
            object.__setattr__(self, name, value)
        else:
            setattr(self.base, name, value)


@dataclass
class StopResult:
    file_name: str
    path: Path | None
    rec: SessionRecord | None
    error: str | None = None


@dataclass
class CaptureResult:
    volts: float
    value: float
    n: int


def simulator_encoders(digital: bool = False) -> Encoders:
    """The simulator's "true" sensors: the bundled default calibration, inverted (for the
    digital board that is 1:1, since its lines carry units)."""
    d = DEFAULT_DIGITAL_CHANNELS if digital else DEFAULT_CHANNELS
    c = d["channels"]
    return Encoders(
        co2=lambda pct: invert_calibration(c["co2"]["calibration"], pct),
        flow=lambda lpm: invert_calibration(c["flow"]["calibration"], lpm),
        pneumo=lambda pa: invert_calibration(c["pneumo"]["calibration"], pa),
    )


def sim_clipping(core, exp: dict) -> list[str]:
    """The simulated sensors whose signal would pass the ADC rails at the current
    peak flows (so the values set in the simulation panel cannot all be measured)."""
    if "insp_flow" not in exp:  # apnea: nothing flows
        return []
    p = core.model.params
    lo, hi = core._rail_low_v + 0.01, core._rail_high_v - 0.01
    enc = core.encoders
    out = []
    flows = (exp["insp_flow"], -exp["exp_flow"])
    if not p.flow_disconnected and any(not lo < enc.flow(p.flow_gain * q + p.flow_offset_lpm) < hi for q in flows):
        out.append("flow sensor")
    if not p.pneumo_disconnected and any(not lo < enc.pneumo(q / p.k_pneumo) < hi for q in flows):
        out.append("pneumotach")
    return out
