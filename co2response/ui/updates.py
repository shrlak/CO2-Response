"""Update now, from inside the desktop window.

The two halves of ``updater.UpdateJob`` each run on a background thread behind a small
progress window, so the monitor keeps drawing while it waits:

1. ``prepare_update`` (the monitor is still running): ask GitHub for the latest release
   and, in the standalone app, download and check it; then ask the operator whether to
   restart now. Cancel stops it before anything is installed.
2. ``install_update`` (after the window has closed, so never during a recording): swap
   the download into place, or run pip / git pull. ``ui.app.run`` then starts the new
   version with the same options.
"""

from __future__ import annotations

import threading
import time
from typing import Callable

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QMessageBox, QProgressDialog, QWidget

from .. import APP_NAME, __version__, updater


def _wait(app, t: threading.Thread, tick: Callable[[], bool]) -> None:
    """Keep the window responsive while ``t`` runs; ``tick`` returns False to stop waiting."""
    while t.is_alive():
        app.processEvents()
        if not tick():
            return
        time.sleep(0.03)


def _how(kind: str) -> str:
    if kind in updater.SELF_INSTALLING:
        return "The monitor closes, installs it (the previous version is kept beside it) and opens again with the same settings."
    if kind == "git":
        return "The monitor closes, updates this copy of the repository (git pull) and opens again."
    return "The monitor closes, installs it from GitHub with pip (about a minute) and opens again."


def prepare_update(parent: QWidget | None = None, job: updater.UpdateJob | None = None, ask: Callable[[str, str], bool] | None = None) -> updater.UpdateJob | None:
    """Look for a newer version (and download it, in the standalone app) and ask whether to
    restart now. Returns the job to install once the window has closed, or None."""
    app = QApplication.instance()
    job = job or updater.UpdateJob()
    dlg = QProgressDialog("Checking for a newer version …", "Cancel", 0, 0, parent)
    dlg.setWindowTitle(f"Update {APP_NAME}")
    dlg.setWindowModality(Qt.WindowModality.WindowModal)
    dlg.setMinimumDuration(0)
    dlg.setAutoClose(False)
    dlg.setAutoReset(False)
    dlg.show()
    t = threading.Thread(target=job.prepare, name="update check", daemon=True)
    t.start()

    def tick() -> bool:
        if dlg.wasCanceled():
            job.cancel()
            return job.total > 0  # downloading: let it stop cleanly; still asking GitHub: leave it
        if job.total:
            pct = 100 * job.done // max(1, job.total)
            dlg.setLabelText(f"Downloading the update … {pct} %")
            dlg.setRange(0, 100)
            dlg.setValue(pct)
        return True

    _wait(app, t, tick)
    cancelled = dlg.wasCanceled()
    dlg.close()
    if cancelled:
        return None
    if not job.ready:
        QMessageBox.information(parent, f"Update {APP_NAME}", job.message or f"{APP_NAME} {__version__} is up to date.")
        return None
    what = "is downloaded" if job.kind in updater.SELF_INSTALLING else "is available"
    question = f"{APP_NAME} {job.tag} {what} (this is {__version__}).\n\n{_how(job.kind)}\n\nInstall it and restart now?"
    if ask is None:

        def ask(title: str, text: str) -> bool:
            return QMessageBox.question(parent, title, text) == QMessageBox.StandardButton.Yes

    if not ask(f"Update {APP_NAME}", question):
        if job.kind in updater.SELF_INSTALLING:
            QMessageBox.information(parent, f"Update {APP_NAME}", f"{job.tag} stays downloaded and installs the next time {APP_NAME} is closed or started.")
        return None
    return job


def install_update(job: updater.UpdateJob) -> bool:
    """Install what ``prepare_update`` found, behind a progress window that cannot be
    cancelled (a half-done install is never left). Returns True when it is in place."""
    app = QApplication.instance()
    dlg = QProgressDialog(f"Installing {APP_NAME} {job.tag} …", "", 0, 0)
    dlg.setWindowTitle(f"Update {APP_NAME}")
    dlg.setCancelButton(None)
    dlg.setMinimumDuration(0)
    dlg.show()
    t = threading.Thread(target=job.install, name="update install", daemon=True)
    t.start()
    _wait(app, t, lambda: True)
    dlg.close()
    if job.message:
        print(job.message, flush=True)
    return job.installed
