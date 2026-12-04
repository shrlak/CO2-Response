"""Settings > Recordings: record, import, list, export and delete sessions."""

from __future__ import annotations

import dataclasses
import shutil
import time
from pathlib import Path

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QFileDialog,
    QHeaderView,
    QLineEdit,
    QMenu,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ... import __version__
from ...engine.monitor import MonitorEngine, Snapshot
from ...forms import TEST_FIELDS
from ...storage.library import STATUS_LABELS, SessionRecord
from ...storage.report import build_report, report_pdf
from ...storage.session_file import ParsedSession, breaths_csv, events_csv
from ..spec_form import SpecForm
from ..widgets import (
    Card,
    Form,
    button,
    duration,
    hbox,
    label,
    set_prop,
    size_text,
    stamp,
)
from .common import Page, downloads_dir, parse_then, save_bytes, save_text


def export_report(window, file_name: str, parsed: ParsedSession) -> None:
    """Save a session's CO2 response report as a PDF the user picks a place for."""
    base = file_name[:-4] if file_name.lower().endswith(".csv") else file_name
    data = report_pdf(build_report(parsed, file_name, app_version=__version__, generated_ms=time.time() * 1000))
    p = save_bytes(window, f"{base}_report.pdf", data)
    if p:
        window.toast(f"Saved {p.name}.")


def export_session(window, engine: MonitorEngine, rec: SessionRecord, what: str) -> None:
    """Save a whole session, its breaths, or its events to a file the user picks."""
    try:
        if what == "session":
            path, _ = QFileDialog.getSaveFileName(window, "Save session file", str(downloads_dir() / rec.file_name), "CSV files (*.csv)")
            if path:
                shutil.copyfile(engine.library.path(rec), path)
                window.toast(f"Saved {Path(path).name}.")
            return
    except OSError as e:
        window.toast(f"Export failed: {e}", 6000)
        return

    def ready(parsed: ParsedSession) -> None:
        try:
            if what == "report":
                export_report(window, rec.file_name, parsed)
                return
            base = rec.file_name[:-4] if rec.file_name.lower().endswith(".csv") else rec.file_name
            name = f"{base}_{'breaths' if what == 'breaths' else 'events'}.csv"
            p = save_text(window, name, breaths_csv(parsed) if what == "breaths" else events_csv(parsed))
            if p:
                window.toast(f"Saved {p.name}.")
        except (OSError, ValueError) as e:
            window.toast(f"Export failed: {e}", 6000)

    if rec.bytes > engine.library.BIG_SESSION_BYTES:
        window.toast(f"Reading {rec.file_name}…", 2500)
    # a long recording is read in steps, so the monitor keeps running meanwhile
    parse_then(window, engine.library, rec.id, ready, lambda e: window.toast(f"Export failed: {e}", 6000))


class DataPage(Page):
    """Settings > Recordings: record, then open, export or delete the saved sessions."""

    def __init__(self, engine: MonitorEngine, window) -> None:
        super().__init__()
        self.engine = engine
        self.window = window
        self.setAcceptDrops(True)
        s = engine.settings
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(12)
        lay.addWidget(label("Recordings", "h2"))
        lay.addWidget(label("Each recording is one CSV file with every sample, breath, alarm and marker. Never put a name, MRN or date of birth in the study code.", "lead", wrap=True))
        rec = Card("Recording")
        f = Form()
        self.study = QLineEdit(s.study_code)
        self.study.setMaxLength(40)
        self.study.setFixedWidth(220)
        self.study.editingFinished.connect(lambda: engine.update_settings(study_code=self.study.text().strip()))
        f.add("study", "Study code", self.study, hint="Goes in the file name and header.")
        rec.add(f)
        self.test_form = SpecForm(TEST_FIELDS, lambda: engine.settings.test, lambda patch: engine.update_settings(test=dataclasses.replace(engine.settings.test, **patch)))
        rec.add(self.test_form)
        self.rec_text = label("", "muted", wrap=True)
        rec.add(self.rec_text)
        self.rec_btn = button("Start recording", window.toggle_recording, kind="primary")
        rec.add(hbox(self.rec_btn, stretch_end=True))
        lay.addWidget(rec)

        lst = Card("Saved sessions")
        lst.add(hbox(button("Import files…", self._import_dialog, small=True), button("Open folder", self._open_folder, small=True), stretch_end=True))
        self.table = QTableWidget(0, 7)
        self.table.setHorizontalHeaderLabels(["File", "Study", "Started", "Length", "Breaths", "Status", ""])
        self.table.verticalHeader().hide()
        self.table.setShowGrid(False)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setSelectionMode(QTableWidget.SelectionMode.NoSelection)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setStretchLastSection(True)
        lst.add(self.table)
        self.empty = label("No sessions yet. Record one, or import a .csv session or a LabChart .txt export.", "note")
        lst.add(self.empty)
        self.folder = label("", "note", wrap=True, selectable=True)
        lst.add(self.folder)
        lay.addWidget(lst)
        self.list_card = lst
        lay.addStretch(1)
        self._key = None
        self._confirm: str | None = None

    # ---------- actions

    def _import_dialog(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(self, "Import session files", str(downloads_dir()), "Session files and LabChart text exports (*.csv *.txt);;All files (*)")
        self.import_files([Path(p) for p in paths])

    def import_files(self, paths: list[Path]) -> None:
        for p in paths:
            try:
                rec, _ = self.engine.library.import_file(p)
                self.window.toast(f"Imported {p.name}: {rec.stats.get('breaths', 0)} breaths, {duration(rec.stats.get('duration_s', 0) * 1000)}.", 5000)
            except (OSError, ValueError) as e:
                self.window.toast(f"Could not import {p.name}: {e}", 7000)
        if paths:
            self.engine.library_changed()

    def dragEnterEvent(self, e) -> None:  # noqa: N802
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e) -> None:  # noqa: N802
        self.import_files([Path(u.toLocalFile()) for u in e.mimeData().urls() if u.isLocalFile()])

    def _open_folder(self) -> None:
        folder = self.engine.library.folder
        folder.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))

    def _delete(self, rec: SessionRecord) -> None:
        if self._confirm != rec.id:
            self._confirm = rec.id
            self._key = None
            return
        self.engine.library.delete(rec.id)
        self._confirm = None
        self.engine.library_changed()
        self.window.toast(f"Deleted {rec.file_name}.")

    def _export_menu(self, rec: SessionRecord, anchor: QWidget) -> None:
        m = QMenu(self)
        m.addAction("Whole session (one .csv)", lambda: export_session(self.window, self.engine, rec, "session"))
        m.addAction("Breaths only (.csv)", lambda: export_session(self.window, self.engine, rec, "breaths"))
        m.addAction("Alarms & events only (.csv)", lambda: export_session(self.window, self.engine, rec, "events"))
        m.addAction("CO2 response report (.pdf)", lambda: export_session(self.window, self.engine, rec, "report"))
        m.exec(anchor.mapToGlobal(anchor.rect().bottomLeft()))

    # ---------- refresh

    def refresh(self, s: Snapshot, force: bool = False) -> None:
        r = s.recording
        if not self.study.hasFocus() and self.study.text() != s.settings.study_code:
            self.study.setText(s.settings.study_code)
        self.study.setEnabled(not r.active)
        self.test_form.refresh(s.settings.test, s)
        self.list_card.meta.setText("")
        if r.active:
            err = f" Writing to disk failed ({r.write_error}); the rest is kept in memory and saved when you stop." if r.write_error else ""
            self.rec_text.setText(f"Recording <b>{r.file_name}</b> for <b>{duration(s.now - r.started_at)}</b>, {size_text(r.bytes)} so far{', written to disk every second' if r.stored else ''}.{err}")
        else:
            self.rec_text.setText(f"Next file: {self.engine.next_file_name()}.")
        self.rec_btn.setText("Stop and save file" if r.active else "Start recording")
        set_prop(self.rec_btn, "kind", "danger" if r.active else "primary")
        self.folder.setText(f"Session files are kept in {r.folder}")

        key = (r.library_version, int(s.now // 2000) if r.active else 0, self._confirm)
        if key != self._key or force:
            self._key = key
            self._fill_sessions(s)

    def _fill_sessions(self, s: Snapshot) -> None:
        lib = self.engine.library
        try:
            recs = lib.list()
        except OSError:
            recs = []
        u = lib.usage()
        self.list_card.meta.setText(f"{size_text(u[0])} used · {size_text(u[1])} free on this disk" if u else "")
        self.table.setRowCount(len(recs))
        self.table.setVisible(bool(recs))
        self.empty.setVisible(not recs)
        for i, rec in enumerate(recs):
            recording = rec.status == "recording"
            if recording and s.recording.active:
                length = s.now - rec.started_at
            else:
                d = rec.stats.get("duration_s")
                length = d * 1000 if d is not None else (rec.ended_at or rec.last_write_at) - rec.started_at
            cells = [rec.file_name, rec.study_code or "—", stamp(rec.started_at), duration(length), str(rec.stats.get("breaths", "—"))]
            for j, text in enumerate(cells):
                self.table.setItem(i, j, QTableWidgetItem(text))
            chip = label(STATUS_LABELS.get(rec.status, rec.status))
            chip.setProperty("chip", rec.status)
            holder = QWidget()
            holder.setLayout(hbox(chip, stretch_end=True, margins=(4, 0, 4, 0)))
            self.table.setCellWidget(i, 5, holder)
            acts = QWidget()
            exp = button("Export ▾", small=True)
            exp.clicked.connect(lambda _=False, rec=rec, b=exp: self._export_menu(rec, b))
            items = [button("Open", lambda rec=rec: self.window.open_review(rec.id), small=True), exp]
            if self._confirm == rec.id:
                items += [button("Confirm delete", lambda rec=rec: self._delete(rec), kind="danger", small=True), button("Keep", self._keep, small=True)]
            else:
                d = button("Delete", lambda rec=rec: self._delete(rec), small=True)
                d.setEnabled(not (recording and s.recording.active))
                items.append(d)
            acts.setLayout(hbox(*items, spacing=6, margins=(4, 2, 4, 2), stretch_end=True))
            self.table.setCellWidget(i, 6, acts)
            self.table.setRowHeight(i, 38)
        self.table.resizeColumnsToContents()
        self.table.setColumnWidth(5, max(self.table.columnWidth(5), 110))
        h = self.table.horizontalHeader().height() + 38 * len(recs) + 6
        self.table.setFixedHeight(min(h, 420))

    def _keep(self) -> None:
        self._confirm = None
        self._key = None
