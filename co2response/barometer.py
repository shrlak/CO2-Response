"""The lab's barometric pressure, looked up from where the lab is.

The barometric pressure (P_B) turns the CO2 sensor's % into mmHg
(P_CO2 = %/100 × P_B), so a wrong P_B scales every EtCO2 number, graph and alarm.
760 mmHg in Pittsburgh, where it is usually near 735, reads 3.4 % high: about 2 mmHg
at the 60 mmHg warning limit. It also moves with the weather by up to about ±15 mmHg.

Where the lab is, in this order:

1. the place typed in Settings: a name found with Open-Meteo's geocoder, or
   "latitude, longitude"
2. this computer's location (location services: GPS or Wi-Fi), where the browser or
   the computer offers it and the setting allows it
3. the internet address's city (GeoJS). A location coarser than ``IP_MAX_KM`` is not
   used: an address placed only by its country would give that country's middle

The pressure: Open-Meteo's current surface pressure there (the pressure at the
ground, not the sea-level pressure of a weather map), moved to the lab's own
elevation when one is entered (about 0.09 mmHg less per metre up).

Coordinates are rounded to 0.01° (about 1 km) before they leave the computer.

Nothing here touches a user interface or the monitor. The engine decides when to look
(``Barometer``) and never changes the pressure during a recording; each front end
supplies how to fetch (a thread on the desktop and in the terminal, the browser's
``fetch`` in the browser).
"""

from __future__ import annotations

import asyncio
import json
import math
import re
import subprocess
import sys
import threading
import time
import urllib.parse
from dataclasses import dataclass
from typing import Any, Awaitable, Callable

#: 1 hPa in mmHg
HPA_TO_MMHG = 0.750061683
#: what a looked-up pressure must be inside to be used, mmHg (the settings range)
PB_MIN, PB_MAX = 500.0, 800.0
#: how often the pressure is looked up again, s
REFRESH_S = 30 * 60
#: after a failure, s
RETRY_S = 5 * 60
#: an internet-address location less certain than this, km, is not used
IP_MAX_KM = 50.0
#: a location from this computer older than this is asked for again, s
DEVICE_MAX_AGE_S = 30 * 60

GEOCODE_URL = "https://geocoding-api.open-meteo.com/v1/search"
FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
IP_URL = "https://get.geojs.io/v1/ip/geo.json"

SOURCE_TEXT = {
    "place": "the place entered",
    "coords": "the coordinates entered",
    "device": "this computer's location",
    "ip": "the internet address's city",
}

# hypsometric equation: P(h2) = P(h1) · exp(−g·M·(h2 − h1) / (R·T))
_G, _M, _R = 9.80665, 0.0289644, 8.314462618


@dataclass(frozen=True)
class Fix:
    """Where the lab is."""

    lat: float
    lon: float
    #: 'place' | 'coords' | 'device' | 'ip'
    source: str
    #: a name for it, e.g. "Pittsburgh, Pennsylvania"
    label: str = ""
    #: how uncertain the position is, km (NaN: not known)
    accuracy_km: float = math.nan
    #: when it was found (time.time(), s)
    at: float = 0.0


@dataclass(frozen=True)
class Reading:
    """A looked-up barometric pressure."""

    mm_hg: float
    #: where the lab was found: 'place' | 'coords' | 'device' | 'ip'
    source: str
    #: the place's name, or its rounded coordinates
    place: str
    lat: float
    lon: float
    #: the elevation the pressure is for, m: the lab's if entered, else the ground's there
    elevation_m: float
    #: True when the lab's elevation was entered (not the ground's at the location)
    elevation_entered: bool
    #: the weather's own time (UTC, ISO 8601, e.g. "2026-12-14T10:30")
    weather_time: str

    def describe(self) -> str:
        """e.g. "733.1 mmHg at Pittsburgh, Pennsylvania (the place entered), 280 m"."""
        elev = f"{self.elevation_m:.0f} m{'' if self.elevation_entered else ' ground level'}"
        return f"{self.mm_hg:.1f} mmHg at {self.place} ({SOURCE_TEXT.get(self.source, self.source)}), {elev}"

    def event_text(self) -> str:
        """The line written into a recording's events."""
        return (
            f"BAROMETER {self.mm_hg:.1f} mmHg looked up: {self.place} ({self.source}, {self.lat:.2f}, {self.lon:.2f}), "
            f"elevation {self.elevation_m:.0f} m {'entered' if self.elevation_entered else '(ground)'}, weather at {self.weather_time} UTC, Open-Meteo"
        )


@dataclass(frozen=True)
class Request:
    """What to look up, from the settings at the time."""

    #: what was typed as the lab's location ("" = find it)
    place: str = ""
    #: the lab's elevation, m (None: the ground's at the location)
    elevation_m: float | None = None
    #: allowed to ask this computer (or the browser) where it is
    use_device: bool = True
    #: a location the front end already has (e.g. from Qt's positioning)
    device: Fix | None = None


class BarometerError(Exception):
    """The pressure could not be looked up; the message says why, for the operator."""


FetchJson = Callable[[str], Awaitable[Any]]
Locate = Callable[[], Awaitable["Fix | None"]]
Deliver = Callable[["Reading | None", str], None]


# ------------------------------------------------------------------ parsing


_COORDS = re.compile(r"^\s*([-+]?\d+(?:\.\d+)?)\s*[,;\s]\s*([-+]?\d+(?:\.\d+)?)\s*$")


def parse_coords(text: str) -> tuple[float, float] | None:
    """ "40.443, -79.943" → (40.443, -79.943); None if it is not a latitude and longitude."""
    m = _COORDS.match(text or "")
    if not m:
        return None
    lat, lon = float(m.group(1)), float(m.group(2))
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        return None
    return lat, lon


def _num(v: Any) -> float:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return math.nan
    return f if math.isfinite(f) else math.nan


def geocode_url(name: str) -> str:
    # Open-Meteo's geocoder matches a place name, not a whole address: keep the first part
    # ("Pittsburgh, PA" → "Pittsburgh"); the rest is used to choose among the results
    first = name.split(",")[0].strip()
    return f"{GEOCODE_URL}?{urllib.parse.urlencode({'name': first, 'count': 10, 'language': 'en', 'format': 'json'})}"


def parse_geocode(data: Any, name: str) -> Fix | None:
    """The best match in a geocoder answer for ``name`` ("Pittsburgh, PA": a result in a
    region or country that matches "PA" is preferred), or None."""
    results = data.get("results") if isinstance(data, dict) else None
    if not isinstance(results, list) or not results:
        return None
    rest = [p.strip().lower() for p in name.split(",")[1:] if p.strip()]

    def score(r: dict) -> int:
        hay = " ".join(str(r.get(k, "")) for k in ("admin1", "admin2", "country", "country_code")).lower()
        codes = {str(r.get("country_code", "")).lower()} | _state_codes(str(r.get("admin1", "")))
        return sum(1 for p in rest if p in hay.split() or p in codes or (len(p) > 3 and p in hay))

    cands = [r for r in results if isinstance(r, dict) and math.isfinite(_num(r.get("latitude"))) and math.isfinite(_num(r.get("longitude")))]
    if not cands:
        return None
    best = max(cands, key=score)  # max keeps the geocoder's own order among equals
    if rest and score(best) == 0:
        return None  # "Pittsburgh, Kansas" must not quietly become Pittsburgh, Pennsylvania
    parts = [str(best.get("name", "")).strip(), str(best.get("admin1", "")).strip()]
    label = ", ".join(p for p in parts if p) or name
    return Fix(_num(best["latitude"]), _num(best["longitude"]), "place", label, at=time.time())


#: US state names → their two-letter codes, so "Pittsburgh, PA" matches admin1 "Pennsylvania"
_US_STATES = {
    "alabama": "al", "alaska": "ak", "arizona": "az", "arkansas": "ar", "california": "ca", "colorado": "co", "connecticut": "ct",
    "delaware": "de", "florida": "fl", "georgia": "ga", "hawaii": "hi", "idaho": "id", "illinois": "il", "indiana": "in", "iowa": "ia",
    "kansas": "ks", "kentucky": "ky", "louisiana": "la", "maine": "me", "maryland": "md", "massachusetts": "ma", "michigan": "mi",
    "minnesota": "mn", "mississippi": "ms", "missouri": "mo", "montana": "mt", "nebraska": "ne", "nevada": "nv", "new hampshire": "nh",
    "new jersey": "nj", "new mexico": "nm", "new york": "ny", "north carolina": "nc", "north dakota": "nd", "ohio": "oh", "oklahoma": "ok",
    "oregon": "or", "pennsylvania": "pa", "rhode island": "ri", "south carolina": "sc", "south dakota": "sd", "tennessee": "tn", "texas": "tx",
    "utah": "ut", "vermont": "vt", "virginia": "va", "washington": "wa", "west virginia": "wv", "wisconsin": "wi", "wyoming": "wy",
    "district of columbia": "dc",
}  # fmt: skip


def _state_codes(admin1: str) -> set[str]:
    code = _US_STATES.get(admin1.strip().lower())
    return {code} if code else set()


def parse_ip(data: Any) -> Fix | None:
    """GeoJS's answer → the internet address's city, or None when it is too coarse to use."""
    if not isinstance(data, dict):
        return None
    lat, lon = _num(data.get("latitude")), _num(data.get("longitude"))
    acc = _num(data.get("accuracy"))
    city = str(data.get("city") or "").strip()
    if not (math.isfinite(lat) and math.isfinite(lon)) or not city or (math.isfinite(acc) and acc > IP_MAX_KM):
        return None
    region = str(data.get("region") or "").strip()
    return Fix(lat, lon, "ip", ", ".join(p for p in (city, region) if p), accuracy_km=acc, at=time.time())


def pressure_url(lat: float, lon: float) -> str:
    q = {
        "latitude": f"{round(lat, 2):.2f}",
        "longitude": f"{round(lon, 2):.2f}",
        "current": "surface_pressure,temperature_2m",
        "timezone": "UTC",
    }
    return f"{FORECAST_URL}?{urllib.parse.urlencode(q)}"


def at_elevation(p_hpa: float, from_m: float, to_m: float, temp_c: float = 15.0) -> float:
    """A pressure at ``from_m`` moved to ``to_m`` (hypsometric equation, at the air
    temperature there; 15 °C if not known)."""
    t = (temp_c if math.isfinite(temp_c) else 15.0) + 273.15
    return p_hpa * math.exp(-_G * _M * (to_m - from_m) / (_R * t))


def parse_pressure(data: Any, elevation_m: float | None) -> tuple[float, float, str]:
    """Open-Meteo's answer → (mmHg at the lab, the elevation it is for in m, the weather's time).
    Raises ``BarometerError`` if the answer has no usable pressure."""
    cur = data.get("current") if isinstance(data, dict) else None
    if not isinstance(cur, dict):
        raise BarometerError("the weather service gave no current conditions")
    p = _num(cur.get("surface_pressure"))
    ground = _num(data.get("elevation"))
    if not math.isfinite(p):
        raise BarometerError("the weather service gave no surface pressure")
    elev = ground if math.isfinite(ground) else 0.0
    if elevation_m is not None and math.isfinite(elevation_m) and math.isfinite(ground):
        p = at_elevation(p, ground, elevation_m, _num(cur.get("temperature_2m")))
        elev = elevation_m
    mm = p * HPA_TO_MMHG
    if not PB_MIN <= mm <= PB_MAX:
        raise BarometerError(f"the looked-up pressure ({mm:.0f} mmHg) is outside {PB_MIN:.0f}-{PB_MAX:.0f} mmHg")
    return mm, elev, str(cur.get("time") or "")


# ------------------------------------------------------------------ the lookup


async def find_location(req: Request, fetch: FetchJson, locate: Locate | None = None) -> Fix:
    """Where the lab is (see the module's docstring for the order)."""
    place = (req.place or "").strip()
    if place:
        xy = parse_coords(place)
        if xy is not None:
            return Fix(xy[0], xy[1], "coords", f"{xy[0]:.2f}, {xy[1]:.2f}", at=time.time())
        try:
            fix = parse_geocode(await fetch(geocode_url(place)), place)
        except Exception as e:  # noqa: BLE001 - any network or parse failure is said the same way
            raise BarometerError(f'could not look up "{place}" ({_why(e)})') from e
        if fix is None:
            raise BarometerError(f'no place called "{place}" was found: check the spelling, or enter latitude, longitude')
        return fix
    if req.use_device:
        dev = req.device
        if dev is None or time.time() - dev.at > DEVICE_MAX_AGE_S:
            fresh = None
            if locate is not None:
                try:
                    fresh = await locate()
                except Exception:  # noqa: BLE001 - location services are optional
                    fresh = None
            dev = fresh or dev
        if dev is not None:
            return dev
    try:
        fix = parse_ip(await fetch(IP_URL))
    except Exception as e:  # noqa: BLE001
        raise BarometerError(f"could not find where this computer is ({_why(e)}); enter the lab's location") from e
    if fix is None:
        raise BarometerError("the internet address does not say which city this is; enter the lab's location")
    return fix


async def lookup(req: Request, fetch: FetchJson, locate: Locate | None = None) -> Reading:
    """Find the lab and look up its barometric pressure now. ``fetch(url)`` returns the
    decoded JSON at ``url``; ``locate()`` this computer's location, or None."""
    fix = await find_location(req, fetch, locate)
    try:
        data = await fetch(pressure_url(fix.lat, fix.lon))
    except Exception as e:  # noqa: BLE001
        raise BarometerError(f"the weather service did not answer ({_why(e)})") from e
    mm, elev, when = parse_pressure(data, req.elevation_m)
    return Reading(round(mm, 1), fix.source, fix.label, round(fix.lat, 2), round(fix.lon, 2), elev, req.elevation_m is not None, when)


def _why(e: BaseException) -> str:
    text = str(e).strip() or type(e).__name__
    return text[:120]


# ------------------------------------------------------------------ when to look


class Barometer:
    """When to look the pressure up, and what came back. No input or output of its own:
    the engine asks ``due``, starts a lookup, and hands the answer to ``finished``.
    Times are the computer's clock in ms."""

    def __init__(self) -> None:
        self.reading: Reading | None = None
        #: the last failure, for the operator ("" = none)
        self.error = ""
        self.busy = False
        #: when the next lookup is due, ms (0 = at once)
        self.next_at = 0.0
        #: when the last one finished, ms
        self.checked_at = math.nan
        #: a pressure that came while a recording was on: used when it stops
        self.pending: Reading | None = None
        #: bumped whenever what to look up changes: an answer to an older question is dropped
        self.generation = 0
        self._asked = 0

    def due(self, now_ms: float) -> bool:
        return not self.busy and now_ms >= self.next_at

    def soon(self, changed: bool = False) -> None:
        """Look again at the next chance: Look up now, or (``changed``) the settings that
        say where the lab is changed, so a lookup still running answers the old question."""
        self.next_at = 0.0
        if changed:
            self.generation += 1
            self.pending = None

    def started(self) -> int:
        """A lookup starts; returns its generation, to hand back to ``finished``."""
        self.busy = True
        self._asked = self.generation
        return self.generation

    def finished(self, now_ms: float, reading: Reading | None, error: str = "", generation: int | None = None) -> bool:
        """A lookup ended. False if its answer is out of date (dropped, and asked again)."""
        self.busy = False
        if (self._asked if generation is None else generation) != self.generation:
            self.next_at = 0.0
            return False
        self.checked_at = now_ms
        if reading is not None:
            self.reading, self.error = reading, ""
            self.next_at = now_ms + REFRESH_S * 1000
        else:
            self.error = error or "unknown error"
            self.next_at = now_ms + RETRY_S * 1000
        return True


# ------------------------------------------------------------------ fetching (desktop and terminal)


def _ssl_context():
    import ssl

    try:
        import certifi

        return ssl.create_default_context(cafile=certifi.where())
    except ImportError:
        return ssl.create_default_context()


def default_get_json(url: str) -> Any:
    import urllib.request

    from . import APP_NAME, __version__

    req = urllib.request.Request(url, headers={"User-Agent": f"{APP_NAME}/{__version__}", "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=15, context=_ssl_context()) as r:
        return json.loads(r.read().decode("utf-8"))


#: Windows location services (Settings > Privacy > Location), through the .NET
#: GeoCoordinateWatcher that every Windows PowerShell has: no extra software
_WINDOWS_LOCATE = r"""
Add-Type -AssemblyName System.Device
$w = New-Object System.Device.Location.GeoCoordinateWatcher
$w.Start()
$n = 0
while (($w.Status -ne 'Ready') -and ($w.Permission -ne 'Denied') -and ($n -lt 100)) { Start-Sleep -Milliseconds 100; $n++ }
$c = $w.Position.Location
$w.Stop()
if ($c.IsUnknown) { exit 1 }
$inv = [Globalization.CultureInfo]::InvariantCulture
[string]::Format($inv, '{0},{1},{2}', $c.Latitude, $c.Longitude, $c.HorizontalAccuracy)
"""


def parse_windows_location(text: str) -> Fix | None:
    parts = (text or "").strip().splitlines()[-1:] or [""]
    bits = parts[0].split(",")
    if len(bits) != 3:
        return None
    lat, lon, acc_m = (_num(b) for b in bits)
    if not (math.isfinite(lat) and math.isfinite(lon)) or not (-90 <= lat <= 90 and -180 <= lon <= 180):
        return None
    return Fix(lat, lon, "device", f"{lat:.2f}, {lon:.2f}", accuracy_km=acc_m / 1000 if math.isfinite(acc_m) else math.nan, at=time.time())


def windows_location(run: Callable = subprocess.run) -> Fix | None:
    """This computer's location from Windows location services, or None (another
    system, location services off, or no answer within about 10 s)."""
    if sys.platform != "win32":
        return None
    try:
        r = run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", _WINDOWS_LOCATE],
            capture_output=True,
            text=True,
            timeout=20,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return parse_windows_location(r.stdout) if r.returncode == 0 else None


def thread_fetcher(get_json: Callable[[str], Any] = default_get_json, os_locate: Callable[[], Fix | None] = windows_location) -> Callable[[Request, Deliver], None]:
    """A fetcher for the engine that looks the pressure up on a background thread
    (the desktop window and the terminal monitor). ``deliver`` is called on that thread."""

    def fetch(req: Request, deliver: Deliver) -> None:
        def work() -> None:
            async def get(url: str) -> Any:
                return get_json(url)

            async def locate() -> Fix | None:
                return os_locate()

            try:
                deliver(asyncio.run(lookup(req, get, locate)), "")
            except BarometerError as e:
                deliver(None, str(e))
            except Exception as e:  # noqa: BLE001 - a lookup must never take the monitor down
                deliver(None, _why(e))

        threading.Thread(target=work, name="barometer", daemon=True).start()

    return fetch
