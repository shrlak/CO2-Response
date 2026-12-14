"""Settings in the browser: Connection, Calibration, Alarms, Recordings, General.
The same screens as the desktop window's settings."""

from __future__ import annotations

import dataclasses
import json
import math
from datetime import datetime
from typing import TYPE_CHECKING

from .. import __version__
from .. import calibration_draft as cd
from .. import connection_form as cf
from ..calibration_draft import CalDraft
from ..channels import CHANNEL_IDS, validate_channels
from ..engine.link_test import overall, report_text
from ..engine.monitor import Snapshot
from ..forms import BAROMETER_FIELDS, PROCESSING_FIELDS, TEST_FIELDS
from ..sim.controls import SITUATION_BY_ID
from ..storage.library import STATUS_LABELS
from ..storage.report import build_report, report_pdf
from ..storage.session_file import breaths_csv, events_csv, parse_session_text
from .dom import actions, as_float, btn, byid, data, download, editing_inside, esc, field, num, number_field, read_files, seg, select, set_html, stat, toast
from .spec_form import install_spec_actions, spec_form_html
from .views import alarm_form_html, duration, size_text, stamp

if TYPE_CHECKING:
    from .app import WebApp

TABS = [
    ("connection", "Connection"),
    ("calibration", "Calibration"),
    ("alarms", "Alarms"),
    ("data", "Recordings"),
    ("display", "General"),
]
LABEL = {"pass": "PASS", "warn": "CHECK", "fail": "FAIL", "info": "NOTE"}


class CalCard(CalDraft):
    """One channel's calibration card. What it does is ``CalDraft`` (shared with the
    desktop window); this adds what only the page needs to remember."""

    def __init__(self, cid: str, saved: dict) -> None:
        super().__init__(cid, saved)
        self.method = "manual"
        self.capturing: set[str] = set()


class SettingsView:
    def __init__(self, app: "WebApp") -> None:
        self.app = app
        self.tab = "connection"
        self.version = 0
        self._key = None
        self.cards = {cid: CalCard(cid, app.engine.channels["channels"][cid]) for cid in CHANNEL_IDS}
        self.replay: dict = {"id": None}
        self.check = {"seconds": 10, "job": None, "results": None, "ran": 0}
        self.confirm_del: str | None = None
        self.usage: tuple[float, float] | None = None
        self.persisted = False

    def bump(self) -> None:
        self.version += 1
        self.app.refresh()

    # ---------- shell

    def html(self) -> str:
        nav = "".join(f'<button class="navbtn" data-act="settings-tab" data-arg="{k}" id="nav-{k}">{esc(t)}</button>' for k, t in TABS)
        return (
            '<div class="settings-screen"><nav class="settings-nav" aria-label="Settings sections">'
            f'{btn("← Back to monitor", "show-monitor", "btn primary back")}{nav}'
            '<p class="note" style="margin-top:auto">Alarms keep running while you are on this screen.</p></nav>'
            '<div class="settings-body" id="settings-body"></div></div>'
        )

    def mount(self) -> None:
        self._key = None

    def refresh(self, s: Snapshot, force: bool = False) -> None:
        for k, _ in TABS:
            el = byid(f"nav-{k}")
            if el is not None:
                if k == self.tab:
                    el.setAttribute("aria-current", "page")
                else:
                    el.removeAttribute("aria-current")
        page = getattr(self, f"_{self.tab}")
        key = (self.tab, self.version, page(s, key_only=True))
        if (key != self._key or force) and not editing_inside("settings-body"):
            self._key = key
            set_html("settings-body", page(s), force=True)
        live = getattr(self, f"_{self.tab}_live", None)
        if live:
            live(s)

    # ---------- connection

    def _connection(self, s: Snapshot, key_only: bool = False):
        from .platform import web_serial_supported

        st = s.settings
        sessions = cf.replayable(self.app.engine.library)
        if key_only:
            return (s.status, s.status_detail, s.source_kind, json.dumps(s.info), self.app.known_label, st.sim.preset, st.sim.adjusted, st.bridge_url, s.recording.library_version) + self._check_key(s)
        out = f'<div><h2>Connection</h2><p class="lead">Status: <b>{esc(cf.status_text(s))}</b></p>'
        if s.status == "connected":
            stats = "".join(stat(k, v) for k, v in cf.device_info(s))
            zero = ""
            if (s.info or {}).get("BOARD") == "UNO_R4":
                zero = field(
                    "CO2 sensor zero",
                    btn("Zero in room air", "co2zero", "btn small", arg="AIR") + btn("Zero in nitrogen", "co2zero", "btn small", arg="N2"),
                    "With the pump running, put the sample line in fresh air (or nitrogen) for a minute, then press.",
                )
            out += f'<section class="card" style="margin-bottom:12px"><div class="card-head"><h3>Connected device</h3>{btn("Disconnect", "disconnect", "btn danger")}</div><div class="stats">{stats}</div>{zero}</section>'
        if s.status == "connected" or self.check["job"] is not None:
            out += self._hardware_check(s)
        ws = web_serial_supported()
        known = self.app.known_label
        usb_note = "" if ws else '<p class="warn">This browser has no Web Serial. Use desktop Chrome or Edge, or the desktop app.</p>'
        usb = (
            f'<section class="card"><div class="card-head"><h3>Arduino over USB</h3></div>{usb_note}'
            + '<div class="row-actions">'
            + (btn(f"Reconnect {esc(known)}", "reconnect", "btn primary") if known else "")
            + btn("Choose another port…" if known else "Connect Arduino", "connect-serial", "btn" if known else "btn primary", disabled=not ws)
            + "</div></section>"
        )
        sim = st.sim
        simc = (
            '<section class="card"><div class="card-head"><h3>Simulator</h3><span class="meta">no hardware needed</span></div>'
            f'<p class="note">{esc(cf.SIM_NOTE)}</p>'
            + field(
                "Situation",
                select("sim-situation-pick", sim.preset if sim.preset in SITUATION_BY_ID else "normal", cf.situation_options(), "sim-situation-pick"),
                esc(cf.situation_hint(sim)),
                "sim-situation-pick",
            )
            + f'<div class="row-actions">{btn(cf.sim_button(s), "start-sim", "btn primary")}'
            f'{btn("Simulation panel", "sim-open-panel")}</div></section>'
        )
        chosen = self.replay["id"] if any(r.id == self.replay["id"] for r in sessions) else (sessions[0].id if sessions else None)
        self.replay["id"] = chosen
        rep = '<section class="card"><div class="card-head"><h3>Replay a saved session</h3></div>'
        if sessions:
            rep += field("Session", select("replay-pick", chosen, [(r.id, r.file_name) for r in sessions], "replay-pick"), None, "replay-pick")
        else:
            rep += '<p class="note">No saved sessions yet.</p>'
        rep += (
            f'<div class="row-actions">{btn("Start replay", "replay-start", "btn primary", disabled=not sessions)}'
            '<label class="btn" style="display:inline-flex;align-items:center">Replay a file…<input type="file" accept=".csv,text/csv" hidden data-change="replay-file"></label>'
            f'{btn("Replay the sample session", "replay-sample")}</div></section>'
        )
        bridge = (
            '<section class="card"><div class="card-head"><h3>Python acquisition</h3><span class="meta">co2r-daq</span></div>'
            '<p class="note">Data from co2r-daq on this computer (an NI or LabJack DAQ, or the Arduino in Safari or Firefox). See docs/python-daq.md.</p>'
            + field(cf.BRIDGE_LABEL, f'<input id="bridge-url" type="url" class="wide" value="{esc(st.bridge_url)}" data-change="bridge-url">', None, "bridge-url")
            + f'<div class="row-actions">{btn("Connect to Python", "connect-bridge", "btn primary")}</div></section>'
        )
        return out + f'<div class="cards">{usb}{simc}{rep}{bridge}</div></div>'

    # ---------- calibration

    def _calibration(self, s: Snapshot, key_only: bool = False):
        for cid, c in self.cards.items():
            c.follow(s.channels["channels"][cid])
        if key_only:
            return (s.status == "connected", s.using_file_calibration, tuple(c.saved_json for c in self.cards.values()))
        out = f'<div><h2>Calibration</h2><p class="lead">{esc(cd.LEAD)}</p>'
        if s.status != "connected":
            out += f'<p class="warn">{esc(cd.NO_LIVE)}</p>'
        if s.using_file_calibration:
            out += f'<p class="warn">{esc(cd.FILE_CAL)}</p>'
        out += (
            f'<div class="row-actions" style="margin-bottom:12px">{btn("Export calibration (JSON)", "cal-export")}'
            '<label class="btn" style="display:inline-flex;align-items:center">Import calibration…<input type="file" accept=".json,application/json" hidden data-change="cal-import"></label>'
            f'{btn("Reset all to defaults", "cal-reset", "btn danger")}</div>'
        )
        return out + '<div class="cards">' + "".join(self._card(c, s) for c in self.cards.values()) + "</div></div>"

    def _card(self, c: CalCard, s: Snapshot) -> str:
        cid = c.cid
        meta = c.meta(lambda when: stamp(_iso_ms(when)))
        note = f'<p class="note">{esc(c.note())}</p>' if c.note() else ""
        live = f'<div class="live">{stat("Raw", "-- V", f"cal-raw-{cid}")}{stat("Preview (unsaved)" if c.dirty else "Calibrated", "--", f"cal-val-{cid}")}{stat("", "", f"cal-3-{cid}")}</div>'
        tabs = "".join(f'<button class="tab" role="tab" aria-selected="{"true" if c.method == m else "false"}" data-act="cal-method" data-arg="{cid}|{m}">{esc(t)}</button>' for m, t in cd.methods(cid))
        body = {"manual": self._manual, "zerospan": self._points, "syringe": self._syringe}[c.method](c)
        foot = (
            '<div class="row-actions" style="border-top:1px solid var(--border);padding-top:10px">'
            f'{btn("Save calibration", "cal-save", "btn primary", arg=cid, disabled=not c.dirty)}{btn("Discard changes", "cal-discard", arg=cid, disabled=not c.dirty)}'
            f'{btn("Load defaults", "cal-defaults", arg=cid)}{"<span class=dirty>Unsaved changes</span>" if c.dirty else ""}</div>'
        )
        return f'<section class="card {cid}"><div class="card-head"><h3>{cd.NAMES[cid]}</h3><span class="meta">{esc(meta)}</span></div>{note}{live}<div class="subtabs" role="tablist">{tabs}</div>{body}{foot}</section>'

    def _capture_btn(self, c: CalCard, target: str, text: str = "Capture") -> str:
        busy = target in c.capturing
        return btn(cd.CAPTURING if busy else text, "cal-capture", "btn small", arg=f"{c.cid}|{target}", disabled=busy, title=cd.CAPTURE_TIP)

    def _manual(self, c: CalCard) -> str:
        cid, d = c.cid, c.draft
        cal, u = d["calibration"], c.unit
        out = number_field("Gain", "cal-num", cal["gain"], f"{u}/V", None, f"{cid}-gain", arg=f"{cid}|gain")
        out += number_field("Offset", "cal-num", cal["offset"], u, cd.LINEAR_HINT, f"{cid}-offset", arg=f"{cid}|offset")
        out += number_field("Zero offset", "cal-zero", d["zeroOffset"], u, cd.ZERO_HINT, f"{cid}-zero", arg=cid)
        out += f'<div class="row-actions" style="padding:8px 0">{self._capture_btn(c, "zero", cd.zero_button(cid))}</div>'
        if cid == "pneumo":
            fm = c.flow_model()
            out += number_field("Flow constant k1", "cal-fm", fm["k1"], "L/min per Pa", None, "pneumo-k1", arg="k1")
            out += number_field("Quadratic term k2", "cal-fm", fm["k2"], "L/min per Pa²", cd.K2_HINT, "pneumo-k2", arg="k2")
        return f"<div>{out}</div>"

    def _points(self, c: CalCard) -> str:
        cid, u = c.cid, c.unit
        intro = '<ol class="steps">' + "".join(f"<li>{esc(x)}</li>" for x in cd.zerospan_steps(cid)) + "</ol>"
        rows = ""
        for i, p in enumerate(c.pts):
            lab = p["label"]
            ref_in = num("cal-ref", p["ref"], None, 0.001, arg=f"{cid}|{i}|ref", aria=f"{lab} reference")
            volts_in = num("cal-ref", p["volts"], None, 0.0001, arg=f"{cid}|{i}|volts", aria=f"{lab} volts")
            rows += f'<tr><td>{esc(c.point_name(i))}</td><td>{ref_in}</td><td>{volts_in}</td><td class="row-actions">{self._capture_btn(c, f"ref{i}")}</td></tr>'
        res = f'<p class="ok-text">{esc(c.result)}</p>' if c.result else ""
        return (
            f'<div style="display:grid;gap:8px">{intro}<table class="pts"><thead><tr><th>Point</th><th>Reference ({esc(u)})</th><th>Volts</th><th></th></tr></thead><tbody>{rows}</tbody></table>'
            f'<div class="row-actions">{btn("Compute line", "cal-fit", "btn primary", arg=cid, disabled=not c.can_compute())}</div>{res}</div>'
        )

    def _syringe(self, c: CalCard) -> str:
        out = '<div style="display:grid;gap:8px"><ol class="steps">' + "".join(f"<li>{esc(x)}</li>" for x in cd.SYRINGE_STEPS) + "</ol>"
        out += number_field("Syringe volume", "syr-vol", c.volume, "L", None, "syringe-vol", 0.1, 10, 0.1)
        running = c.stroke_running
        out += '<div class="row-actions">' + (btn("Stop", "syr-stop", "btn danger") if running else btn("Start stroke", "syr-start", "btn primary"))
        out += '<span class="note" id="syr-live"></span></div>' if running else "</div>"
        if c.stroke:
            out += '<div class="stats">' + "".join(stat(k, v) for k, v in c.stroke_stats()) + "</div>"
            _, err = c.new_k1()
            if err:
                out += f'<p class="err">{esc(err)}</p>'
            if c.can_apply_k1():
                out += f'<div class="row-actions">{btn(c.apply_k1_text(), "syr-apply", "btn primary")}<span class="note">Then Save calibration.</span></div>'
        return out + "</div>"

    def _calibration_live(self, s: Snapshot) -> None:
        for cid, c in self.cards.items():
            raw, value, third = c.live(s)
            _set(f"cal-raw-{cid}", raw[1])
            _set(f"cal-val-{cid}", value[1])
            el = byid(f"cal-3-{cid}")
            if el is not None:
                el.textContent = third[1]
                el.previousElementSibling.textContent = third[0]
            if c.stroke_running:
                _set("syr-live", c.stroke_live())

    # ---------- alarms and display

    def _alarms(self, s: Snapshot, key_only: bool = False):
        a = s.settings.alarms
        if key_only:
            return (json.dumps(dataclasses.asdict(a)), s.audio_armed, s.alarms_off)
        return (
            '<div style="max-width:720px"><h2>Alarms</h2><p class="lead">Changes apply immediately. The warning limit says the end of the test is near; the stop limit says to go back to room air now.</p>'
            f'{alarm_form_html(a, "settings", s)}<div class="row-actions" style="margin-top:14px">{btn("Audio armed" if s.audio_armed else "Arm audio", "arm-audio", "btn" if s.audio_armed else "btn primary")}'
            f'{btn("Test alarm (high, then medium tone)", "test-alarm")}'
            f'{btn("Turn alarms back on", "arm-alarms", "btn primary") if s.alarms_off else btn("Turn alarms off…", "alarms-off")}</div></div>'
        )

    def _display(self, s: Snapshot, key_only: bool = False):
        st = s.settings
        if key_only:
            lag = s.numbers.co2_lag_sec
            return (
                st.theme,
                st.co2_unit,
                json.dumps(dataclasses.asdict(st.processing)),
                json.dumps(dataclasses.asdict(st.barometer)),
                round(lag, 2) if math.isfinite(lag) else None,
                s.suggested_co2_delay_ms if math.isfinite(s.suggested_co2_delay_ms) else None,
                s.barometer,
            )
        e = self.app.engine
        can_look = st.barometer.auto and e.barometer_fetch is not None and not e.barometer.busy
        return (
            '<div style="max-width:760px"><h2>General</h2>'
            + field("Theme", seg("set-theme", st.theme, [("dark", "Dark"), ("light", "Light"), ("system", "Match system")]))
            + field("CO2 units", seg("set-unit", st.co2_unit, [("mmHg", "mmHg"), ("%", "%")]), "Alarm limits are always set in mmHg.")
            + '<h3 style="margin-top:18px">Lab conditions</h3>'
            + spec_form_html(PROCESSING_FIELDS, st.processing, "proc", "proc", s)
            + f'<div class="row-actions">{btn("Use measured delay", "use-co2-delay", disabled=not math.isfinite(s.suggested_co2_delay_ms))}</div>'
            + '<h3 style="margin-top:18px">Barometric pressure lookup</h3>'
            + spec_form_html(BAROMETER_FIELDS, st.barometer, "baro", "baro", s)
            + f'<div class="row-actions">{btn("Looking up…" if e.barometer.busy else "Look up now", "baro-now", disabled=not can_look)}</div>'
            + f'<p class="note" style="margin-top:18px">CO2-Response {esc(__version__)}</p>'
            + "</div>"
        )

    # ---------- data & recordings

    def _data(self, s: Snapshot, key_only: bool = False):
        st, r, e = s.settings, s.recording, self.app.engine
        recs = e.library.list()
        if key_only:
            return (r.library_version, r.active, int(s.now // 2000) if r.active else 0, st.study_code, self.confirm_del, self.usage, self.persisted, dataclasses.astuple(st.test))
        out = (
            '<div style="max-width:1080px"><h2>Recordings</h2><p class="lead">Each recording is one CSV file with every sample, breath, alarm and marker. '
            "It is saved to this browser every second, and to your Downloads folder when you stop. Never put a name, MRN or date of birth in the study code.</p>"
        )
        status = (
            f"<p>Recording for <b>{duration(s.now - r.started_at)}</b>, {size_text(r.bytes)} so far.</p>"
            if r.active
            else f'<p class="note">Next file: {esc(e.next_file_name())}.</p>'
        )
        out += (
            '<section class="card" style="margin-bottom:12px;max-width:720px"><div class="card-head"><h3>Recording</h3></div>'
            + field(
                "Study code",
                f'<input id="study" type="text" class="wide" maxlength="40" value="{esc(st.study_code)}" data-change="study"{" disabled" if r.active else ""}>',
                "Goes in the file name and header.",
                "study",
            )
            + spec_form_html(TEST_FIELDS, st.test, "test", "test", s)
            + f'{status}<div class="row-actions">{btn("Stop and save file" if r.active else "Start recording", "record", "btn danger" if r.active else "btn primary")}</div></section>'
        )
        u = self.usage
        meta = f"{size_text(u[0])} used of {size_text(u[1])} available in this browser" if u else ""
        keep = "" if self.persisted else btn("Keep when disk is low", "persist", "btn small", style="margin-left:8px")
        out += (
            f'<section class="card" style="margin-bottom:12px"><div class="card-head"><h3>Saved sessions</h3><span class="meta">{meta}{keep}</span></div>'
            '<div class="row-actions" style="margin-bottom:8px"><label class="btn small" style="display:inline-flex;align-items:center">Import files…'
            '<input type="file" accept=".csv,.txt,text/csv,text/plain" multiple hidden data-change="import-files"></label></div>'
        )
        if not recs:
            out += '<p class="note">No sessions yet. Record one, or import a .csv session or a LabChart .txt export.</p>'
        else:
            rows = ""
            for rec in recs:
                recording = rec.status == "recording"
                if recording and r.active:
                    length = s.now - rec.started_at
                else:
                    dd = rec.stats.get("duration_s")
                    length = dd * 1000 if dd is not None else (rec.ended_at or rec.last_write_at) - rec.started_at
                menu = (
                    f'<details class="menu-wrap"><summary class="btn small">Export ▾</summary><span class="menu">{btn("Whole session (one .csv)", "export", arg=f"{rec.id}|session")}'
                    f'{btn("Breaths only (.csv)", "export", arg=f"{rec.id}|breaths")}{btn("Alarms & events only (.csv)", "export", arg=f"{rec.id}|events")}{btn("CO2 response report (.pdf)", "export", arg=f"{rec.id}|report")}</span></details>'
                )
                if self.confirm_del == rec.id:
                    dele = btn("Confirm delete", "delete-session", "btn small danger", arg=rec.id) + btn("Keep", "delete-cancel", "btn small")
                else:
                    dele = btn("Delete", "delete-ask", "btn small", arg=rec.id, disabled=recording and r.active)
                rows += (
                    f'<tr><td class="mono">{esc(rec.file_name)}</td><td>{esc(rec.study_code or "—")}</td><td>{stamp(rec.started_at)}</td><td>{duration(length)}</td>'
                    f'<td>{rec.stats.get("breaths", "—")}</td><td><span class="chip {rec.status}">{STATUS_LABELS.get(rec.status, rec.status)}</span></td>'
                    f'<td class="row-actions" style="flex-wrap:nowrap">{btn("Open", "open-review", "btn small", arg=rec.id)}{menu}{dele}</td></tr>'
                )
            out += (
                '<div style="overflow-x:auto"><table class="pts sessions"><thead><tr><th>File</th><th>Study</th><th>Started</th><th>Length</th><th>Breaths</th><th>Status</th><th></th></tr></thead>'
                f"<tbody>{rows}</tbody></table></div>"
            )
        out += '<p class="note">Sessions live in this browser on this computer. Clearing site data deletes them, so export anything you need to keep.</p></section></div>'
        return out

    # ---------- hardware check (on the connection page)

    def _check_key(self, s: Snapshot) -> tuple:
        chk = self.check
        job = chk["job"]
        if job is not None and job.done and chk["results"] is not job.results:
            chk["results"], chk["ran"] = job.results, job.seconds
        return (job is not None and not job.done, id(chk["results"]), chk["seconds"], s.i2c_scan)

    def _hardware_check(self, s: Snapshot) -> str:
        chk = self.check
        job = chk["job"]
        running = job is not None and not job.done
        connected = s.status == "connected"
        out = (
            '<section class="card" style="margin-bottom:12px"><div class="card-head"><h3>Hardware check</h3><span class="meta">USB link, ADC and each sensor\'s wiring</span></div>'
            '<p class="note">Run it after wiring or moving the setup, while breathing through the sensors. 10 minutes is the acceptance test for a new setup.</p>'
            f'<div class="row-actions">{seg("check-len", chk["seconds"], [(10, "10 s"), (60, "1 min"), (600, "10 min")])}'
            + (btn("Stop early", "check-stop", "btn danger", id="check-stop") if running else btn("Run hardware check", "check-run", "btn primary", disabled=not connected))
            + (f'<span class="warn">Device I2C scan: {esc(s.i2c_scan)}</span>' if s.i2c_scan else "")
            + "</div>"
            + ('<div class="progress"><div id="check-progress" style="width:0%"></div></div>' if running else "")
        )
        res = chk["results"]
        if res and not running:
            v = overall(res)
            text = {"pass": "All checks passed.", "warn": "Usable, but check the items marked CHECK.", "fail": "Fix the items marked FAIL before using this setup."}[v]
            rows = "".join(f'<tr><td><span class="chip st-{r.status}">{LABEL[r.status]}</span></td><td>{esc(r.label)}</td><td>{esc(r.result)}</td><td class="note">{esc(r.fix or "")}</td></tr>' for r in res)
            out += (
                f'<p class="verdict {v}">{text}</p><table class="pts checks"><thead><tr><th></th><th>Check</th><th>Result</th><th>What to do</th></tr></thead><tbody>{rows}</tbody></table>'
                f'<div class="row-actions" style="margin-top:8px">{btn("Save report (.txt)", "check-save", "btn small")}</div>'
            )
        return out + "</section>"

    def _connection_live(self, s: Snapshot) -> None:
        job = self.check["job"]
        if job is not None:
            if job.done and self.check["results"] is not job.results:
                self.bump()
                return
            el = byid("check-progress")
            if el is not None:
                el.style.width = f"{job.progress * 100:.0f}%"
            _set("check-stop", f"Stop early ({round(job.progress * 100)} %)")


def _set(i: str, text: str) -> None:
    el = byid(i)
    if el is not None and el.textContent != text:
        el.textContent = text


def _iso_ms(s: str) -> float:
    from ..jsfmt import parse_iso_ms

    return parse_iso_ms(s)


# ------------------------------------------------------------------ actions


def install_settings_actions(app: "WebApp") -> None:
    sv = app.settings
    e = app.engine

    def card(el):
        return sv.cards[data(el, "arg").split("|")[0]]

    def parts(el):
        return data(el, "arg").split("|")

    def edit(change, *args, quiet: bool = False):
        """Make a change to a calibration card and redraw. What the change has to say
        (a message it returns, or the reason it refuses) is shown to the operator."""
        try:
            said = change(*args)
        except ValueError as ex:
            said, quiet = str(ex), False
        if isinstance(said, str) and said and not quiet:
            toast(said, 5000)
        sv.bump()

    # --- connection
    def replay_start(el):
        rid = sv.replay["id"]
        rec = e.library.get(rid) if rid else None
        if rec is None:
            return
        try:
            s = cf.for_replay(e.library.parse(rid))
        except (OSError, ValueError) as ex:
            toast(f"Could not replay {rec.file_name}: {ex}", 6000)
            return
        e.connect("replay", session=s, file_name=rec.file_name, speed=1, use_file_calibration=True)
        app.show("monitor")

    async def replay_file(el):
        for name, text in await read_files(el):
            try:
                s = cf.for_replay(parse_session_text(text))
            except ValueError as ex:
                toast(f"Could not replay {name}: {ex}", 6000)
                return
            e.connect("replay", session=s, file_name=name, speed=1, use_file_calibration=True)
            app.show("monitor")

    # --- calibration (what each key does is in ``calibration_draft.CalDraft``)
    def cal_method(el):
        cid, m = parts(el)
        sv.cards[cid].method = m
        sv.bump()

    def cal_num(el):
        cid, key = parts(el)
        v = as_float(el)
        if v is None:
            sv.bump()  # not a number: put the saved value back
            return
        edit(sv.cards[cid].set_number, key, v)

    def cal_zero(el):
        v = as_float(el)
        if v is not None:
            edit(sv.cards[data(el, "arg")].set_zero, v)

    def cal_fm(el):
        v = as_float(el)
        if v is not None:
            edit(sv.cards["pneumo"].set_flow, data(el, "arg"), v)

    def cal_capture(el):
        cid, target = parts(el)
        c = sv.cards[cid]
        c.capturing.add(target)

        def done(r, err):
            c.capturing.discard(target)
            if err:
                toast(err, 5000)
                sv.bump()
            elif target == "zero":
                edit(c.zero_now, r.volts)
            else:  # "ref0" or "ref1": a zero/span point
                edit(c.capture_ref, int(target[3:]), r.volts, quiet=True)

        e.capture_average(cid, cd.CAPTURE_SEC, done)
        sv.bump()

    def cal_ref(el):
        cid, i, k = parts(el)
        c = sv.cards[cid]
        edit(c.set_ref, int(i), k, as_float(el))

    def cal_fit(el):
        edit(card(el).compute_line, quiet=True)  # the result is written under the points

    def syr_start(el):
        edit(sv.cards["pneumo"].stroke_start, e.on_sample)

    def syr_stop(el):
        if not sv.cards["pneumo"].stroke_stop():
            toast(cd.NO_STROKE, 5000)
        sv.bump()

    def syr_vol(el):
        v = as_float(el)
        if v is not None:
            sv.cards["pneumo"].set_volume(v)
        sv.bump()

    def syr_apply(el):
        edit(sv.cards["pneumo"].apply_k1)

    def cal_save(el):
        edit(sv.cards[data(el, "arg")].save, e)

    def cal_discard(el):
        edit(sv.cards[data(el, "arg")].discard)

    def cal_defaults(el):
        edit(sv.cards[data(el, "arg")].defaults)

    def cal_export(el):
        download(cd.export_name(), cd.export_text(e.channels), "application/json")

    async def cal_import(el):
        for name, text in await read_files(el):
            try:
                e.set_channels(validate_channels(json.loads(text)))
                toast(f"Imported {name}.")
            except ValueError as ex:
                toast(f"Could not import {name}: {ex}", 6000)
        sv.bump()

    def cal_reset(el):
        import js

        if js.window.confirm("Replace every channel's calibration with the defaults?"):
            e.reset_channels()
            toast(cd.RESET_DONE)
            sv.bump()

    # --- general and recordings
    # the processing and test rows come from co2response.forms (shared with the desktop window)
    install_spec_actions("proc", PROCESSING_FIELDS, lambda: e.settings.processing, lambda patch: e.update_settings(processing=dataclasses.replace(e.settings.processing, **patch)), sv.bump)
    install_spec_actions("baro", BAROMETER_FIELDS, lambda: e.settings.barometer, lambda patch: e.update_settings(barometer=dataclasses.replace(e.settings.barometer, **patch)), sv.bump)

    def use_co2_delay(el):
        ms = e.use_suggested_co2_delay()
        toast(f"CO2 signal delay set to {ms:.0f} ms." if ms is not None else "Not enough clean breaths yet to measure the delay.")
        sv.bump()

    def baro_now(el):
        if not e.look_up_barometer():
            toast("Turn on Look up the barometric pressure first.")
        sv.bump()

    actions(**{"use-co2-delay": use_co2_delay, "baro-now": baro_now})
    install_spec_actions("test", TEST_FIELDS, lambda: e.settings.test, lambda patch: e.update_settings(test=dataclasses.replace(e.settings.test, **patch)), sv.bump)

    # --- data
    async def import_files(el):
        for name, text in await read_files(el):
            try:
                rec, _ = e.library.import_text(text, name)
                toast(f"Imported {name}: {rec.stats.get('breaths', 0)} breaths, {duration(rec.stats.get('duration_s', 0) * 1000)}.", 5000)
            except ValueError as ex:
                toast(f"Could not import {name}: {ex}", 7000)
        e.library_changed()
        app.storage.sync()
        sv.bump()

    def export(el):
        sid, what = parts(el)
        rec = e.library.get(sid)
        if rec is None:
            return
        try:
            if what == "session":
                download(rec.file_name, list(e.library.read_chunks(sid)))
                return
            parsed = e.library.parse(sid)
            base = rec.file_name[:-4] if rec.file_name.lower().endswith(".csv") else rec.file_name
            if what == "report":
                download(f"{base}_report.pdf", report_pdf(build_report(parsed, rec.file_name, app_version=__version__, generated_ms=e.clock())), "application/pdf")
                return
            download(f"{base}_{what}.csv", breaths_csv(parsed) if what == "breaths" else events_csv(parsed))
        except (OSError, ValueError) as ex:
            toast(f"Export failed: {ex}", 6000)

    def delete_session(el):
        rec = e.library.get(data(el, "arg"))
        e.library.delete(data(el, "arg"))
        sv.confirm_del = None
        e.library_changed()
        app.storage.sync()
        if rec:
            toast(f"Deleted {rec.file_name} from this browser.")
        sv.bump()

    async def persist(el):
        sv.persisted = await app.storage.persist()
        toast("The browser will keep these sessions." if sv.persisted else "The browser did not agree to keep them permanently; export important sessions.")
        sv.bump()

    # --- hardware check
    def check_run(el):
        try:
            sv.check["job"] = e.run_hardware_check(sv.check["seconds"])
            sv.check["results"] = None
        except RuntimeError as ex:
            toast(str(ex))
        sv.bump()

    def check_save(el):
        if sv.check["results"]:
            download(f"co2r_hardware-check_{datetime.now():%Y-%m-%d-%H-%M-%S}.txt", report_text(sv.check["results"], sv.check["ran"]), "text/plain")

    actions(
        export=export,
        persist=persist,
        **{
            "settings-tab": lambda el: (setattr(sv, "tab", data(el, "arg")), sv.bump()),
            "co2zero": lambda el: (e.send(f"CO2ZERO {data(el, 'arg')}"), toast("Sent: zero the CO2 sensor. It takes a few seconds.")),
            "disconnect": lambda el: (e.disconnect(), sv.bump()),
            "sim-situation-pick": lambda el: (e.apply_situation(el.value, start=False), app.monitor.sim.bump(), sv.bump()),
            "sim-open-panel": lambda el: (setattr(app.monitor.sim, "open", True), app.show("monitor")),
            "replay-pick": lambda el: sv.replay.__setitem__("id", el.value),
            "replay-start": replay_start,
            "replay-file": replay_file,
            "bridge-url": lambda el: e.update_settings(bridge_url=el.value.strip()),
            "cal-method": cal_method,
            "cal-num": cal_num,
            "cal-zero": cal_zero,
            "cal-fm": cal_fm,
            "cal-capture": cal_capture,
            "cal-ref": cal_ref,
            "cal-fit": cal_fit,
            "cal-save": cal_save,
            "cal-discard": cal_discard,
            "cal-defaults": cal_defaults,
            "cal-export": cal_export,
            "cal-import": cal_import,
            "cal-reset": cal_reset,
            "syr-start": syr_start,
            "syr-stop": syr_stop,
            "syr-vol": syr_vol,
            "syr-apply": syr_apply,
            "set-theme": lambda el: (e.update_settings(theme=data(el, "arg")), app.apply_theme(), sv.bump()),
            "set-unit": lambda el: (e.update_settings(co2_unit=data(el, "arg")), sv.bump()),
            "study": lambda el: (e.update_settings(study_code=el.value.strip()), sv.bump()),
            "import-files": import_files,
            "delete-ask": lambda el: (setattr(sv, "confirm_del", data(el, "arg")), sv.bump()),
            "delete-cancel": lambda el: (setattr(sv, "confirm_del", None), sv.bump()),
            "delete-session": delete_session,
            "check-len": lambda el: (sv.check.__setitem__("seconds", int(float(data(el, "arg")))), sv.bump()),
            "check-run": check_run,
            "check-stop": lambda el: (sv.check["job"] and sv.check["job"].cancel(), sv.bump()),
            "check-save": check_save,
        },
    )
