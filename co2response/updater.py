"""Updating CO2-Response from inside the app, for every way it can be installed.

What an installation is (``install_kind``) decides how it updates:

    app        the standalone desktop app (PyInstaller): CO2-Response.exe, the .app in
               CO2-Response.dmg, or the Linux folder in CO2-Response-Linux.tar.gz
    terminal   the standalone terminal program: co2response-terminal, from
               CO2-Response-Terminal-Windows.zip / -macOS.zip / -Linux.tar.gz
    pip        installed with the install script or pip: pip reinstalls it from GitHub
    git        a copy of the repository: git pull

The two standalone builds cannot ``pip install``, so they update themselves from the
GitHub Releases of this project, the same files that are offered for download. Two steps,
kept apart so that an update can never change the program in the middle of a study:

1. **Check and download** (in the background, while the app runs, at most once a day;
   when the operator asks for it, Settings > Updates in the window or the u key in the
   terminal; and, in the desktop app, every time it is closed, see ``update_now``):
   ask GitHub for the latest release; if it is newer than this version, download the
   file for this computer, check its size and SHA-256 against what GitHub lists, and keep
   it in the app's data folder (``updates/``, ``updates-terminal/``). Nothing about the
   subject or the study is sent; the request is a plain GET of the release list.
2. **Install** (when the app *starts*, before any window or recording exists, or when it
   *closes*, after the window and any recording are gone, which is also how "Update now"
   works: the app closes, installs and starts again): swap the downloaded version into
   place, keep the previous one beside it (``.old``) so it can be put back, and start the
   new one. If anything goes wrong the previous version stays in place and runs, and the
   reason is kept for the next check.

The pip and git installs check the same release list (only to say a newer version is
out); "Update now" closes the monitor, runs pip (or git pull) and starts it again, the
same as ``co2response --update`` followed by a restart.

**Not tried on a real Windows or macOS computer.** The logic is tested here (Linux) with
fake releases, fake disk images and files swapped in a temporary folder.
"""

from __future__ import annotations

import hashlib
import json
import os
import queue
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Protocol

from . import APP_NAME, __version__
from .paths import data_dir

REPO = "shrlak/CO2-Response"
REPO_URL = f"https://github.com/{REPO}"
API_LATEST = f"https://api.github.com/repos/{REPO}/releases/latest"
#: the release file of the desktop app for each kind of computer (see .github/workflows/release.yml)
ASSETS = {"win32": "CO2-Response.exe", "darwin": "CO2-Response.dmg", "linux": "CO2-Response-Linux.tar.gz"}
#: the release file of the terminal program, and the program inside it
TERMINAL_ASSETS = {"win32": "CO2-Response-Terminal-Windows.zip", "darwin": "CO2-Response-Terminal-macOS.zip", "linux": "CO2-Response-Terminal-Linux.tar.gz"}
TERMINAL_PROGRAM = {"win32": "co2response-terminal.exe", "darwin": "co2response-terminal", "linux": "co2response-terminal"}
#: the installations that download a release and swap it in themselves
SELF_INSTALLING = ("app", "terminal")
#: what each kind of installation is called on screen
KIND_LABEL = {"app": "standalone app", "terminal": "terminal program", "pip": "installed with pip", "git": "copy of the repository"}
#: ask GitHub at most this often (s)
CHECK_EVERY_S = 24 * 3600
USER_AGENT = "CO2-Response-updater"


class UpdateError(Exception):
    """An update step failed; the message says why, in words for the operator."""


class Stream(Protocol):
    def read(self, n: int = -1) -> bytes: ...


GetJson = Callable[[str], dict]
OpenUrl = Callable[[str], Stream]


#: "terminal" in the standalone terminal program (its entry script, packaging/co2response_terminal.py, sets it)
BUILD = ""
#: the options this run was started with (``co2response.__main__.main`` keeps them), so that
#: an update installed from inside the app starts the new version the same way
launch_args: list[str] = []


def is_frozen() -> bool:
    """True in the standalone (PyInstaller) builds."""
    return bool(getattr(sys, "frozen", False))


def install_kind() -> str:
    """How this copy of CO2-Response was installed: "app", "terminal", "git" or "pip" (see the top of this file)."""
    if is_frozen():
        return "terminal" if BUILD == "terminal" else "app"
    return "git" if (Path(__file__).resolve().parents[1] / ".git").exists() else "pip"


def _plat(platform: str) -> str:
    return "linux" if platform.startswith("linux") else platform


def updates_dir(kind: str = "app") -> Path:
    """Where an installation of this kind keeps its downloads and what it last found. Each
    kind has its own, so the desktop app and the terminal program on one computer never
    install each other's file."""
    return data_dir() / {"app": "updates", "terminal": "updates-terminal"}.get(kind, "updates-source")


# ------------------------------------------------------------------ versions and releases


def parse_version(text: str) -> tuple[int, ...] | None:
    """``"v0.7.1"`` -> ``(0, 7, 1)``; None when it is not a plain dotted number."""
    m = re.fullmatch(r"v?(\d+(?:\.\d+){0,3})", text.strip())
    return tuple(int(x) for x in m.group(1).split(".")) if m else None


def is_newer(latest: str, current: str) -> bool:
    a, b = parse_version(latest), parse_version(current)
    if a is None or b is None:
        return False
    n = max(len(a), len(b))
    return a + (0,) * (n - len(a)) > b + (0,) * (n - len(b))


@dataclass
class ReleaseInfo:
    tag: str
    asset: str
    url: str
    size: int = 0
    #: lower-case hex SHA-256 as GitHub lists it for the asset ("" if it does not)
    sha256: str = ""


def release_from_json(data: dict, platform: str = sys.platform, kind: str = "app") -> ReleaseInfo | None:
    """The file for ``platform`` in a GitHub release (the API's JSON); None for a draft or
    pre-release, or one that has no file for this kind of computer. For a pip or git
    install, which builds nothing from the release, only the tag (``asset`` is empty)."""
    if not isinstance(data, dict) or data.get("draft") or data.get("prerelease"):
        return None
    if kind not in SELF_INSTALLING:
        tag = data.get("tag_name")
        return ReleaseInfo(tag, "", "") if isinstance(tag, str) and tag else None
    want = (TERMINAL_ASSETS if kind == "terminal" else ASSETS).get(_plat(platform))
    for a in data.get("assets") or []:
        if isinstance(a, dict) and a.get("name") == want and isinstance(a.get("browser_download_url"), str):
            digest = a.get("digest") if isinstance(a.get("digest"), str) else ""
            sha = digest.split(":", 1)[1].lower() if digest.lower().startswith("sha256:") else ""
            size = a.get("size") if isinstance(a.get("size"), int) else 0
            return ReleaseInfo(str(data.get("tag_name", "")), want, a["browser_download_url"], size, sha)
    return None


def _ssl_context():
    import ssl

    try:
        import certifi

        return ssl.create_default_context(cafile=certifi.where())
    except ImportError:
        return ssl.create_default_context()


def default_get_json(url: str) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=15, context=_ssl_context()) as r:
        return json.loads(r.read().decode("utf-8"))


def default_open_url(url: str) -> Stream:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/octet-stream"})
    return urllib.request.urlopen(req, timeout=30, context=_ssl_context())


# ------------------------------------------------------------------ state


def _read_state(folder: Path) -> dict:
    try:
        v = json.loads((folder / "state.json").read_text(encoding="utf-8"))
        return v if isinstance(v, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_state(folder: Path, state: dict) -> None:
    try:
        folder.mkdir(parents=True, exist_ok=True)
        tmp = folder / "state.json.tmp"
        tmp.write_text(json.dumps(state, indent=2), encoding="utf-8")
        os.replace(tmp, folder / "state.json")
    except OSError:
        pass  # the update then simply runs again at the next check


def read_state(folder: Path | None = None, kind: str = "app") -> dict:
    """What the updater last did: ``last_check``, ``latest``, ``staged``, ``last_update``, ``last_error``."""
    return _read_state(folder or updates_dir(kind))


def staged_update(folder: Path | None = None, kind: str = "app") -> dict | None:
    """The downloaded update waiting to be installed ({tag, file, sha256}), if its file is there."""
    folder = folder or updates_dir(kind)
    s = _read_state(folder).get("staged")
    return s if isinstance(s, dict) and Path(str(s.get("file", ""))).is_file() else None


def available_update(kind: str = "app", current: str = __version__, folder: Path | None = None) -> str | None:
    """The tag of a newer version that the last check found (or downloaded), or None.
    Reads only what is on disk: it never asks GitHub."""
    state = _read_state(folder or updates_dir(kind))
    staged = staged_update(folder, kind)
    found = [t for t in (state.get("latest"), (staged or {}).get("tag")) if isinstance(t, str) and is_newer(t, current)]
    return max(found, key=lambda t: parse_version(t) or ()) if found else None


# ------------------------------------------------------------------ check and download


def download(info: ReleaseInfo, dest: Path, open_url: OpenUrl = default_open_url, progress: Callable[[int, int], None] | None = None) -> Path:
    """Download the release file to ``dest`` and check it (size, and SHA-256 when GitHub
    lists one). Raises UpdateError, leaving nothing at ``dest``, if it is not what was listed."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")
    h = hashlib.sha256()
    done = 0
    try:
        with open_url(info.url) as src, open(part, "wb") as out:  # type: ignore[attr-defined]
            while chunk := src.read(1 << 20):
                out.write(chunk)
                h.update(chunk)
                done += len(chunk)
                if progress:
                    progress(done, info.size)
        if info.size and done != info.size:
            raise UpdateError(f"The download is {done} bytes, not the {info.size} the release lists.")
        if info.sha256 and h.hexdigest() != info.sha256:
            raise UpdateError("The download does not match the checksum the release lists, so it was not used.")
        os.replace(part, dest)
    except UpdateError:
        part.unlink(missing_ok=True)
        raise
    except OSError as e:
        part.unlink(missing_ok=True)
        raise UpdateError(f"Could not download the update: {e}") from e
    return dest


def check_and_stage(
    current: str = __version__,
    *,
    kind: str = "app",
    folder: Path | None = None,
    force: bool = False,
    platform: str = sys.platform,
    executable: str | None = None,
    get_json: GetJson = default_get_json,
    open_url: OpenUrl = default_open_url,
    now: Callable[[], float] = time.time,
    progress: Callable[[int, int], None] | None = None,
) -> str:
    """Look for a newer release and, if there is one, download it ready to install (the
    standalone builds; a pip or git install only notes that it is there).

    Returns one line saying what happened (never raises: no internet is an ordinary
    outcome in a lab). Asks GitHub at most once a day unless ``force``."""
    folder = folder or updates_dir(kind)
    state = _read_state(folder)
    staged = staged_update(folder)
    if staged and not is_newer(str(staged.get("tag", "")), current):
        Path(str(staged["file"])).unlink(missing_ok=True)  # already installed or older: drop it
        state.pop("staged", None)
        staged = None
    if not force and now() - float(state.get("last_check") or 0) < CHECK_EVERY_S:
        return f"Update {staged['tag']} is downloaded and installs the next time the app starts." if staged else ""
    try:
        info = release_from_json(get_json(API_LATEST), platform, kind)
    except Exception as e:  # noqa: BLE001  (offline, rate limited, bad JSON: all just "could not check")
        state["last_error"] = f"Could not check for updates: {e}"
        _write_state(folder, state)
        return state["last_error"]
    state["last_check"] = now()
    state.pop("last_error", None)
    if info is None or not is_newer(info.tag, current):
        state.pop("latest", None)
        _write_state(folder, state)
        return f"{APP_NAME} {current} is up to date." if force else ""
    state["latest"] = info.tag
    if kind not in SELF_INSTALLING:
        _write_state(folder, state)
        return f"{APP_NAME} {info.tag} is available (this is {current})."
    problem = update_problem(kind, platform, executable)
    if problem:  # it could not be installed here: say what to do, and download nothing
        state["last_error"] = f"{APP_NAME} {info.tag} is out, but this copy cannot update itself. {problem}"
        _write_state(folder, state)
        return state["last_error"]
    if staged and staged.get("tag") == info.tag:
        _write_state(folder, state)
        return f"Update {info.tag} is downloaded and installs the next time the app starts."
    try:
        dest = folder / info.tag / info.asset
        download(info, dest, open_url, progress)
    except UpdateError as e:
        state["last_error"] = f"Update {info.tag} was not installed: {e}"
        _write_state(folder, state)
        return state["last_error"]
    if staged and staged.get("file") != str(dest):
        Path(str(staged["file"])).unlink(missing_ok=True)
    state["staged"] = {"tag": info.tag, "file": str(dest), "sha256": info.sha256}
    _write_state(folder, state)
    return f"Update {info.tag} is downloaded. It installs the next time CO2-Response starts, never during a recording."


# ------------------------------------------------------------------ install


#: part of the path of an app that macOS runs "translocated" (App Translocation): an app that
#: came from the internet and was opened from the disk image, or where it was downloaded,
#: without being moved in Finder first, runs from a read-only copy of itself under
#: /private/var/folders/…/AppTranslocation/<id>/d/, where nothing can be written beside it
TRANSLOCATED = "/AppTranslocation/"

MOVE_TO_APPLICATIONS = (
    "macOS runs this copy of CO2-Response from a read-only place, because it was opened from the "
    "disk image or from where it was downloaded, so it cannot update itself. To fix it: quit "
    "CO2-Response, drag it into the Applications folder in Finder, and open it from there. "
    "Updates then install by themselves."
)


def _translocated(p: Path) -> bool:
    return TRANSLOCATED in p.as_posix()


def translocated_original(app: Path) -> Path | None:
    """Where an app that macOS runs translocated really is (asked of macOS, 10.12 and later:
    SecTranslocateCreateOriginalPathForURL), or None when that cannot be told."""
    if not _translocated(app) or sys.platform != "darwin":
        return None
    try:
        import ctypes

        cf = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
        sec = ctypes.CDLL("/System/Library/Frameworks/Security.framework/Security")
        cf.CFURLCreateFromFileSystemRepresentation.restype = ctypes.c_void_p
        cf.CFURLCreateFromFileSystemRepresentation.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_long, ctypes.c_bool]
        cf.CFURLGetFileSystemRepresentation.restype = ctypes.c_bool
        cf.CFURLGetFileSystemRepresentation.argtypes = [ctypes.c_void_p, ctypes.c_bool, ctypes.c_char_p, ctypes.c_long]
        cf.CFRelease.argtypes = [ctypes.c_void_p]
        sec.SecTranslocateCreateOriginalPathForURL.restype = ctypes.c_void_p
        sec.SecTranslocateCreateOriginalPathForURL.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        raw = os.fsencode(app)
        url = cf.CFURLCreateFromFileSystemRepresentation(None, raw, len(raw), True)
        if not url:
            return None
        try:
            original = sec.SecTranslocateCreateOriginalPathForURL(url, None)
        finally:
            cf.CFRelease(url)
        if not original:
            return None
        try:
            buf = ctypes.create_string_buffer(4096)
            ok = cf.CFURLGetFileSystemRepresentation(original, True, buf, len(buf))
        finally:
            cf.CFRelease(original)
        return Path(os.fsdecode(buf.value)) if ok and buf.value else None
    except Exception:  # noqa: BLE001  (no such function, or anything else: then it cannot be told)
        return None


def install_target(platform: str = sys.platform, executable: str | None = None, kind: str = "app") -> Path | None:
    """What gets replaced: the .exe (Windows), the .app (macOS) or the app's folder (Linux);
    for the terminal program, its one file on every system. A Mac app that macOS runs
    translocated is replaced where it really is, when macOS says where that is."""
    exe = Path(executable or sys.executable)
    if platform == "win32" or kind == "terminal":
        return exe
    if platform == "darwin":
        app = exe.parents[2] if len(exe.parents) > 2 else None
        if app is None or app.suffix != ".app":
            return None
        if _translocated(app):
            original = translocated_original(app)
            if original is not None and original.suffix == ".app" and original.is_dir():
                return original
        return app
    return exe.parent


def _can_write(folder: Path) -> bool:
    return os.access(folder, os.W_OK)


def install_problem(target: Path | None, platform: str = sys.platform) -> str | None:
    """Why an update could not be put in place at ``target``, in words that say what to do,
    or None when it can be (or ``target`` is not known: that is reported on its own)."""
    if target is None:
        return None
    on_mac_image = platform == "darwin" and (_translocated(target) or target.as_posix().startswith("/Volumes/"))
    if not _translocated(target) and _can_write(target.parent):
        return None
    if on_mac_image:
        return MOVE_TO_APPLICATIONS
    return (
        f"This user cannot change the folder {target.parent}, so updates cannot be installed there. "
        f"Move {target.name} to a folder you can change (your Desktop or Documents folder, for example) and open it from there."
    )


def update_problem(kind: str = "app", platform: str = sys.platform, executable: str | None = None) -> str | None:
    """Why this standalone build cannot update itself where it is (``install_problem``), or
    None. Only for the real standalone builds, or a given ``executable`` (the tests)."""
    if kind not in SELF_INSTALLING or (executable is None and not is_frozen()):
        return None
    return install_problem(install_target(platform, executable, kind), platform)


def launch_path(target: Path, platform: str = sys.platform, kind: str = "app") -> Path:
    """The program to start inside ``target``."""
    if platform == "win32" or kind == "terminal":
        return target
    if platform == "darwin":
        return target / "Contents" / "MacOS" / "CO2-Response"
    return target / "CO2-Response"


def _backup_of(target: Path) -> Path:
    return target.with_name(target.name + ".old")


def _remove(p: Path) -> None:
    if p.is_dir() and not p.is_symlink():
        shutil.rmtree(p, ignore_errors=True)
    else:
        p.unlink(missing_ok=True)


def _swap_in(target: Path, new: Path) -> Path:
    """Put ``new`` where ``target`` is, keeping the old one as ``<name>.old``. ``new`` must
    be beside ``target`` (the same disk) so that each step is a rename. On any failure the
    old one is put back. Returns the backup's path. A running program can be renamed on
    every system (not deleted on Windows), which is why it is renamed away, not overwritten."""
    backup = _backup_of(target)
    _remove(backup)
    os.replace(target, backup)
    try:
        os.replace(new, target)
    except OSError:
        os.replace(backup, target)
        raise
    return backup


def _safe_extract(tar_path: Path, into: Path) -> None:
    """Unpack the Linux app, refusing anything that could land or point outside ``into``.

    Links are kept when they stay inside the app: PyInstaller's Linux build links its Qt and
    Pillow libraries within the folder. An absolute link, one that leads outside, and a device
    are refused. (The release packs the app with no links at all, so that the updaters of
    0.9.0 and earlier, which refused every link, can install it too.)"""
    with tarfile.open(tar_path, "r:gz") as tar:
        root = into.resolve()

        def inside(p: Path) -> bool:
            return p == root or root in p.parents

        for m in tar.getmembers():
            dest = (into / m.name).resolve()
            bad = not inside(dest) or m.isdev()
            if m.issym():
                bad = bad or os.path.isabs(m.linkname) or not inside((dest.parent / m.linkname).resolve())
            elif m.islnk():
                bad = bad or os.path.isabs(m.linkname) or not inside((into / m.linkname).resolve())
            if bad:
                raise UpdateError(f"The update file holds an unsafe entry ({m.name}), so it was not used.")
        if hasattr(tarfile, "data_filter"):
            tar.extractall(into, filter="data")  # noqa: S202  (every member was checked above, too)
        else:
            tar.extractall(into)  # noqa: S202


def _install_windows(target: Path, staged: Path) -> Path:
    new = target.with_name(target.name + ".new")
    _remove(new)
    shutil.copy2(staged, new)
    return _swap_in(target, new)


def _install_linux(target: Path, staged: Path) -> Path:
    work = target.with_name(target.name + ".new")
    _remove(work)
    work.mkdir(parents=True)
    try:
        _safe_extract(staged, work)
        new = work / target.name
        exe = new / "CO2-Response"
        if not exe.is_file():
            raise UpdateError("The update file does not hold the app (no CO2-Response program in it).")
        exe.chmod(exe.stat().st_mode | 0o111)
        final = target.with_name(target.name + ".next")
        _remove(final)
        os.replace(new, final)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    return _swap_in(target, final)


def _extract_program(archive: Path, program: str, dest: Path) -> None:
    """Copy the terminal program out of its release file (a .zip, or a .tar.gz on Linux) to
    ``dest``. Only a plain file with that name is taken; anything else in the archive (the
    resource-fork copies macOS adds under __MACOSX/) is left alone."""
    if zipfile.is_zipfile(archive):
        with zipfile.ZipFile(archive) as z:
            for info in z.infolist():
                parts = info.filename.replace("\\", "/").split("/")
                if parts[-1] == program and "__MACOSX" not in parts and not info.is_dir():
                    with z.open(info) as src, open(dest, "wb") as out:
                        shutil.copyfileobj(src, out)
                    return
    else:
        with tarfile.open(archive, "r:gz") as tar:
            for m in tar.getmembers():
                if m.isfile() and Path(m.name).name == program:
                    src = tar.extractfile(m)
                    if src is not None:
                        with src, open(dest, "wb") as out:
                            shutil.copyfileobj(src, out)
                        return
    raise UpdateError(f"The update file does not hold the terminal program ({program}).")


def _install_terminal(target: Path, staged: Path, platform: str) -> Path:
    new = target.with_name(target.name + ".new")
    _remove(new)
    try:
        _extract_program(staged, TERMINAL_PROGRAM.get(_plat(platform), "co2response-terminal"), new)
        if new.stat().st_size == 0:
            raise UpdateError("The terminal program in the update file is empty.")
        new.chmod(new.stat().st_mode | 0o755)
    except BaseException:
        _remove(new)
        raise
    return _swap_in(target, new)


def _install_mac(target: Path, staged: Path, run: Callable = subprocess.run) -> Path:
    mount = Path(tempfile.mkdtemp(prefix="co2r-update-"))
    new = target.with_name(target.name + ".new")
    _remove(new)
    attached = False
    try:
        run(["hdiutil", "attach", str(staged), "-nobrowse", "-readonly", "-quiet", "-mountpoint", str(mount)], check=True)
        attached = True
        app = mount / "CO2-Response.app"
        if not app.is_dir():
            raise UpdateError("The update file does not hold CO2-Response.app.")
        run(["ditto", str(app), str(new)], check=True)
    except (OSError, subprocess.CalledProcessError) as e:
        _remove(new)
        raise UpdateError(f"Could not open the update: {e}") from e
    finally:
        if attached:
            run(["hdiutil", "detach", str(mount), "-quiet"], check=False)
        shutil.rmtree(mount, ignore_errors=True)
    return _swap_in(target, new)


def install_staged(
    *,
    kind: str = "app",
    folder: Path | None = None,
    platform: str = sys.platform,
    executable: str | None = None,
    current: str = __version__,
    run: Callable = subprocess.run,
) -> str | None:
    """Install the downloaded update, if there is one and it is newer. Returns its tag, or
    None when nothing was installed (nothing staged, or it failed: the previous version is
    untouched and the reason is kept in the state file). Never raises."""
    folder = folder or updates_dir(kind)
    staged = staged_update(folder)
    if staged is None or not is_newer(str(staged.get("tag", "")), current):
        return None
    target = install_target(platform, executable, kind)
    state = _read_state(folder)
    problem = install_problem(target, platform)
    if problem:
        state["last_error"] = f"Update {staged.get('tag')} could not be installed. {problem} {current} stays."
        _write_state(folder, state)
        return None
    try:
        if target is None or not target.exists():
            raise UpdateError("Could not tell where this app is installed.")
        path = Path(str(staged["file"]))
        if kind == "terminal":
            backup = _install_terminal(target, path, platform)
        elif platform == "win32":
            backup = _install_windows(target, path)
        elif platform == "darwin":
            backup = _install_mac(target, path, run)
        else:
            backup = _install_linux(target, path)
    except (UpdateError, OSError, tarfile.TarError, zipfile.BadZipFile, shutil.Error) as e:
        state["last_error"] = f"Update {staged.get('tag')} could not be installed ({e}); {current} stays."
        _write_state(folder, state)
        return None
    Path(str(staged["file"])).unlink(missing_ok=True)
    state.pop("staged", None)
    state.pop("latest", None)
    state.pop("last_error", None)
    state["last_update"] = {"from": current, "to": staged["tag"], "at": time.time(), "backup": str(backup)}
    _write_state(folder, state)
    return str(staged["tag"])


def update_now(
    current: str = __version__,
    *,
    kind: str = "app",
    folder: Path | None = None,
    platform: str = sys.platform,
    executable: str | None = None,
    get_json: GetJson = default_get_json,
    open_url: OpenUrl = default_open_url,
    run: Callable = subprocess.run,
    progress: Callable[[int, int], None] | None = None,
    installing: Callable[[], None] | None = None,
) -> str:
    """When the app closes: check for a newer release now (not once a day), download it and
    install it, so the next start runs it. ``progress(done, total)`` is called while it
    downloads and may raise UpdateError to cancel. Returns one line saying what happened
    (empty when it was up to date); never raises, and an update that fails leaves this
    version in place. ``installing()`` is called just before files are swapped: from then
    on the caller must let it finish."""
    folder = folder or updates_dir(kind)
    msg = check_and_stage(current, kind=kind, folder=folder, force=True, platform=platform, executable=executable, get_json=get_json, open_url=open_url, progress=progress)
    if installing is not None and staged_update(folder) is not None:
        installing()
    tag = install_staged(kind=kind, folder=folder, platform=platform, executable=executable, current=current, run=run)
    if tag:
        return f"Updated to {tag}. It runs the next time {APP_NAME} starts; the previous version is kept beside it (.old)."
    err = _read_state(folder).get("last_error")
    if err:
        return str(err)
    return "" if msg.endswith("is up to date.") else msg


def update_source(kind: str, *, run: Callable[[list[str]], int] = subprocess.call, say: Callable[[str], None] = print) -> tuple[int, str]:
    """A pip or git install: bring it up to the latest version. A copy of the repository is
    ``git pull``ed; a pip install (or the install script's) is reinstalled from GitHub, with
    the desktop window if it is installed now. ``run`` runs one command and returns its exit
    code; ``say`` is told what is happening. Returns (exit code, one line saying what happened)."""
    root = Path(__file__).resolve().parents[1]
    if kind == "git":
        say(f"Updating the copy of the repository in {root} (git pull) …")
        code = run(["git", "-C", str(root), "pull", "--ff-only"])
        return (code, "Updated (git pull). If the requirements changed, run:  pip install -r requirements.txt") if code == 0 else (code, "git pull did not finish.")
    try:
        import PySide6  # noqa: F401

        extra = "[desktop]"
    except ImportError:
        extra = ""
    spec = f"co2response{extra} @ git+{REPO_URL}"
    say(f"Updating {APP_NAME} {__version__} from GitHub …")
    # quiet: pip says nothing unless something goes wrong
    pip = [sys.executable, "-m", "pip", "install", "--quiet", "--disable-pip-version-check", "--upgrade"]
    # the package itself always (same version number or not), then whatever it now needs
    code = run([*pip, "--force-reinstall", "--no-deps", spec])
    if code == 0:
        code = run([*pip, spec])
    if code != 0:
        return code, "The update did not finish (pip failed)."
    try:
        new = subprocess.run([sys.executable, "-c", "import co2response; print(co2response.__version__)"], capture_output=True, text=True, timeout=60).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        new = ""
    return 0, f"Updated: {APP_NAME} {new}." if new else "Updated."


def restart_command(kind: str, args: list[str], *, platform: str = sys.platform, executable: str | None = None) -> list[str] | None:
    """The command that starts this installation again with ``args``: the program that was
    just installed for the standalone builds, Python for a pip or git install."""
    if kind in SELF_INSTALLING:
        target = install_target(platform, executable, kind)
        return [str(launch_path(target, platform, kind)), *args] if target is not None else None
    return [executable or sys.executable, "-m", "co2response", *args]


def restart(cmd: list[str], platform: str = sys.platform, console: bool = False) -> int:
    """Start ``cmd`` in place of this program. On Windows a program cannot be replaced while
    it runs: a window app starts the new one and ends; a terminal app (``console``) runs it
    in the same terminal and waits for it, so the two never share the keyboard."""
    if platform == "win32":
        if console:
            return subprocess.call(cmd)  # noqa: S603
        subprocess.Popen(cmd)  # noqa: S603
        return 0
    os.execv(cmd[0], cmd)  # does not return
    return 0


def relaunch(target: Path, args: list[str], platform: str = sys.platform, kind: str = "app") -> int:
    """Start the app that was just installed with the same arguments, and end this one."""
    return restart([str(launch_path(target, platform, kind)), *args], platform, console=kind == "terminal" or "--tui" in args)


# ------------------------------------------------------------------ in the running app


def enabled_by_environment() -> bool:
    """CO2R_NO_UPDATE=1 turns self-update off (for a computer that must never change)."""
    return not os.environ.get("CO2R_NO_UPDATE")


class BackgroundUpdater:
    """Checks for an update on a background thread and passes what it found, in words, to
    the window through ``messages`` (a thread-safe queue the window polls)."""

    def __init__(self) -> None:
        self.messages: queue.SimpleQueue[str] = queue.SimpleQueue()
        self._thread: threading.Thread | None = None

    def start(self, force: bool = False, **kwargs) -> bool:
        if self._thread is not None and self._thread.is_alive():
            return False

        def work() -> None:
            msg = check_and_stage(force=force, **kwargs)
            if msg:
                self.messages.put(msg)

        self._thread = threading.Thread(target=work, name="update check", daemon=True)
        self._thread.start()
        return True


background = BackgroundUpdater()


class UpdateJob:
    """The "Update now" of the app, in two halves around closing it.

    ``prepare`` (on a background thread, while the monitor still runs): ask GitHub for the
    latest release and, for the standalone builds, download and check it. Nothing changes
    on disk but the download. ``install`` (after the monitor has closed, so never during a
    recording): swap the download into place, or run pip / git pull. Then ``restart_command``
    starts the new version with the same options. Both halves never raise: what happened is
    in ``message``, and ``ready`` / ``installed`` say how far it got.

    ``done`` and ``total`` follow the download for a progress bar; ``cancel()`` stops it
    before anything is installed."""

    def __init__(self, kind: str | None = None, current: str = __version__, **kwargs) -> None:
        self.kind = kind or install_kind()
        self.current = current
        self.kwargs = kwargs  # folder, platform, executable, get_json, open_url, run (tests)
        self.tag: str | None = None
        self.message = ""
        self.ready = False
        self.installed = False
        self.done = 0
        self.total = 0
        self._cancel = False

    def cancel(self) -> None:
        self._cancel = True

    def _progress(self, done: int, total: int) -> None:
        self.done, self.total = done, total
        if self._cancel:
            raise UpdateError("cancelled")

    def prepare(self) -> bool:
        """Find (and download) the newer version. True when there is one ready to install."""
        k = {key: v for key, v in self.kwargs.items() if key in ("folder", "platform", "executable", "get_json", "open_url")}
        self.message = check_and_stage(self.current, kind=self.kind, force=True, progress=self._progress, **k)
        folder = self.kwargs.get("folder")
        if self.kind in SELF_INSTALLING:
            staged = staged_update(folder, self.kind)
            self.tag = str(staged["tag"]) if staged and is_newer(str(staged.get("tag", "")), self.current) else None
            problem = update_problem(self.kind, k.get("platform", sys.platform), k.get("executable"))
            if self.tag and problem:  # downloaded before, but it could not be installed here
                self.tag, self.message = None, f"{APP_NAME} {self.tag} is downloaded, but this copy cannot update itself. {problem}"
        else:  # pip or git: only when GitHub answered now (installing needs it too)
            self.tag = None if read_state(folder, self.kind).get("last_error") else available_update(self.kind, self.current, folder)
        self.ready = self.tag is not None
        return self.ready

    def install(self, say: Callable[[str], None] | None = None) -> bool:
        """Put the new version in place (call only once the monitor has closed)."""
        say = say or (lambda _m: None)
        if self.kind in SELF_INSTALLING:
            k = {key: v for key, v in self.kwargs.items() if key in ("folder", "platform", "executable", "run")}
            tag = install_staged(kind=self.kind, current=self.current, **k)
            self.installed = tag is not None
            self.message = (
                f"Updated to {tag}; the previous version is kept beside it (.old)."
                if tag
                else str(read_state(self.kwargs.get("folder"), self.kind).get("last_error") or "The update could not be installed.")
            )
            return self.installed
        lines: list[str] = []
        runner = self.kwargs.get("run") or _quiet_runner(lines)
        code, msg = update_source(self.kind, run=runner, say=say)
        self.installed = code == 0
        if self.installed:
            state = read_state(self.kwargs.get("folder"), self.kind)
            state.pop("latest", None)
            _write_state(self.kwargs.get("folder") or updates_dir(self.kind), state)
        self.message = msg if self.installed or not lines else f"{msg} {lines[-1]}"
        return self.installed


def _quiet_runner(lines: list[str]) -> Callable[[list[str]], int]:
    """Runs a command with its output kept (for the window, which has no terminal); the last
    line of an error is added to ``lines``."""

    def run(cmd: list[str]) -> int:
        try:
            p = subprocess.run(cmd, capture_output=True, text=True, timeout=900)  # noqa: S603
        except (OSError, subprocess.SubprocessError) as e:
            lines.append(str(e))
            return 1
        if p.returncode != 0:
            tail = [ln for ln in (p.stderr or p.stdout or "").splitlines() if ln.strip()]
            if tail:
                lines.append(tail[-1].strip())
        return p.returncode

    return run
