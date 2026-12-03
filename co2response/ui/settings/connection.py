"""Settings > Connection: the Arduino, the simulator, replay, Python acquisition, and
the optional flow-sensor cable and Capnostream 35. The hardware check is here too."""

from __future__ import annotations

import dataclasses
from pathlib import Path

from PySide6.QtWidgets import QComboBox, QFileDialog, QLineEdit, QVBoxLayout, QWidget

from ... import connection_form as cf
from ...engine.monitor import MonitorEngine, Snapshot
from ...storage.session_file import read_session
from ..widgets import (
    Card,
    Form,
    StatGrid,
    button,
    combo,
    hbox,
    label,
    number_field,
    set_combo,
    toggle,
)
from .common import FlowGrid, Page, downloads_dir
from .diagnostics import HardwareCheck


def _port_combo(width: int = 260) -> QComboBox:
    c = QComboBox()
    c.setEditable(True)
    c.setFixedWidth(width)
    return c


def _port_value(c: QComboBox) -> str:
    """The chosen port, or what was typed into the box."""
    data = c.currentData()
    text = c.currentText().strip()
    return str(data) if data and c.itemText(c.currentIndex()) == text else text


class ConnectionPage(Page):
    def __init__(self, engine: MonitorEngine, window) -> None:
        super().__init__()
        self.engine = engine
        self.window = window
        s = engine.settings
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(10)
        lay.addWidget(label("Connection", "h2"))
        self.status = label("", "lead", wrap=True)
        lay.addWidget(self.status)

        # ---- connected device
        self.dev = Card("Connected device")
        self.dev.head.addWidget(button("Disconnect", engine.disconnect, kind="danger"))
        self.info = StatGrid(150, inner=True)
        self.dev.add(self.info)
        self.co2zero = Form()
        self.co2zero.add(
            "co2zero",
            "CO2 sensor zero",
            hbox(button("Zero in room air", lambda: self._zero("AIR"), small=True), button("Zero in nitrogen", lambda: self._zero("N2"), small=True), stretch_end=True),
            hint="With the pump running, put the sample line in fresh air (or nitrogen) for a minute, then press.",
        )
        self.dev.add(self.co2zero)
        lay.addWidget(self.dev)
        self.check = HardwareCheck(engine, window)
        lay.addWidget(self.check)

        cards = FlowGrid(430)
        # ---- Arduino over USB
        usb = Card("Arduino over USB")
        f = Form()
        self.port = QComboBox()
        self.port.setFixedWidth(260)
        f.add("port", "Serial port", hbox(self.port, button("Refresh", self._refresh_ports, small=True)))
        usb.add(f)
        self.reconnect = button("", self._reconnect, kind="primary")
        usb.add(hbox(self.reconnect, button("Connect", self._connect_port, kind="primary"), stretch_end=True))
        cards.add(usb)

        # ---- simulator
        sim = Card("Simulator", "no hardware needed")
        sim.add(label(cf.SIM_NOTE, "note", wrap=True))
        f = Form()
        self.scenario = combo(cf.situation_options(), s.sim.preset, lambda v: engine.apply_situation(v, start=False), 300)
        f.add("scenario", "Situation", self.scenario)
        sim.add(f)
        self.sim_desc = label("", "note", wrap=True)
        sim.add(self.sim_desc)
        self.sim_btn = button("Start simulator", lambda: engine.connect("simulator"), kind="primary")
        sim.add(hbox(self.sim_btn, button("Simulation panel", window.open_simulation), stretch_end=True))
        cards.add(sim)

        # ---- replay
        rep = Card("Replay a saved session")
        f = Form()
        self.session = QComboBox()
        self.session.setFixedWidth(300)
        f.add("session", "Session", self.session)
        rep.add(f)
        self.no_sessions = label("No saved sessions yet.", "note", wrap=True)
        rep.add(self.no_sessions)
        self.replay_btn = button("Start replay", self._replay, kind="primary")
        rep.add(hbox(self.replay_btn, button("Replay a file…", self._replay_file), stretch_end=True))
        cards.add(rep)

        # ---- Python acquisition server (python/co2r: co2r-daq serve)
        br = Card("Python acquisition", "co2r-daq")
        br.add(label("Data from co2r-daq (an NI or LabJack DAQ, or an Arduino on another computer). See docs/python-daq.md.", "note", wrap=True))
        f = Form()
        self.bridge_url = QLineEdit(s.bridge_url)
        self.bridge_url.setFixedWidth(260)
        self.bridge_url.editingFinished.connect(lambda: engine.update_settings(bridge_url=self.bridge_url.text().strip()))
        f.add("url", cf.BRIDGE_LABEL, self.bridge_url)
        br.add(f)
        br.add(hbox(button("Connect to Python", self._bridge, kind="primary"), stretch_end=True))
        cards.add(br)

        # ---- the flow sensor through Sensirion's evaluation cable
        fc = Card("Flow sensor cable", "SFM3300")
        f = Form()
        fcs = s.flow_cable
        self.fc_on = toggle(fcs.enabled, lambda v: self._fc(enabled=v))
        f.add("fcon", "Use the flow cable", self.fc_on, hint="Flow from the SFM3300 in Sensirion's cable, plugged into this computer. Run the laptop on battery while a person is connected.")
        fc.add(f)
        self.fc_more = Form()
        self.fc_port = _port_combo()
        self.fc_port.lineEdit().editingFinished.connect(lambda: self._fc(port=_port_value(self.fc_port)))
        self.fc_port.activated.connect(lambda _i: self._fc(port=_port_value(self.fc_port)))
        self.fc_more.add("fcport", "Its port", hbox(self.fc_port, button("Refresh", self._refresh_fc_ports, small=True)))
        self.fc_more.add(
            "fcsign",
            "Flow direction",
            combo([(1, "As the arrow"), (-1, "Reversed")], fcs.sign, lambda v: self._fc(sign=v), 160),
            hint="Breathe in: flow should read positive. If not, choose Reversed.",
        )
        fc.add(self.fc_more)
        self.fc_state = label("", "note", wrap=True)
        fc.add(self.fc_state)
        cards.add(fc)

        # ---- a Capnostream 35 as the CO2 source
        cap = Card("Capnostream 35", "CO2 from the monitor")
        f = Form()
        c = s.capno
        self.capno_on = toggle(c.enabled, lambda v: self._capno(enabled=v))
        f.add("capon", "Use the Capnostream for CO2", self.capno_on, hint="Its CO2 waveform replaces the board's CO2 sensor; see docs/capnostream.md.")
        cap.add(f)
        self.capno_more = Form()
        self.capno_port = _port_combo()
        self.capno_port.lineEdit().editingFinished.connect(lambda: self._capno(port=_port_value(self.capno_port)))
        self.capno_port.activated.connect(lambda _i: self._capno(port=_port_value(self.capno_port)))
        self.capno_more.add("capport", "Its port", hbox(self.capno_port, button("Refresh", self._refresh_capno_ports, small=True)))
        self.capno_more.add("capbaud", "Baud rate", combo([(b, str(b)) for b in cf.CAPNO_BAUDS], c.baud, lambda v: self._capno(baud=v), 120))
        self.capno_fields = QLineEdit(c.fields)
        self.capno_fields.setPlaceholderText("auto (KEY=value pairs)")
        self.capno_fields.setFixedWidth(260)
        self.capno_fields.editingFinished.connect(lambda: self._capno(fields=self.capno_fields.text().strip()))
        self.capno_more.add("capfields", "Fields in order", self.capno_fields)
        self.capno_more.add("capunits", "CO2 unit", combo(cf.CAPNO_UNITS, c.units, lambda v: self._capno(units=v), 120))
        number_field(self.capno_more, "capdelay", "Sample-line delay", c.delay_ms, lambda v: self._capno(delay_ms=v), "ms", lo=0, hi=10000, step=50)
        cap.add(self.capno_more)
        self.capno_state = label("", "note", wrap=True)
        cap.add(self.capno_state)
        cards.add(cap)
        lay.addWidget(cards)
        lay.addStretch(1)
        self._lib_version = -1
        self._refresh_ports()
        self._refresh_capno_ports()
        self._refresh_fc_ports()

    # ---------- actions

    def _zero(self, gas: str) -> None:
        self.engine.send(f"CO2ZERO {gas}")
        self.window.toast("Sent: zero the CO2 sensor. It takes a few seconds.")

    def _refresh_ports(self) -> None:
        cur = self.port.currentData() or self.engine.settings.last_port
        self.port.clear()
        ports = self.engine._ports()
        for p in ports:
            self.port.addItem(p.label + ("  ·  likely Arduino" if p.likely_arduino else ""), p.device)
        if not ports:
            self.port.addItem("No serial ports found", None)
        set_combo(self.port, cur)

    def _connect_port(self) -> None:
        dev = self.port.currentData()
        if not dev:
            self.window.toast("No serial port selected. Plug the Arduino in and press Refresh.")
            return
        if not self.engine.connect("serial", port=dev):
            self.window.toast(self.engine.snapshot().status_detail, 7000)

    def _reconnect(self) -> None:
        if not self.engine.reconnect_known_port():
            self.window.toast(self.engine.snapshot().status_detail, 6000)

    def _replay(self) -> None:
        sid = self.session.currentData()
        rec = self.engine.library.get(sid) if sid else None
        if rec is None:
            return
        try:
            s = cf.for_replay(self.engine.library.parse(sid))
        except (OSError, ValueError) as e:
            self.window.toast(f"Could not replay {rec.file_name}: {e}", 6000)
            return
        self.engine.connect("replay", session=s, file_name=rec.file_name, speed=1, use_file_calibration=True)

    def _replay_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Replay a session file", str(downloads_dir()), "Session files (*.csv);;All files (*)")
        if not path:
            return
        try:
            s = cf.for_replay(read_session(path))
        except (OSError, ValueError, UnicodeDecodeError) as e:
            self.window.toast(f"Could not replay {Path(path).name}: {e}", 6000)
            return
        self.engine.connect("replay", session=s, file_name=Path(path).name, speed=1, use_file_calibration=True)

    def _bridge(self) -> None:
        self.engine.update_settings(bridge_url=self.bridge_url.text().strip())
        if not self.engine.connect("bridge"):
            self.window.toast(self.engine.snapshot().status_detail, 7000)

    def _capno(self, **change) -> None:
        self.engine.update_settings(capno=dataclasses.replace(self.engine.settings.capno, **change))

    def _fc(self, **change) -> None:
        self.engine.update_settings(flow_cable=dataclasses.replace(self.engine.settings.flow_cable, **change))

    def _fill_ports(self, box: QComboBox, cur: str, first: tuple[str, str]) -> None:
        box.blockSignals(True)
        box.clear()
        box.addItem(*first)
        for p in self.engine._ports():
            box.addItem(p.label, p.device)
        if cur and box.findData(cur) < 0:
            box.addItem(cur, cur)
        set_combo(box, cur or first[1])
        box.blockSignals(False)

    def _refresh_capno_ports(self) -> None:
        self._fill_ports(self.capno_port, self.engine.settings.capno.port, ("Simulated (with the simulator)", "sim"))

    def _refresh_fc_ports(self) -> None:
        self._fill_ports(self.fc_port, self.engine.settings.flow_cable.port, ("Choose its port", ""))

    # ---------- refresh

    def refresh(self, s: Snapshot, force: bool = False) -> None:
        self.status.setText(f"Status: <b>{cf.status_text(s)}</b>")
        connected = s.status == "connected"
        self.dev.setVisible(connected)
        if connected:
            self.info.set_all(cf.device_info(s))
            self.co2zero.setVisible((s.info or {}).get("BOARD") == "UNO_R4")
        self.check.setVisible(connected or self.check.job is not None)
        self.check.refresh(s)
        self.reconnect.setVisible(bool(s.known_port))
        self.reconnect.setText(f"Reconnect {s.known_port}" if s.known_port else "")
        self.sim_btn.setText(cf.sim_button(s))
        sim = s.settings.sim
        set_combo(self.scenario, sim.preset)
        self.sim_desc.setText(cf.situation_hint(sim))
        if s.recording.library_version != self._lib_version or force:
            self._lib_version = s.recording.library_version
            cur = self.session.currentData()
            self.session.clear()
            for r in cf.replayable(self.engine.library):
                self.session.addItem(r.file_name, r.id)
            set_combo(self.session, cur)
            has = self.session.count() > 0
            self.no_sessions.setVisible(not has)
            self.replay_btn.setEnabled(has)
        self.capno_state.setText(self._capno_state(s))
        self.fc_state.setText(self._fc_state(s))
        self._show_more(self.capno_more, s.settings.capno.enabled)
        self._show_more(self.fc_more, s.settings.flow_cable.enabled)
        if force:
            self._refresh_ports()
            self._refresh_capno_ports()
            self._refresh_fc_ports()

    @staticmethod
    def _show_more(w: QWidget, on: bool) -> None:
        # the details of an optional source only while it is switched on
        if w.isVisibleTo(w.parentWidget()) != on:
            w.setVisible(on)

    @staticmethod
    def _capno_state(s: Snapshot) -> str:
        c = s.settings.capno
        if not c.enabled:
            return "Off: the CO2 comes from the board's own sensor."
        nums = s.capno
        if nums is None:
            return f"On ({c.port or 'no port chosen'}): used at the next connection to the Arduino or the simulator."
        if nums:
            return "Connected. The monitor says " + " · ".join(f"{k.upper()} {v:.0f}" for k, v in nums.items() if k in ("etco2", "rr", "spo2", "pr"))
        return "Waiting for data from the Capnostream (it warms up for about 40 s)."

    def _fc_state(self, s: Snapshot) -> str:
        fcs = s.settings.flow_cable
        link = self.engine.flow_cable
        if not fcs.enabled:
            return "Off: the flow comes from the board."
        if link is None:
            return f"On ({fcs.port or 'no port chosen'}): used at the next connection to the Arduino."
        if link.info is None:
            return "Waiting for the cable's first flow reading."
        text = f"Connected: {link.info.sensor}, serial {link.info.serial}, {link.samples_in} readings."
        if link.has_pressure:
            paw = link.last_paw
            text += f" Airway pressure {paw:.1f} cmH2O (recorded as v2)." if paw == paw else " Airway pressure: no reading."
        return text
