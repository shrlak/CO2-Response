"""Where this computer is, for the barometric-pressure lookup (desktop window).

Uses Qt's positioning (the system's location services: GPS, Wi-Fi): Core Location on
macOS, Windows location services, geoclue on Linux. The standalone app always has it
(release.yml installs ``PySide6-Addons`` for the build); a pip or source install has it
once ``PySide6-Addons`` is installed (the same version as ``PySide6-Essentials``). Without it,
or with location services off or not allowed, nothing happens here and the lookup
finds the lab another way (co2response/barometer.py: the place entered, Windows
location services, or the internet address's city).
"""

from __future__ import annotations

import math
import time

from PySide6.QtCore import QObject, QTimer

from ..barometer import DEVICE_MAX_AGE_S, Fix


def location_sources() -> list[str]:
    """The system location services Qt can use here, e.g. ['corelocation'] on macOS,
    ['winrt'] on Windows, ['geoclue2', 'nmea'] on Linux; [] without Qt's positioning."""
    try:
        from PySide6.QtCore import QCoreApplication
        from PySide6.QtPositioning import QGeoPositionInfoSource
    except ImportError:
        return []
    _app = QCoreApplication.instance() or QCoreApplication([])  # noqa: F841 - plugins need an application
    return [str(s) for s in QGeoPositionInfoSource.availableSources()]


def start_positioning(app, engine) -> QObject | None:
    """Ask the system where the computer is now and every 30 min, while the settings
    allow it, and give the engine each answer. Returns the position source, or None."""
    try:
        from PySide6.QtPositioning import QGeoPositionInfo, QGeoPositionInfoSource
    except ImportError:
        return None
    try:
        app.setDesktopFileName("co2response")  # geoclue (Linux) asks which program wants it
    except (AttributeError, RuntimeError):
        pass
    src = QGeoPositionInfoSource.createDefaultSource(app)
    if src is None:
        return None

    def wanted() -> bool:
        b = engine.settings.barometer
        return b.auto and b.use_device_location and not b.place

    def got(info) -> None:
        c = info.coordinate()
        if not c.isValid():
            return
        acc = info.attribute(QGeoPositionInfo.Attribute.HorizontalAccuracy) if info.hasAttribute(QGeoPositionInfo.Attribute.HorizontalAccuracy) else math.nan
        first = engine.device_location is None
        engine.device_location = Fix(
            c.latitude(), c.longitude(), "device", f"{c.latitude():.2f}, {c.longitude():.2f}", accuracy_km=acc / 1000 if math.isfinite(acc) else math.nan, at=time.time()
        )
        reading = engine.barometer.reading
        if first and (reading is None or reading.source == "ip"):
            engine.barometer.soon()  # a better location than the internet address's city

    def ask() -> None:
        if wanted():
            src.requestUpdate(15000)

    src.positionUpdated.connect(got)
    _with_permission(app, ask)
    timer = QTimer(src, timeout=ask)
    timer.start(int(DEVICE_MAX_AGE_S * 1000))
    return src


def _with_permission(app, then) -> None:
    """Run ``then`` once the system allows this app to know its location (macOS asks the
    user the first time; on other systems it is usually allowed already)."""
    try:
        from PySide6.QtCore import QLocationPermission, Qt
    except ImportError:
        then()
        return
    perm = QLocationPermission()
    perm.setAccuracy(QLocationPermission.Accuracy.Approximate)
    status = app.checkPermission(perm)
    if status == Qt.PermissionStatus.Granted:
        then()
    elif status == Qt.PermissionStatus.Undetermined:

        def answered(p) -> None:
            if app.checkPermission(p) == Qt.PermissionStatus.Granted:
                then()

        try:
            app.requestPermission(perm, answered)
        except (TypeError, RuntimeError):
            then()
