"""The hardware check, shown under the connected device in Settings > Connection."""

from __future__ import annotations

from datetime import datetime

from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QProgressBar,
    QTableWidget,
    QTableWidgetItem,
    QWidget,
)

from ...engine.link_test import overall, report_text
from ...engine.monitor import HardwareCheckJob, MonitorEngine, Snapshot
from .. import theme
from ..widgets import Card, Seg, button, hbox, label, set_prop
from .common import save_text

CHIP = {"pass": "PASS", "warn": "CHECK", "fail": "FAIL", "info": "NOTE"}
VERDICT = {"pass": "All checks passed.", "warn": "Usable, but check the items marked CHECK.", "fail": "Fix the items marked FAIL before using this setup."}


class HardwareCheck(Card):
    def __init__(self, engine: MonitorEngine, window) -> None:
        super().__init__("Hardware check", "USB link, ADC and each sensor's wiring")
        self.engine, self.window = engine, window
        self.job: HardwareCheckJob | None = None
        self.shown_results = None
        self.add(label("Run it after wiring or moving the setup, while breathing through the sensors. 10 minutes is the acceptance test for a new setup.", "note", wrap=True))
        self.length = Seg([(10, "10 s"), (60, "1 min"), (600, "10 min")], 10)
        self.run_btn = button("Run hardware check", self.run, kind="primary")
        self.stop_btn = button("Stop early", self.stop, kind="danger")
        self.need = label("Connect the Arduino or start the simulator first.", "note")
        self.i2c = label("", "warn")
        self.add(hbox(self.length, self.run_btn, self.stop_btn, self.need, self.i2c, stretch_end=True))
        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        self.progress.setRange(0, 1000)
        self.add(self.progress)
        self.verdict = label("")
        self.add(self.verdict)
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["", "Check", "Result", "What to do"])
        self.table.verticalHeader().hide()
        self.table.setShowGrid(False)
        self.table.setWordWrap(True)
        self.table.setSelectionMode(QTableWidget.SelectionMode.NoSelection)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.add(self.table)
        self.save_btn = button("Save report (.txt)", self.save, small=True)
        self.add(hbox(self.save_btn, stretch_end=True))
        self._show(None)

    def run(self) -> None:
        try:
            self.job = self.engine.run_hardware_check(self.length.value())
        except RuntimeError as e:
            self.window.toast(str(e))
            return
        self.shown_results = None
        self._show(None)

    def stop(self) -> None:
        if self.job:
            self.job.cancel()

    def save(self) -> None:
        if not self.shown_results:
            return
        p = save_text(self, f"co2r_hardware-check_{datetime.now():%Y-%m-%d-%H-%M-%S}.txt", report_text(self.shown_results[0], self.shown_results[1]), "Text files (*.txt)")
        if p:
            self.window.toast(f"Saved {p.name}.")

    def _show(self, results) -> None:
        running = self.job is not None and not self.job.done
        self.run_btn.setVisible(not running)
        self.stop_btn.setVisible(running)
        self.progress.setVisible(running)
        has = results is not None
        self.verdict.setVisible(has)
        self.table.setVisible(has)
        self.save_btn.setVisible(has)
        if not has:
            return
        p = theme.current
        v = overall(results)
        self.verdict.setText(VERDICT[v])
        set_prop(self.verdict, "role", {"pass": "ok", "warn": "warn", "fail": "err"}[v])
        self.table.setRowCount(len(results))
        for i, r in enumerate(results):
            chip = label(CHIP[r.status])
            chip.setProperty("chip", r.status)
            holder = QWidget()
            holder.setLayout(hbox(chip, margins=(4, 4, 4, 4), stretch_end=True))
            self.table.setCellWidget(i, 0, holder)
            self.table.setItem(i, 1, QTableWidgetItem(r.label))
            self.table.setItem(i, 2, QTableWidgetItem(r.result))
            fix = QTableWidgetItem(r.fix or "")
            fix.setForeground(QColor(p.muted))
            self.table.setItem(i, 3, fix)
        self.table.setColumnWidth(0, 80)
        self.table.setColumnWidth(1, 190)
        self.table.setColumnWidth(2, 330)
        self.table.resizeRowsToContents()
        self.table.setFixedHeight(self.table.horizontalHeader().height() + sum(self.table.rowHeight(i) for i in range(len(results))) + 6)

    def refresh(self, s: Snapshot) -> None:
        connected = s.status == "connected"
        self.run_btn.setEnabled(connected)
        self.need.setVisible(not connected and not (self.job and not self.job.done))
        self.i2c.setText(f"Device I2C scan: {s.i2c_scan}" if s.i2c_scan else "")
        self.i2c.setVisible(bool(s.i2c_scan))
        job = self.job
        if job is None:
            return
        if not job.done:
            self.progress.setValue(int(job.progress * 1000))
            self.stop_btn.setText(f"Stop early ({round(job.progress * 100)} %)")
            self._show(None)
        elif self.shown_results is None or self.shown_results[0] is not job.results:
            self.shown_results = (job.results, job.seconds)
            self._show(job.results)
