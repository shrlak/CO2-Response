"""Settings > General, and Settings > Alarms."""

from __future__ import annotations

import dataclasses

from PySide6.QtWidgets import QVBoxLayout

from ... import APP_NAME, __version__, updater
from ...engine.monitor import MonitorEngine, Snapshot
from ...forms import PROCESSING_FIELDS
from ..alarm_form import AlarmForm, confirm_alarms_off
from ..spec_form import SpecForm
from ..widgets import (
    Form,
    Seg,
    button,
    hbox,
    label,
    set_prop,
    toggle,
)
from .common import Page


class DisplayPage(Page):
    """Settings > General: the screen, the lab's conditions and updates."""

    def __init__(self, engine: MonitorEngine, window) -> None:
        super().__init__()
        self.engine = engine
        self.window = window
        s = engine.settings
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        lay.addWidget(label("General", "h2"))
        f = Form()
        self.theme = Seg([("dark", "Dark"), ("light", "Light"), ("system", "Match system")], s.theme)
        self.theme.changed.connect(lambda v: engine.update_settings(theme=v))
        f.add("theme", "Theme", self.theme)
        self.unit = Seg([("mmHg", "mmHg"), ("%", "%")], s.co2_unit)
        self.unit.changed.connect(lambda v: engine.update_settings(co2_unit=v))
        f.add("unit", "CO2 units", self.unit, hint="Alarm limits are always set in mmHg.")
        lay.addWidget(f)

        lay.addSpacing(10)
        lay.addWidget(label("LAB CONDITIONS", "h3"))
        self.proc_form = SpecForm(PROCESSING_FIELDS, lambda: engine.settings.processing, self._p)
        lay.addWidget(self.proc_form)

        lay.addSpacing(10)
        lay.addWidget(label("UPDATES", "h3"))
        kind = updater.install_kind()
        self.kind = kind
        u = Form()
        self.update_status = label("", "note", wrap=True)
        u.add("version", "Version", self.update_status)
        self.update_button = button("Check for updates…", self._update_now, kind="primary", small=True)
        u.add("updatenow", "Update now", hbox(self.update_button, stretch_end=True), hint="Not while a recording is on.")
        self.autoupdate = toggle(s.auto_update, lambda v: engine.update_settings(auto_update=v))
        auto = "Update automatically" if kind in updater.SELF_INSTALLING else "Look for new versions"
        u.add("autoupdate", auto, self.autoupdate)
        lay.addWidget(u)
        lay.addStretch(1)

    def _update_now(self) -> None:
        self.window.update_now()

    def _p(self, patch: dict) -> None:
        self.engine.update_settings(processing=dataclasses.replace(self.engine.settings.processing, **patch))

    def refresh(self, s: Snapshot, force: bool = False) -> None:
        st = s.settings
        self.theme.set_value(st.theme)
        self.unit.set_value(st.co2_unit)
        self.proc_form.refresh(st.processing, s)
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
        lay.addWidget(label("Changes apply immediately. The warning limit says the end of the test is near; the stop limit says to go back to room air now.", "lead", wrap=True))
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
