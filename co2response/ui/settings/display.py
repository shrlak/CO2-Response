"""Settings > Display & units, and Settings > Alarms."""

from __future__ import annotations

import dataclasses

from PySide6.QtWidgets import QVBoxLayout

from ... import APP_NAME, __version__, updater
from ...engine.monitor import MonitorEngine, Snapshot
from ...forms import PROCESSING_FIELDS, SPO2_FIELDS
from ..alarm_form import AlarmForm, confirm_alarms_off
from ..spec_form import SpecForm
from ..widgets import (
    Form,
    Seg,
    button,
    combo,
    hbox,
    label,
    set_combo,
    set_prop,
    toggle,
)
from .common import Page


class DisplayPage(Page):
    def __init__(self, engine: MonitorEngine, window) -> None:
        super().__init__()
        self.engine = engine
        self.window = window
        s = engine.settings
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        lay.addWidget(label("Display & units", "h2"))
        lay.addWidget(label("How the monitor looks and how raw signals are turned into numbers.", "lead", wrap=True))
        lay.addWidget(label("SCREEN", "h3"))
        f = Form()
        self.theme = Seg([("dark", "Dark"), ("light", "Light"), ("system", "Match system")], s.theme)
        self.theme.changed.connect(lambda v: engine.update_settings(theme=v))
        f.add("theme", "Theme", self.theme, hint="Dark is easier on the eyes in a dim room or overnight. Light suits a bright bench.")
        self.unit = Seg([("mmHg", "mmHg"), ("%", "%")], s.co2_unit)
        self.unit.changed.connect(lambda v: engine.update_settings(co2_unit=v))
        f.add("unit", "CO2 units", self.unit, hint="Alarm limits are always set in mmHg.")
        self.sweep = combo([(x, f"{x} s per screen") for x in (6, 12, 30, 60)], s.sweep_sec, lambda v: engine.update_settings(sweep_sec=v))
        f.add("sweep", "Sweep speed", self.sweep)
        self.co2scale = combo([(x, f"0–{x} mmHg") for x in (40, 60, 80, 100)], s.co2_scale_max_mm_hg, lambda v: engine.update_settings(co2_scale_max_mm_hg=v))
        f.add("co2scale", "Capnogram scale", self.co2scale)
        self.flowscale = combo([(x, f"±{x} L/min") for x in (30, 60, 100, 200)], s.flow_scale_lpm, lambda v: engine.update_settings(flow_scale_lpm=v))
        f.add("flowscale", "Flow scale", self.flowscale)
        self.raw = toggle(s.show_raw_volts, lambda v: engine.update_settings(show_raw_volts=v))
        f.add("raw", "Show raw volts on the monitor", self.raw, hint="Useful while calibrating; hide it for clinical use.")
        lay.addWidget(f)

        lay.addSpacing(10)
        lay.addWidget(label("SIGNAL PROCESSING", "h3"))
        g = SpecForm(PROCESSING_FIELDS, lambda: engine.settings.processing, self._p)
        lay.addWidget(g)
        self.proc_form = g

        lay.addSpacing(10)
        lay.addWidget(label("SPO2 (SAFETY CHANNEL)", "h3"))
        self.spo2_form = SpecForm(SPO2_FIELDS, lambda: engine.settings.spo2, lambda patch: engine.update_settings(spo2=dataclasses.replace(engine.settings.spo2, **patch)))
        lay.addWidget(self.spo2_form)
        lay.addSpacing(10)
        lay.addWidget(label("UPDATES", "h3"))
        kind = updater.install_kind()
        self.kind = kind
        u = Form()
        self.update_status = label("", "note", wrap=True)
        u.add("version", "Version", self.update_status)
        self.update_button = button("Check for updates…", self._update_now, kind="primary", small=True)
        u.add(
            "updatenow",
            "Update now",
            hbox(self.update_button, stretch_end=True),
            hint="Looks for a newer version and, if there is one, installs it: the monitor closes, updates and opens again with the same settings. "
            "Not while a recording is on. If it cannot be installed, this version keeps running.",
        )
        self.autoupdate = toggle(s.auto_update, lambda v: engine.update_settings(auto_update=v))
        if kind in updater.SELF_INSTALLING:
            auto, hint = (
                "Update automatically",
                "Every time the app is closed it checks for a newer release, downloads it and installs it, so the next start runs it (Skip in the small window stops it). "
                "While it runs it also checks once a day in the background; nothing changes during a recording, and the previous version is kept beside it.",
            )
        else:
            auto, hint = (
                "Look for new versions",
                "Once a day, asks GitHub whether a newer version is out and, if so, shows an Update button at the top. Nothing is installed until you press it.",
            )
        u.add("autoupdate", auto, self.autoupdate, hint=hint + " Set CO2R_NO_UPDATE=1 to turn updates off for a computer that must never change.")
        lay.addWidget(u)
        lay.addStretch(1)

    def _update_now(self) -> None:
        self.window.update_now()

    def _p(self, patch: dict) -> None:
        self.engine.update_settings(processing=dataclasses.replace(self.engine.settings.processing, **patch))

    def refresh(self, s: Snapshot, force: bool = False) -> None:
        st = s.settings
        p = st.processing
        self.theme.set_value(st.theme)
        self.unit.set_value(st.co2_unit)
        set_combo(self.sweep, st.sweep_sec)
        set_combo(self.co2scale, st.co2_scale_max_mm_hg)
        set_combo(self.flowscale, st.flow_scale_lpm)
        self.proc_form.refresh(p, s)
        self.spo2_form.refresh(st.spo2, s)
        if self.autoupdate.isChecked() != st.auto_update:
            self.autoupdate.setChecked(st.auto_update)
        tag = getattr(self.window, "update_tag", None)
        off = not updater.enabled_by_environment()
        text = f"This is {APP_NAME} {__version__} ({updater.KIND_LABEL.get(self.kind, self.kind)})."
        if off:
            text += " Updates are turned off on this computer (CO2R_NO_UPDATE)."
        elif tag:
            text += f" Version {tag} is out."
        if self.update_status.text() != text:
            self.update_status.setText(text)
        self.update_button.setEnabled(not off and not s.recording.active)
        self.update_button.setText(f"Update to {tag}…" if tag else "Check for updates…")


class AlarmsPage(Page):
    def __init__(self, engine: MonitorEngine, window) -> None:
        super().__init__()
        self.engine = engine
        self.window = window
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        lay.addWidget(label("Alarms", "h2"))
        lay.addWidget(label("CO2 limits, delays and audio. Changes apply immediately. Technical alarms (no data, sensor at rail, device disconnected) are always on.", "lead", wrap=True))
        lay.addWidget(label("The warning limit tells the operator the end of the test is near; the stop limit says to turn the valve back to room air now.", "note", wrap=True))
        self.form = AlarmForm(engine)
        lay.addWidget(self.form)
        self.arm = button("Arm audio", lambda: engine.arm_audio(), kind="primary")
        self.off = button("Turn alarms off…", self._toggle_off)
        self.off.setAccessibleName("Turn the alarms off or back on")
        lay.addLayout(hbox(self.arm, button("Test alarm (high, then medium tone)", self._test), self.off, stretch_end=True))
        self.audio = label("", "note", wrap=True)
        lay.addWidget(self.audio)
        lay.addStretch(1)

    def _test(self) -> None:
        if self.engine.alarms.is_disarmed():
            self.window.toast("The alarms are off: turn them back on to hear the test tones.")
        elif not self.engine.audio.armed:
            self.window.toast("No sound output is armed: press Arm audio first to hear the test tones.")
        self.engine.test_alarm()

    def _toggle_off(self) -> None:
        if self.engine.alarms.is_disarmed():
            self.engine.arm_alarms()
        else:
            confirm_alarms_off(self, self.engine)

    def refresh(self, s: Snapshot, force: bool = False) -> None:
        self.form.refresh(s.settings.alarms, s)
        self.arm.setText(f"Audio armed ({s.audio_backend})" if s.audio_armed else "Arm audio")
        self.off.setText("Turn alarms back on" if s.alarms_off else "Turn alarms off…")
        set_prop(self.off, "kind", "primary" if s.alarms_off else "")
        a = self.engine.audio
        self.audio.setText(
            "Tones play through the computer's speaker." if s.audio_backend == "speaker" else f"No sound device was found ({a.error}); alarms use the system beep." if s.audio_armed else f"No sound output: {a.error or 'unknown'}"
        )
