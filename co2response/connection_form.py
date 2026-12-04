"""What the Connection screen offers, with no UI code.

The desktop window (``ui/settings/connection.py``) and the browser page
(``web/settings_view.py``) reach the Arduino differently (the computer's serial
ports; Web Serial), so each draws its own USB card. Everything else on the screen
is the same, and is here: the choices, the limits, the wording and the checks.
"""

from __future__ import annotations

from typing import Any

from .sim.controls import SITUATION_BY_ID, SITUATIONS

SIM_NOTE = "Realistic breathing signals through the same processing as the Arduino, so every screen can be tried without hardware. "
SIM_ADJUSTED = "Values changed by hand in the simulation panel."

#: a Capnostream 35's serial speeds (docs/capnostream.md); --capture finds the right one
CAPNO_BAUDS = [9600, 19200, 38400, 57600, 115200]
CAPNO_UNITS = [("mmHg", "mmHg"), ("%", "%"), ("kPa", "kPa")]

BRIDGE_LABEL = "Server address"


def status_text(s: Any) -> str:
    """The connection in a few words, from a ``Snapshot``."""
    return {"connected": f"connected to {s.source_label}", "connecting": "connecting…", "error": f"lost ({s.status_detail})"}.get(s.status, "not connected")


def device_info(s: Any) -> list[tuple[str, str]]:
    """What the connected device said about itself."""
    return [(str(k), str(v)) for k, v in (s.info or {"INFO": "waiting for reply"}).items()]


def situation_options() -> list[tuple[str, str]]:
    return [(x.id, f"{x.group}: {x.label}") for x in SITUATIONS]


def situation_hint(sim: Any) -> str:
    """What the chosen situation is, or that its values have since been changed."""
    sit = SITUATION_BY_ID.get(sim.preset)
    return sit.description if sit and not sim.adjusted else SIM_ADJUSTED


def sim_button(s: Any) -> str:
    return "Restart simulator" if s.source_kind == "simulator" else "Start simulator"


def replayable(library: Any) -> list:
    """The saved sessions that can be replayed (not the one being recorded)."""
    return [r for r in library.list() if r.status != "recording"]


def for_replay(session: Any) -> Any:
    """A parsed session, if there is anything in it to replay."""
    if not session.n:
        raise ValueError("it has no samples")
    return session
