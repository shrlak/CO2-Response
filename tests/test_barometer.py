"""Looking up the barometric pressure from where the lab is (co2response/barometer.py),
and how the engine uses it. No test touches the network: the fetcher is a stand-in that
answers with recorded service replies."""

import asyncio
import dataclasses
import json
import math
import time

import pytest
from test_engine import Clock, make_engine, run

from co2response import barometer as bm
from co2response.forms import BAROMETER_FIELDS, patch_for
from co2response.processing.metrics import suggest_co2_delay_ms
from co2response.settings import BarometerSettings, ProcessingOptions, SettingsStore, sanitize_barometer, sanitize_processing

# replies recorded from the real services (Dec 2026), trimmed
FORECAST = {
    "latitude": 40.4349,
    "longitude": -79.93617,
    "elevation": 313.0,
    "current": {"time": "2026-12-14T10:30", "interval": 900, "surface_pressure": 977.4, "pressure_msl": 1014.7, "temperature_2m": 11.2},
}
GEOCODE = {
    "results": [
        {"name": "Pittsburgh", "latitude": 40.44062, "longitude": -79.99589, "elevation": 233.0, "country_code": "US", "admin1": "Pennsylvania", "country": "United States"},
        {"name": "Pittsburg", "latitude": 37.41088, "longitude": -94.70496, "elevation": 279.0, "country_code": "US", "admin1": "Kansas", "country": "United States"},
    ]
}
IP_CITY = {"accuracy": 5, "latitude": "40.4406", "longitude": "-79.9959", "city": "Pittsburgh", "region": "Pennsylvania", "country_code": "US"}
#: an address placed only by its country: the middle of the United States
IP_COUNTRY = {"accuracy": 1000, "latitude": "37.751", "longitude": "-97.822", "country_code": "US"}


def fake_fetch(answers: dict, seen: list | None = None):
    async def fetch(url: str):
        if seen is not None:
            seen.append(url)
        for start, answer in answers.items():
            if url.startswith(start):
                if isinstance(answer, Exception):
                    raise answer
                return answer
        raise OSError(f"no answer for {url}")

    return fetch


def lookup(req, answers, seen=None, locate=None):
    return asyncio.run(bm.lookup(req, fake_fetch(answers, seen), locate))


# ------------------------------------------------------------------ parsing


def test_coordinates_typed_in():
    assert bm.parse_coords("40.443, -79.943") == (40.443, -79.943)
    assert bm.parse_coords(" 40.443 -79.943 ") == (40.443, -79.943)
    assert bm.parse_coords("Pittsburgh") is None
    assert bm.parse_coords("95, 10") is None  # no latitude past the pole


def test_ground_pressure_in_mmhg():
    mm, elev, when = bm.parse_pressure(FORECAST, None)
    assert mm == pytest.approx(977.4 * 0.750062, abs=0.01)  # 733.1 mmHg: the ground's, not sea level's 761
    assert elev == 313 and when == "2026-12-14T10:30"


def test_lab_elevation_moves_the_pressure_about_009_mmhg_a_metre():
    ground, _, _ = bm.parse_pressure(FORECAST, None)
    up, elev, _ = bm.parse_pressure(FORECAST, 413.0)  # 100 m above the ground there
    assert elev == 413
    assert ground - up == pytest.approx(8.6, abs=0.5)
    assert bm.parse_pressure(FORECAST, 313.0)[0] == pytest.approx(ground)


def test_an_impossible_pressure_is_refused():
    bad = {"elevation": 0, "current": {"surface_pressure": 120.0}}
    with pytest.raises(bm.BarometerError, match="outside"):
        bm.parse_pressure(bad, None)
    with pytest.raises(bm.BarometerError):
        bm.parse_pressure({"current": {}}, None)


def test_place_names_pick_the_matching_state():
    fix = bm.parse_geocode(GEOCODE, "Pittsburgh, PA")
    assert fix.label == "Pittsburgh, Pennsylvania" and fix.lat == pytest.approx(40.44, abs=0.01)
    assert bm.parse_geocode(GEOCODE, "Pittsburg, Kansas").label == "Pittsburg, Kansas"
    # a place that names a state none of the results is in is not guessed
    assert bm.parse_geocode(GEOCODE, "Pittsburgh, Ohio") is None
    assert bm.parse_geocode({"results": []}, "Nowhere") is None
    assert "name=Pittsburgh&" in bm.geocode_url("Pittsburgh, PA")


def test_internet_address_location_must_be_a_city():
    assert bm.parse_ip(IP_CITY).label == "Pittsburgh, Pennsylvania"
    assert bm.parse_ip(IP_COUNTRY) is None  # Kansas's pressure would be about 40 mmHg off
    assert bm.parse_ip({"accuracy": 200, "latitude": "1", "longitude": "2", "city": "X"}) is None


def test_coordinates_sent_are_rounded_to_about_a_kilometre():
    url = bm.pressure_url(40.443211, -79.943987)
    assert "latitude=40.44&" in url and "longitude=-79.94&" in url


def test_windows_location_services_answer():
    fix = bm.parse_windows_location("40.4432,-79.9439,65\r\n")
    assert (fix.lat, fix.lon, fix.source) == (40.4432, -79.9439, "device")
    assert fix.accuracy_km == pytest.approx(0.065)
    assert bm.parse_windows_location("") is None
    assert bm.parse_windows_location("NaN,NaN,NaN") is None


def test_windows_location_services_only_asked_on_windows(monkeypatch):
    from types import SimpleNamespace

    calls = []

    def powershell(cmd, **kw):
        calls.append(cmd)
        return SimpleNamespace(returncode=0, stdout="40.4432,-79.9439,65\r\n")

    monkeypatch.setattr(bm.sys, "platform", "darwin")
    assert bm.windows_location(run=powershell) is None and calls == []
    monkeypatch.setattr(bm.sys, "platform", "win32")
    fix = bm.windows_location(run=powershell)
    assert (fix.lat, fix.lon, fix.source) == (40.4432, -79.9439, "device") and calls[0][0] == "powershell"
    # location services off or not allowed: the script exits 1
    assert bm.windows_location(run=lambda *a, **k: SimpleNamespace(returncode=1, stdout="")) is None


# ------------------------------------------------------------------ the lookup


def test_a_typed_place_comes_first():
    seen = []
    r = lookup(bm.Request(place="Pittsburgh, PA"), {bm.GEOCODE_URL: GEOCODE, bm.FORECAST_URL: FORECAST}, seen)
    assert (r.source, r.place, r.mm_hg) == ("place", "Pittsburgh, Pennsylvania", 733.1)
    assert not any(u.startswith(bm.IP_URL) for u in seen)  # the internet address is not looked up
    assert "Pittsburgh, Pennsylvania (the place entered)" in r.describe()


def test_typed_coordinates_need_no_geocoder():
    seen = []
    r = lookup(bm.Request(place="40.443, -79.943", elevation_m=290), {bm.FORECAST_URL: FORECAST}, seen)
    assert r.source == "coords" and len(seen) == 1
    assert r.elevation_entered and r.elevation_m == 290 and r.mm_hg > 733.1


def test_a_place_that_is_not_found_says_so():
    with pytest.raises(bm.BarometerError, match="no place called"):
        lookup(bm.Request(place="Atlantis"), {bm.GEOCODE_URL: {"results": []}, bm.FORECAST_URL: FORECAST})


def test_this_computers_location_before_the_internet_address():
    here = bm.Fix(40.4432, -79.9439, "device", "40.44, -79.94", at=time.time())

    async def locate():
        return here

    seen = []
    r = lookup(bm.Request(), {bm.FORECAST_URL: FORECAST, bm.IP_URL: IP_CITY}, seen, locate)
    assert r.source == "device" and not any(u.startswith(bm.IP_URL) for u in seen)
    # a location the front end already had is used without asking again
    r = lookup(bm.Request(device=here), {bm.FORECAST_URL: FORECAST}, locate=lambda: pytest.fail("asked"))
    assert r.source == "device"


def test_without_location_services_the_city_of_the_internet_address():
    async def nowhere():
        return None

    r = lookup(bm.Request(), {bm.FORECAST_URL: FORECAST, bm.IP_URL: IP_CITY}, locate=nowhere)
    assert (r.source, r.place) == ("ip", "Pittsburgh, Pennsylvania")
    # not allowed to ask: straight to the internet address
    r = lookup(bm.Request(use_device=False), {bm.FORECAST_URL: FORECAST, bm.IP_URL: IP_CITY}, locate=lambda: pytest.fail("asked"))
    assert r.source == "ip"


def test_a_country_level_internet_address_is_not_used():
    with pytest.raises(bm.BarometerError, match="enter the lab's location"):
        lookup(bm.Request(use_device=False), {bm.FORECAST_URL: FORECAST, bm.IP_URL: IP_COUNTRY})


def test_no_network_is_an_error_with_a_reason():
    with pytest.raises(bm.BarometerError, match="did not answer"):
        lookup(bm.Request(place="40.4, -79.9"), {bm.FORECAST_URL: OSError("offline")})


def test_the_desktop_fetcher_runs_on_a_thread_and_reports_failures():
    import threading

    got = []
    done = threading.Event()

    def deliver(r, e):
        got.append((r, e))
        done.set()

    fetch = bm.thread_fetcher(get_json=lambda url: FORECAST if url.startswith(bm.FORECAST_URL) else {}, os_locate=lambda: None)
    fetch(bm.Request(place="40.44, -79.94"), deliver)
    assert done.wait(5)
    assert got[0][0].mm_hg == 733.1 and got[0][1] == ""
    got.clear()
    done.clear()
    fetch(bm.Request(place="Atlantis"), deliver)
    assert done.wait(5)
    assert got[0][0] is None and "Atlantis" in got[0][1]


def test_when_to_look():
    b = bm.Barometer()
    assert b.due(0)
    b.started()
    assert not b.due(1e12)  # one lookup at a time
    b.finished(1000, None, "offline")
    assert b.error == "offline" and not b.due(1000 + 60_000) and b.due(1000 + bm.RETRY_S * 1000)
    r = bm.Reading(735.0, "ip", "Pittsburgh", 40.44, -79.99, 313, False, "")
    b.finished(2000, r)
    assert b.reading is r and b.error == "" and not b.due(2000 + bm.RETRY_S * 1000) and b.due(2000 + bm.REFRESH_S * 1000)
    b.soon()
    assert b.due(2001)


# ------------------------------------------------------------------ settings


def test_settings_keep_the_pressure_in_range():
    p = sanitize_processing(ProcessingOptions(barometric_mm_hg=0))
    assert p.barometric_mm_hg == 760  # 0 would divide by zero converting mmHg to %
    b = sanitize_barometer(BarometerSettings(place="  Pittsburgh  ", elevation_m=99999))
    assert b.place == "Pittsburgh" and b.elevation_m == 5000


def test_a_pressure_typed_in_before_this_version_is_kept(tmp_path):
    folder = tmp_path / "cfg"
    folder.mkdir()
    (folder / "settings.json").write_text(json.dumps({"processing": {"barometricMmHg": 735}}))
    s = SettingsStore(folder).load_settings()
    assert s.processing.barometric_mm_hg == 735 and not s.barometer.auto
    (folder / "settings.json").write_text(json.dumps({"processing": {"barometricMmHg": 760}}))
    assert SettingsStore(folder).load_settings().barometer.auto  # never set: look it up


def test_the_text_field():
    place = next(f for f in BAROMETER_FIELDS if f.key == "place")
    assert patch_for(place, BarometerSettings(), text="  Pittsburgh, PA ") == {"place": "Pittsburgh, PA"}
    assert patch_for(place, BarometerSettings(place="X"), text="X") == {}
    assert not place.shown(BarometerSettings(auto=False))


# ------------------------------------------------------------------ the engine


READING = bm.Reading(733.1, "place", "Pittsburgh, Pennsylvania", 40.44, -79.99, 313, False, "2026-12-14T10:30")


class FakeFetcher:
    def __init__(self, answer=READING, error=""):
        self.requests = []
        self.answer, self.error = answer, error
        self.deliver = None

    def __call__(self, req, deliver):
        self.requests.append(req)
        self.deliver = deliver
        deliver(self.answer, self.error)


def engine_with(tmp_path, fetcher=None):
    e = make_engine(tmp_path, clock=Clock())
    e.barometer_fetch = fetcher
    return e


def test_nothing_is_looked_up_without_a_fetcher(tmp_path):
    e = engine_with(tmp_path)
    e.tick()
    assert e.barometer.reading is None and e.settings.processing.barometric_mm_hg == 760
    assert "not available here" in e.snapshot().barometer
    assert not e.look_up_barometer()


def test_the_looked_up_pressure_is_used_and_saved(tmp_path):
    f = FakeFetcher()
    e = engine_with(tmp_path, f)
    e.update_settings(barometer=dataclasses.replace(e.settings.barometer, place="Pittsburgh, PA", elevation_m=290.0))
    e.tick()  # starts the lookup (answered at once)
    e.tick()  # takes the answer in
    assert f.requests[0].place == "Pittsburgh, PA" and f.requests[0].elevation_m == 290
    assert e.settings.processing.barometric_mm_hg == 733.1
    assert e.settings.barometer.auto  # set by the lookup, not by hand
    assert "733.1 mmHg at Pittsburgh" in e.settings.barometer.last
    assert "Looked up: 733.1 mmHg" in e.snapshot().barometer
    assert any("Barometric pressure 733.1" in line.text for line in e.log)
    assert e.pipeline.opts.barometric_mm_hg == 733.1  # the CO2 is converted with it at once
    assert SettingsStore(tmp_path / "cfg").load_settings().processing.barometric_mm_hg == 733.1
    e.tick()
    assert len(f.requests) == 1  # not again until it is due


def test_never_changed_during_a_recording(tmp_path):
    f = FakeFetcher()
    e = engine_with(tmp_path)
    e.connect("simulator")
    run(e, 1)
    e.start_recording()
    e.barometer_fetch = f
    e.look_up_barometer()
    e.tick()
    assert e.settings.processing.barometric_mm_hg == 760
    assert "when the recording stops" in e.snapshot().barometer
    e.stop_recording()
    e.tick()
    assert e.settings.processing.barometric_mm_hg == 733.1


def test_a_recording_says_where_its_pressure_came_from(tmp_path):
    f = FakeFetcher()
    e = engine_with(tmp_path, f)
    e.connect("simulator")
    run(e, 1)
    e.start_recording()
    run(e, 2)
    stop = e.stop_recording()
    text = stop.path.read_text()
    assert "BAROMETER 733.1 mmHg looked up: Pittsburgh" in text
    e2 = engine_with(tmp_path / "b")
    e2.update_settings(barometer=dataclasses.replace(e2.settings.barometer, auto=False))
    e2.connect("simulator")
    run(e2, 1)
    e2.start_recording()
    run(e2, 2)
    assert "BAROMETER 760 mmHg entered by hand" in e2.stop_recording().path.read_text()


def test_typing_a_pressure_turns_the_lookup_off(tmp_path):
    f = FakeFetcher()
    e = engine_with(tmp_path, f)
    e.tick()
    e.tick()
    e.update_settings(processing=dataclasses.replace(e.settings.processing, barometric_mm_hg=741.0))
    assert not e.settings.barometer.auto and e.settings.processing.barometric_mm_hg == 741
    assert "entered by hand" in e.snapshot().barometer
    e.barometer.soon()
    e.tick()
    assert e.settings.processing.barometric_mm_hg == 741  # nothing looked up while it is off
    assert len(f.requests) == 1


def test_changing_where_the_lab_is_looks_again(tmp_path):
    f = FakeFetcher()
    e = engine_with(tmp_path, f)
    e.tick()
    e.tick()
    e.update_settings(barometer=dataclasses.replace(e.settings.barometer, elevation_m=350.0))
    e.tick()
    assert len(f.requests) == 2 and f.requests[1].elevation_m == 350


def test_a_failed_lookup_keeps_the_pressure_and_says_why(tmp_path):
    f = FakeFetcher(answer=None, error="the weather service did not answer (offline)")
    e = engine_with(tmp_path, f)
    e.tick()
    e.tick()
    assert e.settings.processing.barometric_mm_hg == 760
    assert "did not answer (offline)" in e.snapshot().barometer


def test_the_device_location_goes_with_the_request(tmp_path):
    f = FakeFetcher()
    e = engine_with(tmp_path, f)
    e.device_location = bm.Fix(40.44, -79.94, "device", "here", at=time.time())
    e.tick()
    assert f.requests[0].device is e.device_location
    e.update_settings(barometer=dataclasses.replace(e.settings.barometer, use_device_location=False))
    e.tick()
    assert f.requests[1].device is None and not f.requests[1].use_device


def test_an_answer_to_an_old_question_is_dropped(tmp_path):
    held = []
    e = engine_with(tmp_path, lambda req, deliver: held.append((req, deliver)))
    e.tick()  # asks about "here"
    e.update_settings(barometer=dataclasses.replace(e.settings.barometer, place="Pittsburgh, PA"))
    held[0][1](dataclasses.replace(READING, mm_hg=700.0, place="somewhere else"), "")  # the old answer arrives
    e.tick()
    assert e.settings.processing.barometric_mm_hg == 760  # not used
    assert held[-1][0].place == "Pittsburgh, PA"  # asked again, about the new place
    held[-1][1](READING, "")
    e.tick()
    assert e.settings.processing.barometric_mm_hg == 733.1


def test_a_fetcher_that_raises_does_not_stop_the_monitor(tmp_path):
    def broken(req, deliver):
        raise RuntimeError("no network stack")

    e = engine_with(tmp_path, broken)
    e.tick()
    assert "no network stack" in e.barometer.error


# ------------------------------------------------------------------ the CO2 delay


def test_suggested_co2_delay_from_the_breaths():
    assert math.isnan(suggest_co2_delay_ms([1.0] * 4, 0))  # too few breaths
    assert suggest_co2_delay_ms([1.7, 1.8, 1.8, 1.9, math.nan, 1.8], 0) == 1600  # 1.8 s lag − 0.2 s washout
    assert suggest_co2_delay_ms([0.3] * 6, 1500) == 1600  # refines the delay in use
    assert suggest_co2_delay_ms([0.0] * 6, 100) == 0  # never below 0


def test_use_measured_delay_lines_a_late_co2_sensor_up(tmp_path):
    from test_processing import run_lines, sim_lines

    late, pipe = run_lines(sim_lines(60, co2_late=150))  # CO2 1.5 s late
    first = suggest_co2_delay_ms([b.co2_lag_sec for b in late[-10:]], pipe.co2_delay_sec * 1000)
    assert first == pytest.approx(1600, abs=60)  # 1.5 s, plus the simulator's 0.1 s more washout than assumed
    fixed, pipe = run_lines(sim_lines(60, co2_late=150), co2_delay_ms=first)
    again = suggest_co2_delay_ms([b.co2_lag_sec for b in fixed[-10:]], pipe.co2_delay_sec * 1000)
    assert again == pytest.approx(first, abs=30)  # pressing it again keeps it


def test_engine_puts_the_suggestion_into_the_settings(tmp_path):
    e = make_engine(tmp_path, clock=Clock())
    assert e.use_suggested_co2_delay() is None
    e.connect("simulator")
    run(e, 40)
    ms = e.snapshot().suggested_co2_delay_ms
    assert 0 <= ms <= 200  # the simulator has no sensor delay: only its 0.3 s washout
    assert e.use_suggested_co2_delay() == ms
    assert e.settings.processing.co2_delay_ms == ms


def test_location_check_says_which_location_services_the_app_can_use(monkeypatch, capsys):
    # the real check runs in its own process: loading Qt's positioning plugins here can
    # crash Qt's font loading in later tests (where PySide6-Addons is installed)
    import subprocess
    import sys

    import co2response.ui.location as loc
    from co2response.__main__ import main

    code = "import co2response.ui.location as l; print(isinstance(l.location_sources(), list))"
    run = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=120)
    assert run.stdout.strip() == "True", run.stderr  # [] where Qt's positioning is not installed
    monkeypatch.setattr(loc, "location_sources", lambda: ["corelocation"])
    assert main(["--location-check"]) == 0
    assert "Location services: corelocation" in capsys.readouterr().out
    monkeypatch.setattr(loc, "location_sources", lambda: [])
    assert main(["--location-check"]) == 1  # the release build fails on this
    assert "PySide6-Addons" in capsys.readouterr().out
