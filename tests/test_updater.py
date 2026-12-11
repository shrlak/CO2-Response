"""Self-update of the standalone app: check, download, verify, install, roll back.

No network and no real Windows or Mac: releases are fake JSON, downloads are bytes, the
disk image is a fake ``hdiutil``/``ditto``, and the swaps happen on real files in a
temporary folder.
"""

import hashlib
import io
import os
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest

from co2response import updater
from co2response.updater import ReleaseInfo, UpdateError


def release(tag="v0.8.0", asset="CO2-Response-Linux.tar.gz", payload=b"x", digest=True, **extra):
    a = {"name": asset, "browser_download_url": f"https://example.invalid/{tag}/{asset}", "size": len(payload)}
    if digest:
        a["digest"] = "sha256:" + hashlib.sha256(payload).hexdigest()
    return {"tag_name": tag, "assets": [a, {"name": "other.zip", "browser_download_url": "https://example.invalid/o"}], **extra}


class Net:
    """A fake GitHub: the release list, and the bytes of each download."""

    def __init__(self, rel, payload=b"x"):
        self.rel, self.payload, self.calls = rel, payload, []

    def get_json(self, url):
        self.calls.append(url)
        if isinstance(self.rel, Exception):
            raise self.rel
        return self.rel

    def open_url(self, url):
        self.calls.append(url)
        return io.BytesIO(self.payload)


def tarball(files: dict[str, bytes], extra=None) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as t:
        for name, data in files.items():
            ti = tarfile.TarInfo(name)
            ti.size = len(data)
            ti.mode = 0o644
            t.addfile(ti, io.BytesIO(data))
        if extra:
            extra(t)
    return buf.getvalue()


# ------------------------------------------------------------------ versions and releases


def test_versions():
    assert updater.parse_version("v0.7.1") == (0, 7, 1) and updater.parse_version("0.7") == (0, 7)
    assert updater.parse_version("nightly") is None and updater.parse_version("v1.2.3-beta") is None
    assert updater.is_newer("v0.8.0", "0.7.0") and updater.is_newer("0.7.1", "0.7.0") and updater.is_newer("v1.0", "0.9.9")
    assert not updater.is_newer("v0.7.0", "0.7.0") and not updater.is_newer("v0.6.9", "0.7.0") and not updater.is_newer("v0.7", "0.7.0")
    assert not updater.is_newer("latest", "0.7.0")  # not a version: never an update


def test_the_right_file_for_each_computer_and_the_checksum():
    payload = b"hello"
    for plat, name in (("win32", "CO2-Response.exe"), ("darwin", "CO2-Response.dmg"), ("linux", "CO2-Response-Linux.tar.gz")):
        info = updater.release_from_json(release(asset=name, payload=payload), plat)
        assert info and info.asset == name and info.tag == "v0.8.0" and info.size == 5
        assert info.sha256 == hashlib.sha256(payload).hexdigest()
    assert updater.release_from_json(release(asset="CO2-Response.exe"), "linux") is None  # no file for this computer
    assert updater.release_from_json(release(draft=True), "linux") is None and updater.release_from_json(release(prerelease=True), "linux") is None
    assert updater.release_from_json(release(digest=False), "linux").sha256 == ""
    assert updater.release_from_json({"nonsense": 1}, "linux") is None and updater.release_from_json([], "linux") is None


# ------------------------------------------------------------------ check and download


def test_a_newer_release_is_downloaded_checked_and_staged(tmp_path):
    payload = tarball({"CO2-Response/CO2-Response": b"new"})
    net = Net(release(payload=payload), payload)
    msg = updater.check_and_stage("0.7.0", folder=tmp_path, platform="linux", get_json=net.get_json, open_url=net.open_url)
    assert "v0.8.0 is downloaded" in msg and "never during a recording" in msg
    staged = updater.staged_update(tmp_path)
    assert staged and staged["tag"] == "v0.8.0" and Path(staged["file"]).read_bytes() == payload
    assert not list(tmp_path.rglob("*.part"))


def test_nothing_newer_means_no_download_and_a_day_between_checks(tmp_path):
    net = Net(release(tag="v0.7.0"))
    assert updater.check_and_stage("0.7.0", folder=tmp_path, platform="linux", get_json=net.get_json, open_url=net.open_url) == ""
    assert net.calls == [updater.API_LATEST] and updater.staged_update(tmp_path) is None
    clock = [updater.read_state(tmp_path)["last_check"]]
    updater.check_and_stage("0.7.0", folder=tmp_path, platform="linux", get_json=net.get_json, open_url=net.open_url, now=lambda: clock[0] + 3600)
    assert len(net.calls) == 1  # within a day: GitHub is not asked again
    updater.check_and_stage("0.7.0", folder=tmp_path, platform="linux", get_json=net.get_json, open_url=net.open_url, now=lambda: clock[0] + 90000)
    assert len(net.calls) == 2
    assert "up to date" in updater.check_and_stage("0.7.0", folder=tmp_path, force=True, platform="linux", get_json=net.get_json, open_url=net.open_url)


@pytest.mark.parametrize("tamper", ["bytes", "size"])
def test_a_download_that_is_not_what_was_listed_is_refused(tmp_path, tamper):
    payload = b"the real file"
    rel = release(payload=payload)
    bad = b"a different file" if tamper == "bytes" else payload + b"!"
    if tamper == "bytes":
        bad = bad[: len(payload)].ljust(len(payload), b"?")  # same size, wrong content: only the checksum catches it
    net = Net(rel, bad)
    msg = updater.check_and_stage("0.7.0", folder=tmp_path, platform="linux", get_json=net.get_json, open_url=net.open_url)
    assert "was not installed" in msg and updater.staged_update(tmp_path) is None
    assert not [p for p in tmp_path.rglob("*") if p.is_file() and p.name != "state.json"]  # nothing left behind
    assert "Update v0.8.0 was not installed" in updater.read_state(tmp_path)["last_error"]


def test_offline_is_an_ordinary_outcome(tmp_path):
    net = Net(OSError("no route to host"))
    msg = updater.check_and_stage("0.7.0", folder=tmp_path, platform="linux", get_json=net.get_json, open_url=net.open_url)
    assert msg.startswith("Could not check for updates") and updater.staged_update(tmp_path) is None


def test_a_staged_update_that_is_no_longer_newer_is_dropped(tmp_path):
    payload = b"x"
    net = Net(release(payload=payload), payload)
    updater.check_and_stage("0.7.0", folder=tmp_path, platform="linux", get_json=net.get_json, open_url=net.open_url)
    f = Path(updater.staged_update(tmp_path)["file"])
    assert f.exists()
    net2 = Net(release(tag="v0.8.0"))
    updater.check_and_stage("0.8.0", folder=tmp_path, force=True, platform="linux", get_json=net2.get_json, open_url=net2.open_url)  # now running 0.8.0
    assert not f.exists() and updater.staged_update(tmp_path) is None


# ------------------------------------------------------------------ install


def stage(tmp_path, tag, data: bytes, name="payload.bin") -> Path:
    f = tmp_path / "updates" / tag / name
    f.parent.mkdir(parents=True)
    f.write_bytes(data)
    updater._write_state(tmp_path / "updates", {"staged": {"tag": tag, "file": str(f), "sha256": ""}})
    return f


def test_windows_swaps_the_one_file_and_keeps_the_old_one(tmp_path):
    exe = tmp_path / "app" / "CO2-Response.exe"
    exe.parent.mkdir()
    exe.write_bytes(b"old")
    stage(tmp_path, "v0.8.0", b"new")
    tag = updater.install_staged(folder=tmp_path / "updates", platform="win32", executable=str(exe), current="0.7.0")
    assert tag == "v0.8.0" and exe.read_bytes() == b"new" and (exe.parent / "CO2-Response.exe.old").read_bytes() == b"old"
    st = updater.read_state(tmp_path / "updates")
    assert "staged" not in st and st["last_update"]["from"] == "0.7.0" and st["last_update"]["to"] == "v0.8.0"
    assert not (exe.parent / "CO2-Response.exe.new").exists()
    # the next update replaces the backup of the one before
    stage(tmp_path, "v0.9.0", b"newer")
    assert updater.install_staged(folder=tmp_path / "updates", platform="win32", executable=str(exe), current="0.8.0") == "v0.9.0"
    assert exe.read_bytes() == b"newer" and (exe.parent / "CO2-Response.exe.old").read_bytes() == b"new"


def test_a_failed_swap_puts_the_old_version_back(tmp_path, monkeypatch):
    exe = tmp_path / "CO2-Response.exe"
    exe.write_bytes(b"old")
    stage(tmp_path, "v0.8.0", b"new")
    real = os.replace
    calls = []

    def flaky(a, b):
        calls.append((a, b))
        if str(a).endswith(".new"):  # the move of the new file into place fails (the restore after it must work)
            raise PermissionError("locked")
        return real(a, b)

    monkeypatch.setattr(os, "replace", flaky)
    assert updater.install_staged(folder=tmp_path / "updates", platform="win32", executable=str(exe), current="0.7.0") is None
    monkeypatch.setattr(os, "replace", real)
    assert exe.read_bytes() == b"old"  # still the old version
    st = updater.read_state(tmp_path / "updates")
    assert "could not be installed" in st["last_error"] and "0.7.0 stays" in st["last_error"] and "staged" in st  # tried again next start


def test_linux_swaps_the_folder(tmp_path):
    app = tmp_path / "opt" / "CO2-Response"
    app.mkdir(parents=True)
    (app / "CO2-Response").write_bytes(b"old program")
    (app / "lib.so").write_bytes(b"old lib")
    data = tarball({"CO2-Response/CO2-Response": b"new program", "CO2-Response/lib.so": b"new lib", "CO2-Response/data/x.txt": b"x"})
    stage(tmp_path, "v0.8.0", data, "CO2-Response-Linux.tar.gz")
    tag = updater.install_staged(folder=tmp_path / "updates", platform="linux", executable=str(app / "CO2-Response"), current="0.7.0")
    assert tag == "v0.8.0"
    assert (app / "CO2-Response").read_bytes() == b"new program" and (app / "data" / "x.txt").read_bytes() == b"x"
    assert os.access(app / "CO2-Response", os.X_OK)
    old = tmp_path / "opt" / "CO2-Response.old"
    assert (old / "CO2-Response").read_bytes() == b"old program" and (old / "lib.so").read_bytes() == b"old lib"
    assert sorted(p.name for p in (tmp_path / "opt").iterdir()) == ["CO2-Response", "CO2-Response.old"]  # no work folders left


def link_adder(name, target, kind=tarfile.SYMTYPE):
    def add(t):
        ti = tarfile.TarInfo(name)
        ti.type = kind
        ti.linkname = target
        t.addfile(ti)

    return add


@pytest.mark.skipif(sys.platform == "win32", reason="the Linux app is only installed on Linux; Windows needs admin rights to make symlinks")
def test_links_inside_the_app_are_kept(tmp_path):
    # PyInstaller's Linux build links its Qt libraries within the app folder
    app = tmp_path / "opt" / "CO2-Response"
    app.mkdir(parents=True)
    (app / "CO2-Response").write_bytes(b"old program")
    files = {"CO2-Response/CO2-Response": b"new program", "CO2-Response/_internal/PySide6/Qt/lib/libQt6Core.so.6": b"qt core"}
    data = tarball(files, link_adder("CO2-Response/_internal/libQt6Core.so.6", "PySide6/Qt/lib/libQt6Core.so.6"))
    stage(tmp_path, "v0.8.0", data, "CO2-Response-Linux.tar.gz")
    assert updater.install_staged(folder=tmp_path / "updates", platform="linux", executable=str(app / "CO2-Response"), current="0.7.0") == "v0.8.0"
    lib = app / "_internal" / "libQt6Core.so.6"
    assert lib.is_symlink() and lib.read_bytes() == b"qt core"


@pytest.mark.parametrize("bad", ["traversal", "symlink", "symlink-up", "hardlink-up", "no-program"])
def test_a_bad_archive_is_refused_and_nothing_changes(tmp_path, bad):
    app = tmp_path / "opt" / "CO2-Response"
    app.mkdir(parents=True)
    (app / "CO2-Response").write_bytes(b"old program")
    if bad == "traversal":
        data = tarball({"CO2-Response/CO2-Response": b"x", "../evil.txt": b"evil"})
    elif bad == "symlink":
        data = tarball({"CO2-Response/CO2-Response": b"x"}, link_adder("CO2-Response/link", "/etc/passwd"))
    elif bad == "symlink-up":
        data = tarball({"CO2-Response/CO2-Response": b"x"}, link_adder("CO2-Response/link", "../../../etc/passwd"))
    elif bad == "hardlink-up":
        data = tarball({"CO2-Response/CO2-Response": b"x"}, link_adder("CO2-Response/link", "../evil", tarfile.LNKTYPE))
    else:
        data = tarball({"CO2-Response/readme.txt": b"x"})
    stage(tmp_path, "v0.8.0", data, "CO2-Response-Linux.tar.gz")
    assert updater.install_staged(folder=tmp_path / "updates", platform="linux", executable=str(app / "CO2-Response"), current="0.7.0") is None
    assert (app / "CO2-Response").read_bytes() == b"old program" and not (tmp_path / "opt" / "evil.txt").exists() and not (tmp_path / "evil.txt").exists()
    assert sorted(p.name for p in (tmp_path / "opt").iterdir()) == ["CO2-Response"]
    assert "last_error" in updater.read_state(tmp_path / "updates")


class FakeMac:
    """hdiutil attach makes the mount point hold CO2-Response.app; ditto copies a folder."""

    def __init__(self, fail_ditto=False, empty=False):
        self.cmds, self.fail_ditto, self.empty = [], fail_ditto, empty

    def __call__(self, cmd, check=False):
        self.cmds.append(cmd[:2])
        if cmd[0] == "hdiutil" and cmd[1] == "attach":
            mount = Path(cmd[cmd.index("-mountpoint") + 1])
            if not self.empty:
                (mount / "CO2-Response.app" / "Contents" / "MacOS").mkdir(parents=True)
                (mount / "CO2-Response.app" / "Contents" / "MacOS" / "CO2-Response").write_bytes(b"new mac program")
        elif cmd[0] == "ditto":
            if self.fail_ditto:
                raise subprocess.CalledProcessError(1, cmd)
            shutil.copytree(cmd[1], cmd[2])
        return subprocess.CompletedProcess(cmd, 0)


def mac_app(tmp_path) -> Path:
    app = tmp_path / "Applications" / "CO2-Response.app"
    (app / "Contents" / "MacOS").mkdir(parents=True)
    (app / "Contents" / "MacOS" / "CO2-Response").write_bytes(b"old mac program")
    return app


def test_macos_copies_the_app_out_of_the_disk_image_and_swaps_it(tmp_path):
    app = mac_app(tmp_path)
    stage(tmp_path, "v0.8.0", b"dmg bytes", "CO2-Response.dmg")
    fake = FakeMac()
    tag = updater.install_staged(folder=tmp_path / "updates", platform="darwin", executable=str(app / "Contents" / "MacOS" / "CO2-Response"), current="0.7.0", run=fake)
    assert tag == "v0.8.0" and (app / "Contents" / "MacOS" / "CO2-Response").read_bytes() == b"new mac program"
    assert (tmp_path / "Applications" / "CO2-Response.app.old" / "Contents" / "MacOS" / "CO2-Response").read_bytes() == b"old mac program"
    assert fake.cmds == [["hdiutil", "attach"], ["ditto", str(fake.cmds[1][1])], ["hdiutil", "detach"]]  # attached, copied, and always detached


@pytest.mark.parametrize("kw", [{"fail_ditto": True}, {"empty": True}], ids=str)
def test_macos_failures_detach_the_image_and_keep_the_old_app(tmp_path, kw):
    app = mac_app(tmp_path)
    stage(tmp_path, "v0.8.0", b"dmg bytes", "CO2-Response.dmg")
    fake = FakeMac(**kw)
    assert updater.install_staged(folder=tmp_path / "updates", platform="darwin", executable=str(app / "Contents" / "MacOS" / "CO2-Response"), current="0.7.0", run=fake) is None
    assert (app / "Contents" / "MacOS" / "CO2-Response").read_bytes() == b"old mac program"
    assert ["hdiutil", "detach"] in fake.cmds and not (tmp_path / "Applications" / "CO2-Response.app.new").exists()


def translocated_app(tmp_path) -> Path:
    """The read-only copy macOS runs when an app was opened from the disk image or where it was
    downloaded (App Translocation)."""
    app = tmp_path / "private" / "var" / "folders" / "cy" / "T" / "AppTranslocation" / "D0D3E1CA" / "d" / "CO2-Response.app"
    (app / "Contents" / "MacOS").mkdir(parents=True)
    (app / "Contents" / "MacOS" / "CO2-Response").write_bytes(b"old mac program")
    return app


def test_a_translocated_mac_app_says_how_to_fix_it_and_downloads_nothing(tmp_path, monkeypatch):
    # the report: "[Errno 30] Read-only file system: '/private/var/folders/…/AppTranslocation/…/d/CO2-Response.app.new'"
    app = translocated_app(tmp_path)
    exe = str(app / "Contents" / "MacOS" / "CO2-Response")
    monkeypatch.setattr(updater, "translocated_original", lambda a: None)  # macOS could not say where it really is
    net = Net(release(asset="CO2-Response.dmg", payload=b"dmg"), b"dmg")
    msg = updater.check_and_stage("0.7.0", folder=tmp_path / "updates", force=True, platform="darwin", executable=exe, get_json=net.get_json, open_url=net.open_url)
    assert msg.startswith("CO2-Response v0.8.0 is out, but this copy cannot update itself.")
    assert "drag it into the Applications folder in Finder" in msg and "Errno" not in msg
    assert net.calls == [updater.API_LATEST] and updater.staged_update(tmp_path / "updates") is None  # nothing downloaded
    assert updater.read_state(tmp_path / "updates")["latest"] == "v0.8.0"  # the header still says a newer version is out

    # an update downloaded before (as 0.11.0 did) is not tried: nothing is mounted or written
    stage(tmp_path, "v0.8.0", b"dmg bytes", "CO2-Response.dmg")
    fake = FakeMac()
    assert updater.install_staged(folder=tmp_path / "updates", platform="darwin", executable=exe, current="0.7.0", run=fake) is None
    err = updater.read_state(tmp_path / "updates")["last_error"]
    assert err.startswith("Update v0.8.0 could not be installed. macOS runs this copy") and err.endswith("0.7.0 stays.")
    assert fake.cmds == [] and not app.with_name("CO2-Response.app.new").exists()

    # Update now: not offered, and it says why (the monitor is not closed for nothing)
    job = updater.UpdateJob("app", "0.7.0", folder=tmp_path / "updates", platform="darwin", executable=exe, get_json=net.get_json, open_url=net.open_url)
    assert not job.prepare() and job.tag is None and "drag it into the Applications folder" in job.message


def test_a_translocated_mac_app_is_updated_where_it_really_is(tmp_path, monkeypatch):
    app = translocated_app(tmp_path)
    real = mac_app(tmp_path)  # where it really is, for example the Downloads folder
    monkeypatch.setattr(updater, "translocated_original", lambda a: real if a == app else None)
    exe = str(app / "Contents" / "MacOS" / "CO2-Response")
    assert updater.install_target("darwin", exe) == real and updater.update_problem("app", "darwin", exe) is None
    stage(tmp_path, "v0.8.0", b"dmg bytes", "CO2-Response.dmg")
    assert updater.install_staged(folder=tmp_path / "updates", platform="darwin", executable=exe, current="0.7.0", run=FakeMac()) == "v0.8.0"
    assert (real / "Contents" / "MacOS" / "CO2-Response").read_bytes() == b"new mac program"
    assert (app / "Contents" / "MacOS" / "CO2-Response").read_bytes() == b"old mac program"  # the read-only copy is left alone
    assert updater.restart_command("app", ["--sim"], platform="darwin", executable=exe) == [str(real / "Contents" / "MacOS" / "CO2-Response"), "--sim"]


def test_an_app_in_a_folder_this_user_cannot_change_says_so(tmp_path, monkeypatch):
    exe = tmp_path / "Program Files" / "CO2-Response.exe"
    exe.parent.mkdir()
    exe.write_bytes(b"old")
    monkeypatch.setattr(updater, "_can_write", lambda folder: folder != exe.parent)
    net = Net(release(asset="CO2-Response.exe", payload=b"new"), b"new")
    msg = updater.check_and_stage("0.7.0", folder=tmp_path / "updates", force=True, platform="win32", executable=str(exe), get_json=net.get_json, open_url=net.open_url)
    assert f"cannot change the folder {exe.parent}" in msg and "Move CO2-Response.exe to a folder you can change" in msg
    assert updater.staged_update(tmp_path / "updates") is None and exe.read_bytes() == b"old"
    # a Mac app on the disk image itself (read-only, not translocated): move it to Applications
    monkeypatch.setattr(updater, "_can_write", lambda folder: False)
    assert updater.install_problem(Path("/Volumes/CO2-Response/CO2-Response.app"), "darwin") == updater.MOVE_TO_APPLICATIONS
    # the check is only for the real standalone app (or a given program), never for a pip or git install
    assert updater.update_problem("pip", "win32", str(exe)) is None and updater.update_problem("app", "win32") is None


def test_where_a_translocated_app_really_is_needs_macos():
    # anywhere else, or for an app that is not translocated, there is nothing to ask
    assert updater.translocated_original(Path("/Applications/CO2-Response.app")) is None
    if sys.platform != "darwin":
        assert updater.translocated_original(Path("/private/var/folders/x/T/AppTranslocation/1/d/CO2-Response.app")) is None


def test_where_the_app_is_installed():
    assert updater.install_target("win32", r"C:\Apps\CO2-Response.exe") == Path(r"C:\Apps\CO2-Response.exe")
    assert updater.install_target("darwin", "/Applications/CO2-Response.app/Contents/MacOS/CO2-Response") == Path("/Applications/CO2-Response.app")
    assert updater.install_target("darwin", "/usr/bin/python3") is None  # not inside an app: nothing to replace
    assert updater.install_target("linux", "/opt/CO2-Response/CO2-Response") == Path("/opt/CO2-Response")
    assert updater.launch_path(Path("/Applications/CO2-Response.app"), "darwin") == Path("/Applications/CO2-Response.app/Contents/MacOS/CO2-Response")
    assert updater.launch_path(Path("/opt/CO2-Response"), "linux") == Path("/opt/CO2-Response/CO2-Response")


def test_nothing_is_installed_without_a_newer_staged_update(tmp_path):
    exe = tmp_path / "CO2-Response.exe"
    exe.write_bytes(b"old")
    assert updater.install_staged(folder=tmp_path / "updates", platform="win32", executable=str(exe), current="0.7.0") is None
    stage(tmp_path, "v0.7.0", b"same")
    assert updater.install_staged(folder=tmp_path / "updates", platform="win32", executable=str(exe), current="0.7.0") is None
    assert exe.read_bytes() == b"old"


# ------------------------------------------------------------------ the app


def test_download_checks_what_it_got(tmp_path):
    info = ReleaseInfo("v0.8.0", "a.bin", "https://example.invalid/a", 3, hashlib.sha256(b"abc").hexdigest())
    got = updater.download(info, tmp_path / "d" / "a.bin", lambda url: io.BytesIO(b"abc"))
    assert got.read_bytes() == b"abc"
    with pytest.raises(UpdateError, match="checksum"):
        updater.download(info, tmp_path / "e" / "a.bin", lambda url: io.BytesIO(b"abd"))
    assert not list((tmp_path / "e").iterdir())


def test_the_background_check_reports_through_a_queue(tmp_path, monkeypatch):
    payload = b"x"
    net = Net(release(payload=payload), payload)
    monkeypatch.setattr(updater, "updates_dir", lambda kind="app": tmp_path)
    bg = updater.BackgroundUpdater()
    assert bg.start(platform="linux", get_json=net.get_json, open_url=net.open_url, current="0.7.0")
    bg._thread.join(10)
    assert "v0.8.0 is downloaded" in bg.messages.get(timeout=1)


def test_a_source_install_never_updates_itself_and_the_setting_defaults_on(tmp_path, monkeypatch):
    from co2response import __main__ as m
    from co2response.settings import SettingsStore

    assert not updater.is_frozen()
    assert m.apply_pending_update([]) is None  # not the standalone app: nothing happens
    assert SettingsStore(tmp_path).load_settings().auto_update is True
    s = SettingsStore(tmp_path)
    cur = s.load_settings()
    cur.auto_update = False
    s.save_settings(cur)
    assert SettingsStore(tmp_path).load_settings().auto_update is False


def test_start_up_installs_and_relaunches_only_when_allowed(tmp_path, monkeypatch):
    from co2response import __main__ as m

    monkeypatch.setenv("CO2R_HOME", str(tmp_path))
    monkeypatch.setattr(updater, "is_frozen", lambda: True)
    exe = tmp_path / "CO2-Response.exe"
    exe.write_bytes(b"old")
    monkeypatch.setattr(updater, "install_target", lambda *a, **k: exe)
    monkeypatch.setattr(updater, "relaunch", lambda target, args, platform=None, kind="app": 42 if args == ["--sim"] else -1)
    installed = []
    monkeypatch.setattr(updater, "install_staged", lambda **k: installed.append(1) or "v0.8.0")
    assert m.apply_pending_update(["--sim"]) == 42 and installed == [1]  # installed, and the new version is started with the same arguments
    monkeypatch.setenv("CO2R_NO_UPDATE", "1")
    assert m.apply_pending_update(["--sim"]) is None and installed == [1]  # the environment turns it off
    monkeypatch.delenv("CO2R_NO_UPDATE")
    from co2response.settings import SettingsStore

    s = SettingsStore()
    cur = s.load_settings()
    cur.auto_update = False
    s.save_settings(cur)
    assert m.apply_pending_update(["--sim"]) is None and installed == [1]  # the setting turns it off
    monkeypatch.setattr(updater, "install_staged", lambda **k: None)
    cur.auto_update = True
    s.save_settings(cur)
    assert m.apply_pending_update(["--sim"]) is None  # nothing waiting (or it failed): carry on with this version


def test_update_in_the_standalone_app_downloads_and_installs_now(tmp_path, monkeypatch, capsys):
    from co2response import __main__ as m

    monkeypatch.setattr(updater, "is_frozen", lambda: True)
    monkeypatch.setattr(updater, "check_and_stage", lambda **k: "Update v0.8.0 is downloaded.")
    monkeypatch.setattr(updater, "staged_update", lambda folder=None, kind="app": {"tag": "v0.8.0"})
    monkeypatch.setattr(updater, "install_staged", lambda **k: "v0.8.0")
    assert m.update() == 0
    out = capsys.readouterr().out
    assert "Updated to v0.8.0" in out and ".old" in out
    monkeypatch.setattr(updater, "install_staged", lambda **k: None)
    monkeypatch.setattr(updater, "read_state", lambda folder=None, kind="app": {"last_error": "boom"})
    assert m.update() == 1 and "boom" in capsys.readouterr().err


# ------------------------------------------------------------------ when the app closes


def test_closing_checks_downloads_and_installs_at_once(tmp_path):
    # Linux build: a folder; the check is forced (not once a day) and the new version is in place at once
    app = tmp_path / "app" / "CO2-Response"
    app.mkdir(parents=True)
    (app / "CO2-Response").write_bytes(b"old")
    payload = tarball({"CO2-Response/CO2-Response": b"new"})
    net = Net(release(payload=payload), payload)
    updater._write_state(tmp_path / "updates", {"last_check": 10**12})  # checked "just now": closing still checks
    seen = []
    msg = updater.update_now(
        "0.7.0",
        folder=tmp_path / "updates",
        platform="linux",
        executable=str(app / "CO2-Response"),
        get_json=net.get_json,
        open_url=net.open_url,
        progress=lambda done, total: seen.append((done, total)),
    )
    assert msg.startswith("Updated to v0.8.0") and (app / "CO2-Response").read_bytes() == b"new"
    assert seen and seen[-1] == (len(payload), len(payload))
    assert updater.staged_update(tmp_path / "updates") is None


def test_closing_when_up_to_date_offline_or_cancelled_changes_nothing(tmp_path):
    exe = tmp_path / "CO2-Response.exe"
    exe.write_bytes(b"old")
    kw = dict(folder=tmp_path / "updates", platform="win32", executable=str(exe))
    up = Net(release(tag="v0.7.0", asset="CO2-Response.exe"))
    assert updater.update_now("0.7.0", get_json=up.get_json, open_url=up.open_url, **kw) == ""
    off = Net(OSError("no network"))
    assert "Could not check" in updater.update_now("0.7.0", get_json=off.get_json, open_url=off.open_url, **kw)

    def cancel(done, total):
        raise UpdateError("cancelled")

    new = Net(release(asset="CO2-Response.exe", payload=b"new"), b"new")
    msg = updater.update_now("0.7.0", get_json=new.get_json, open_url=new.open_url, progress=cancel, **kw)
    assert "cancelled" in msg and exe.read_bytes() == b"old"
    assert not list((tmp_path / "updates").rglob("*.part")) and updater.staged_update(tmp_path / "updates") is None


def test_the_window_at_close_runs_the_update_and_says_what_happened(monkeypatch, capsys):
    pytest.importorskip("PySide6.QtWidgets")
    from types import SimpleNamespace

    from PySide6.QtWidgets import QApplication

    from co2response.ui.app import update_on_close

    app = QApplication.instance() or QApplication([])
    engine = SimpleNamespace(settings=SimpleNamespace(auto_update=True))
    # a source install never updates itself at close
    assert update_on_close(app, engine) == ""

    calls = []

    def fake_update_now(progress=None, installing=None):
        progress(50, 100)
        progress(100, 100)
        installing()
        calls.append("installed")
        return "Updated to v9.9.9. It runs the next time CO2-Response starts; the previous version is kept beside it (.old)."

    monkeypatch.setattr(updater, "is_frozen", lambda: True)
    monkeypatch.setattr(updater, "update_now", fake_update_now)
    msg = update_on_close(app, engine)
    assert msg.startswith("Updated to v9.9.9") and calls == ["installed"]
    assert "Updated to v9.9.9" in capsys.readouterr().out
    # turned off in the settings, or by CO2R_NO_UPDATE: nothing at all
    engine.settings.auto_update = False
    assert update_on_close(app, engine) == ""
    engine.settings.auto_update = True
    monkeypatch.setenv("CO2R_NO_UPDATE", "1")
    assert update_on_close(app, engine) == ""


# ------------------------------------------------------------------ every kind of installation


def zipped(files: dict[str, bytes]) -> bytes:
    import zipfile

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, data in files.items():
            z.writestr(name, data)
    return buf.getvalue()


def test_what_kind_of_installation_this_is(monkeypatch):
    assert updater.install_kind() == "git"  # the tests run from a copy of the repository
    monkeypatch.setattr(updater, "is_frozen", lambda: True)
    assert updater.install_kind() == "app"
    monkeypatch.setattr(updater, "BUILD", "terminal")  # set by packaging/co2response_terminal.py
    assert updater.install_kind() == "terminal"
    entry = (Path(__file__).resolve().parents[1] / "packaging" / "co2response_terminal.py").read_text(encoding="utf-8")
    assert 'updater.BUILD = "terminal"' in entry


def test_each_kind_keeps_its_own_downloads(tmp_path, monkeypatch):
    monkeypatch.setenv("CO2R_HOME", str(tmp_path))
    dirs = {k: updater.updates_dir(k) for k in ("app", "terminal", "pip", "git")}
    assert dirs["app"] == tmp_path / "updates"  # where the apps already installed keep theirs
    assert dirs["app"] != dirs["terminal"] and dirs["pip"] == dirs["git"] != dirs["app"]


def test_the_terminal_program_takes_its_own_release_file():
    for plat, name in updater.TERMINAL_ASSETS.items():
        info = updater.release_from_json(release(asset=name), plat, kind="terminal")
        assert info and info.asset == name
        assert updater.release_from_json(release(asset=updater.ASSETS[plat]), plat, kind="terminal") is None  # never the desktop app
    assert updater.release_from_json(release(asset="CO2-Response-Terminal-Linux.tar.gz"), "linux", kind="app") is None


@pytest.mark.parametrize(
    "plat, asset, payload",
    [
        ("linux", "CO2-Response-Terminal-Linux.tar.gz", tarball({"co2response-terminal": b"new"})),
        ("win32", "CO2-Response-Terminal-Windows.zip", zipped({"co2response-terminal.exe": b"new"})),
        # ditto on the Mac adds resource-fork copies under __MACOSX/: they are not the program
        ("darwin", "CO2-Response-Terminal-macOS.zip", zipped({"__MACOSX/._co2response-terminal": b"fork", "co2response-terminal": b"new"})),
    ],
)
def test_the_terminal_program_updates_itself(tmp_path, plat, asset, payload):
    exe = tmp_path / "bin" / ("co2response-terminal.exe" if plat == "win32" else "co2response-terminal")
    exe.parent.mkdir()
    exe.write_bytes(b"old")
    net = Net(release(asset=asset, payload=payload), payload)
    msg = updater.update_now("0.7.0", kind="terminal", folder=tmp_path / "updates-terminal", platform=plat, executable=str(exe), get_json=net.get_json, open_url=net.open_url)
    assert msg.startswith("Updated to v0.8.0"), msg
    assert exe.read_bytes() == b"new" and (exe.parent / (exe.name + ".old")).read_bytes() == b"old"
    assert os.access(exe, os.X_OK) or plat == "win32"
    assert sorted(p.name for p in exe.parent.iterdir()) == sorted([exe.name, exe.name + ".old"])  # nothing else left behind
    assert updater.restart_command("terminal", ["--tui", "--sim"], platform=plat, executable=str(exe)) == [str(exe), "--tui", "--sim"]


def test_a_terminal_update_without_the_program_changes_nothing(tmp_path):
    exe = tmp_path / "co2response-terminal"
    exe.write_bytes(b"old")
    payload = tarball({"README.txt": b"not the program"})
    net = Net(release(asset="CO2-Response-Terminal-Linux.tar.gz", payload=payload), payload)
    msg = updater.update_now("0.7.0", kind="terminal", folder=tmp_path / "u", platform="linux", executable=str(exe), get_json=net.get_json, open_url=net.open_url)
    assert "does not hold the terminal program" in msg and exe.read_bytes() == b"old"
    assert sorted(p.name for p in tmp_path.iterdir()) == ["co2response-terminal", "u"]


def test_a_pip_or_git_install_only_notes_a_newer_version(tmp_path):
    folder = tmp_path / "updates-source"
    net = Net(release(tag="v0.9.0"))
    msg = updater.check_and_stage("0.8.0", kind="pip", folder=folder, force=True, get_json=net.get_json, open_url=net.open_url)
    assert msg == "CO2-Response v0.9.0 is available (this is 0.8.0)."
    assert net.calls == [updater.API_LATEST]  # nothing downloaded
    assert updater.available_update("pip", "0.8.0", folder) == "v0.9.0"
    assert updater.available_update("pip", "0.9.0", folder) is None  # once it is installed, no longer "newer"
    off = Net(OSError("no network"))
    job = updater.UpdateJob("pip", "0.8.0", folder=folder, get_json=off.get_json, open_url=off.open_url)
    assert not job.prepare() and "Could not check" in job.message  # offline: pip could not install it either
    up = Net(release(tag="v0.8.0"))
    updater.check_and_stage("0.8.0", kind="pip", folder=folder, force=True, get_json=up.get_json, open_url=up.open_url)
    assert updater.available_update("pip", "0.8.0", folder) is None


def test_update_now_from_inside_the_app_checks_downloads_then_installs(tmp_path):
    # the standalone Linux app: prepare while the monitor runs (download only), install once it has closed
    app = tmp_path / "app" / "CO2-Response"
    app.mkdir(parents=True)
    (app / "CO2-Response").write_bytes(b"old")
    payload = tarball({"CO2-Response/CO2-Response": b"new"})
    net = Net(release(payload=payload), payload)
    job = updater.UpdateJob("app", "0.7.0", folder=tmp_path / "updates", platform="linux", executable=str(app / "CO2-Response"), get_json=net.get_json, open_url=net.open_url)
    assert job.prepare() and job.tag == "v0.8.0" and job.done == job.total == len(payload)
    assert (app / "CO2-Response").read_bytes() == b"old"  # nothing installed yet
    assert job.install() and (app / "CO2-Response").read_bytes() == b"new"
    assert "Updated to v0.8.0" in job.message
    assert updater.restart_command("app", ["--sim"], platform="linux", executable=str(app / "CO2-Response")) == [str(app / "CO2-Response"), "--sim"]


def test_update_now_up_to_date_offline_or_cancelled_is_not_ready(tmp_path):
    exe = tmp_path / "CO2-Response.exe"
    exe.write_bytes(b"old")
    kw = dict(folder=tmp_path / "updates", platform="win32", executable=str(exe))
    up = Net(release(tag="v0.7.0", asset="CO2-Response.exe"))
    job = updater.UpdateJob("app", "0.7.0", get_json=up.get_json, open_url=up.open_url, **kw)
    assert not job.prepare() and job.message == "CO2-Response 0.7.0 is up to date."
    off = Net(OSError("no network"))
    job = updater.UpdateJob("app", "0.7.0", get_json=off.get_json, open_url=off.open_url, **kw)
    assert not job.prepare() and "Could not check" in job.message
    new = Net(release(asset="CO2-Response.exe", payload=b"new"), b"new")
    job = updater.UpdateJob("app", "0.7.0", get_json=new.get_json, open_url=new.open_url, **kw)
    job.cancel()
    assert not job.prepare() and "cancelled" in job.message and exe.read_bytes() == b"old"


def test_update_now_for_a_pip_install_runs_pip_after_closing(tmp_path, monkeypatch):
    net = Net(release(tag="v0.9.0"))
    calls = []
    folder = tmp_path / "updates-source"
    job = updater.UpdateJob("pip", "0.8.0", folder=folder, get_json=net.get_json, open_url=net.open_url, run=lambda cmd: calls.append(cmd) or 0)
    assert job.prepare() and job.tag == "v0.9.0" and calls == []  # pip only runs once the monitor has closed
    monkeypatch.setattr(updater.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0, "0.9.0\n", ""))
    assert job.install() and job.message == "Updated: CO2-Response 0.9.0."
    assert len(calls) == 2 and calls[0][-1] in (f"co2response[desktop] @ git+{updater.REPO_URL}", f"co2response @ git+{updater.REPO_URL}")
    assert updater.available_update("pip", "0.8.0", folder) is None  # installed: the notice goes
    assert updater.restart_command("pip", ["--sim"]) == [sys.executable, "-m", "co2response", "--sim"]
    # pip fails: the last line of its error is what the operator sees
    job = updater.UpdateJob("pip", "0.8.0", folder=folder, get_json=net.get_json, open_url=net.open_url)
    job.prepare()
    monkeypatch.setattr(updater.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 1, "", "Collecting...\nERROR: no network\n"))
    assert not job.install() and job.message == "The update did not finish (pip failed). ERROR: no network"


def test_a_git_copy_is_pulled(tmp_path):
    calls = []
    job = updater.UpdateJob("git", "0.8.0", folder=tmp_path, run=lambda cmd: calls.append(cmd) or 0)
    assert job.install() and calls == [["git", "-C", str(Path(updater.__file__).resolve().parents[1]), "pull", "--ff-only"]]


def test_restart_replaces_this_program_or_waits_for_the_new_one(monkeypatch):
    seen = []
    monkeypatch.setattr(updater.os, "execv", lambda exe, args: seen.append(("execv", exe, args)))
    monkeypatch.setattr(updater.subprocess, "Popen", lambda cmd: seen.append(("popen", cmd)))
    monkeypatch.setattr(updater.subprocess, "call", lambda cmd: seen.append(("call", cmd)) or 7)
    assert updater.restart(["/x/app", "--sim"], "linux") == 0 and seen[-1] == ("execv", "/x/app", ["/x/app", "--sim"])
    assert updater.restart(["C:/app.exe"], "win32") == 0 and seen[-1] == ("popen", ["C:/app.exe"])  # a window: start it and end
    assert updater.restart(["C:/t.exe"], "win32", console=True) == 7 and seen[-1] == ("call", ["C:/t.exe"])  # a terminal: wait for it


def test_the_terminal_program_installs_a_download_at_start_up(tmp_path, monkeypatch):
    from co2response import __main__ as m

    monkeypatch.setenv("CO2R_HOME", str(tmp_path))
    monkeypatch.setattr(updater, "is_frozen", lambda: True)
    monkeypatch.setattr(updater, "BUILD", "terminal")
    seen = {}
    monkeypatch.setattr(updater, "install_staged", lambda **k: seen.update(k) or "v0.8.0")
    monkeypatch.setattr(updater, "install_target", lambda **k: tmp_path / "co2response-terminal")
    monkeypatch.setattr(updater, "relaunch", lambda target, args, platform=None, kind="app": seen.update(relaunched=kind) or 5)
    assert m.apply_pending_update(["--tui"]) == 5 and seen == {"kind": "terminal", "relaunched": "terminal"}
