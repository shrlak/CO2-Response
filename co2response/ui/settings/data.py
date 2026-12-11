"""Settings > Recordings: record, import, list, export and delete sessions."""

from __future__ import annotations

import dataclasses
import shutil
import time
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices, QFont, QFontMetrics
from PySide6.QtWidgets import (
    QBoxLayout,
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
from .. import theme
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


#: the columns of the saved sessions; the file name takes what width is left. When there is
#: none, the file name is hidden, then the study code (both are in each row's tooltip): the
#: buttons are always in view
COLUMNS = ["Started", "Study", "Length", "Breaths", "Status", "File", ""]
STARTED, STUDY, LENGTH, BREATHS, STATUS, FILE, ACTIONS = range(len(COLUMNS))
ROW_H = 38
#: the page puts the recording form beside the saved sessions from this width on
SIDE_BY_SIDE = 1180


def started_text(ms: float) -> str:
    """When a session started, to the second (two sessions in one minute stay apart)."""
    return datetime.fromtimestamp(ms / 1000).strftime("%d %b %Y %H:%M:%S")


class DataPage(Page):
    """Settings > Recordings: record, then find, open, export or delete the saved sessions."""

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
        lead = label("Each recording is one CSV file with every sample, breath, alarm and marker. Never put a name, MRN or date of birth in the study code.", "lead", wrap=True)
        lead.setMaximumWidth(760)
        lay.addWidget(lead)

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
        self.rec_text.setTextFormat(Qt.TextFormat.RichText)
        rec.add(self.rec_text)
        self.rec_btn = button("Start recording", window.toggle_recording, kind="primary")
        rec.add(hbox(self.rec_btn, stretch_end=True))
        self.rec_card = rec

        lst = Card("Saved sessions")
        self.filter = QLineEdit()
        self.filter.setPlaceholderText("Filter by study, file, date or status")
        self.filter.setClearButtonEnabled(True)
        self.filter.setFixedWidth(300)
        self.filter.textChanged.connect(self._filter_changed)
        lst.add(hbox(self.filter, 1, button("Import files…", self._import_dialog, small=True), button("Open folder", self._open_folder, small=True)))
        t = self.table = QTableWidget(0, len(COLUMNS))
        t.setHorizontalHeaderLabels(COLUMNS)
        t.verticalHeader().hide()
        t.setShowGrid(False)
        t.setWordWrap(False)
        t.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        t.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        t.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        t.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        # the page scrolls, not the table: every session is in view and nothing is cut off at the side
        t.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        t.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        t.cellDoubleClicked.connect(lambda row, _col: self._open_row(row))
        head = t.horizontalHeader()
        head.setStretchLastSection(False)
        head.setMinimumSectionSize(48)
        head.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        for c in range(len(COLUMNS)):
            head.setSectionResizeMode(c, QHeaderView.ResizeMode.ResizeToContents)
        head.setSectionResizeMode(FILE, QHeaderView.ResizeMode.Stretch)
        head.setSectionResizeMode(ACTIONS, QHeaderView.ResizeMode.Fixed)  # set from its buttons in _fill_sessions
        # sorted by clicking a column's title; the arrow is in the title's text (Qt's own sort
        # indicator keeps room for itself in every column, which pushed the buttons out of view)
        head.setSectionsClickable(True)
        head.sectionClicked.connect(self._sort_by)
        lst.add(t)
        for c, text in enumerate(COLUMNS):
            t.setHorizontalHeaderItem(c, QTableWidgetItem(text))
        t.horizontalHeaderItem(BREATHS).setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.empty = label("No sessions yet. Record one, or import a .csv session or a LabChart .txt export.", "note", wrap=True)
        lst.add(self.empty)
        self.folder = label("", "note", wrap=True, selectable=True)
        lst.add(self.folder)
        self.list_card = lst

        # beside each other on a wide window, one above the other on a narrow one
        self.cols = QBoxLayout(QBoxLayout.Direction.TopToBottom)
        self.cols.setSpacing(12)
        self.cols.addWidget(rec)
        self.cols.addWidget(lst, 1)
        lay.addLayout(self.cols)
        lay.addStretch(1)
        self._side_by_side: bool | None = None
        self._arrange()

        self.sort_col, self.sort_desc = STARTED, True
        self._show_sort()
        self._key = None
        self._confirm: str | None = None
        self.row_ids: list[str] = []
        self._recording_row: int | None = None

    # ---------- layout

    def resizeEvent(self, e) -> None:  # noqa: N802
        super().resizeEvent(e)
        self._arrange()
        self._fit_columns()

    def _arrange(self) -> None:
        side = self.width() >= SIDE_BY_SIDE
        if side == self._side_by_side:
            return
        self._side_by_side = side
        self.cols.setDirection(QBoxLayout.Direction.LeftToRight if side else QBoxLayout.Direction.TopToBottom)
        if side:
            self.rec_card.setFixedWidth(440)
        else:  # its own width, up to 640: no alignment, which would cut the height the wrapped hints need
            self.rec_card.setMinimumWidth(0)
            self.rec_card.setMaximumWidth(640)
        top = Qt.AlignmentFlag.AlignTop
        self.cols.setAlignment(self.rec_card, top if side else Qt.AlignmentFlag(0))
        self.cols.setAlignment(self.list_card, top if side else Qt.AlignmentFlag(0))

    def _fit_columns(self) -> None:
        """Hide the file name, then the study code, when there is no room for them."""
        t, head = self.table, self.table.horizontalHeader()

        def need(c: int) -> int:
            return t.columnWidth(c) if c == ACTIONS else max(t.sizeHintForColumn(c), head.sectionSizeHint(c))

        room = t.viewport().width()
        rest = sum(need(c) for c in range(len(COLUMNS)) if c not in (FILE, STUDY))
        study = rest + need(STUDY) <= room
        t.setColumnHidden(STUDY, not study)
        t.setColumnHidden(FILE, rest + (need(STUDY) if study else 0) + 170 > room)

    # ---------- actions

    def _filter_changed(self, _text: str) -> None:
        self._key = None
        self.refresh(self.engine.snapshot(), force=True)

    def _sort_by(self, col: int) -> None:
        if col == ACTIONS:
            col = self.sort_col
        elif col == self.sort_col:
            self.sort_desc = not self.sort_desc
        else:
            self.sort_col, self.sort_desc = col, col in (STARTED, LENGTH, BREATHS)  # newest, longest, most first
        self._show_sort()
        self._key = None
        self.refresh(self.engine.snapshot(), force=True)

    def _show_sort(self) -> None:
        for c, text in enumerate(COLUMNS):
            arrow = (" ↓" if self.sort_desc else " ↑") if c == self.sort_col else ""
            self.table.horizontalHeaderItem(c).setText(text + arrow)

    def _open_row(self, row: int) -> None:
        if 0 <= row < len(self.row_ids):
            self.window.open_review(self.row_ids[row])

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
        if r.active:
            err = f"<br>Writing to disk failed ({r.write_error}); the rest is kept in memory and saved when you stop." if r.write_error else ""
            self.rec_text.setText(
                f'<span style="color:{theme.current.alarm_high}">●</span> <b>Recording</b> for <b>{duration(s.now - r.started_at)}</b>, '
                f"{size_text(r.bytes)} so far{', written to disk every second' if r.stored else ''}.<br>{r.file_name}{err}"
            )
        else:
            self.rec_text.setText(f"Next file:<br>{self.engine.next_file_name()}")
        self.rec_btn.setText("Stop and save file" if r.active else "Start recording")
        set_prop(self.rec_btn, "kind", "danger" if r.active else "primary")
        self.folder.setText(f"Session files are kept in {r.folder}. Drop .csv sessions or LabChart .txt exports on this page to import them.")

        key = (r.library_version, self._confirm, r.active)
        if key != self._key or force:
            self._key = key
            self._fill_sessions(s)
        elif r.active and self._recording_row is not None:  # only the recording's length changes
            item = self.table.item(self._recording_row, LENGTH)
            if item is not None:
                item.setText(duration(s.now - r.started_at))

    @staticmethod
    def _length(rec: SessionRecord, s: Snapshot) -> float:
        if rec.status == "recording" and s.recording.active:
            return s.now - rec.started_at
        d = rec.stats.get("duration_s")
        return d * 1000 if d is not None else (rec.ended_at or rec.last_write_at) - rec.started_at

    def _sorted(self, rows: list[tuple[SessionRecord, float]]) -> list[tuple[SessionRecord, float]]:
        keys = {
            STARTED: lambda x: x[0].started_at,
            STUDY: lambda x: (x[0].study_code or "").lower(),
            LENGTH: lambda x: x[1],
            BREATHS: lambda x: x[0].stats.get("breaths", -1),
            STATUS: lambda x: STATUS_LABELS.get(x[0].status, x[0].status),
            FILE: lambda x: x[0].file_name.lower(),
        }
        rows = sorted(rows, key=lambda x: x[0].started_at, reverse=True)  # ties: newest first
        return sorted(rows, key=keys[self.sort_col], reverse=self.sort_desc)

    def _fill_sessions(self, s: Snapshot) -> None:
        lib = self.engine.library
        try:
            recs = lib.list()
        except OSError:
            recs = []
        u = lib.usage()
        n = len(recs)
        count = f"{n} session{'s' if n != 1 else ''} · {size_text(sum(r.bytes for r in recs))}" if n else ""
        self.list_card.meta.setText(" · ".join(x for x in (count, f"{size_text(u[1])} free on this disk" if u else "") if x))
        q = self.filter.text().strip().lower()
        rows = [(rec, self._length(rec, s)) for rec in recs]
        if q:
            rows = [x for x in rows if q in " ".join((x[0].file_name, x[0].study_code, started_text(x[0].started_at), STATUS_LABELS.get(x[0].status, x[0].status))).lower()]
        rows = self._sorted(rows)
        self.filter.setVisible(n > 1)
        self.table.clearContents()  # the old row widgets go now, not at the next turn of the event loop
        self.table.setRowCount(len(rows))
        self.table.setVisible(bool(rows))
        self.empty.setVisible(not rows)
        self.empty.setText(f"No sessions match “{self.filter.text().strip()}”." if recs else "No sessions yet. Record one, or import a .csv session or a LabChart .txt export.")
        self.row_ids = [rec.id for rec, _ in rows]
        self._recording_row = None
        right = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        actions_w = 0
        for i, (rec, length) in enumerate(rows):
            recording = rec.status == "recording"
            if recording and s.recording.active:
                self._recording_row = i
            tip = f"{rec.file_name} · study {rec.study_code or '—'}" + (f"\n{rec.source}" if rec.source else "")
            cells = {STARTED: started_text(rec.started_at), STUDY: rec.study_code or "—", LENGTH: duration(length), BREATHS: str(rec.stats.get("breaths", "—")), FILE: rec.file_name}
            for j, text in cells.items():
                item = QTableWidgetItem(text)
                item.setToolTip(tip)
                if j == BREATHS:
                    item.setTextAlignment(right)
                self.table.setItem(i, j, item)
            chip = label(STATUS_LABELS.get(rec.status, rec.status))
            chip.setProperty("chip", rec.status)
            bold = QFont(chip.font())
            bold.setBold(True)
            bold.setPixelSize(12)
            chip.setMinimumWidth(QFontMetrics(bold).horizontalAdvance(chip.text()) + 22)  # the bold text and the chip's padding
            holder = QWidget()
            holder.setLayout(hbox(chip, stretch_end=True, margins=(4, 0, 4, 0)))
            self.table.setCellWidget(i, STATUS, holder)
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
            for b in items:
                b.ensurePolished()  # measured with the stylesheet's padding, so no button is squeezed
            acts.setLayout(hbox(*items, spacing=6, margins=(4, 2, 4, 2), stretch_end=True))
            actions_w = max(actions_w, acts.sizeHint().width())
            self.table.setCellWidget(i, ACTIONS, acts)
            self.table.setRowHeight(i, ROW_H)
        self.table.resizeColumnsToContents()
        self.table.setColumnWidth(ACTIONS, actions_w + 10)  # and the cell's own padding (the stylesheet's), so no button is squeezed
        self.table.setFixedHeight(self.table.horizontalHeader().height() + ROW_H * len(rows) + 4)
        self._fit_columns()

    def _keep(self) -> None:
        self._confirm = None
        self._key = None
