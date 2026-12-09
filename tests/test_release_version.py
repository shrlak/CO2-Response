"""The version released after a merge into main (scripts/release_version.py, used by
.github/workflows/release-on-merge.yml)."""

import importlib.util
import re
import shutil
import subprocess

import pytest
from conftest import ROOT

spec = importlib.util.spec_from_file_location("release_version", ROOT / "scripts" / "release_version.py")
rv = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rv)

RELEASED = ["v0.9.0", "v0.10.0", "v0.10.1", "v0.11.0"]


def test_a_merge_is_released_one_patch_step_up_by_default():
    assert rv.next_version("0.11.0", RELEASED) == "0.11.1"
    assert rv.next_version("0.11.0", RELEASED, "minor") == "0.12.0"
    assert rv.next_version("0.11.0", RELEASED, "major") == "1.0.0"
    assert rv.next_version("0.11.9", ["v0.11.9"]) == "0.11.10"  # numbers, not text


def test_a_version_set_in_the_pull_request_is_released_as_it_is():
    assert rv.next_version("0.12.0", RELEASED) == "0.12.0"
    assert rv.next_version("2.0.0", RELEASED, "minor") == "2.0.0"
    assert rv.next_version("0.1.0", []) == "0.1.0"  # the first release


def test_the_new_version_is_newer_than_every_release():
    # main behind the newest tag (or tags that are not versions): still one step past the newest
    assert rv.next_version("0.10.1", RELEASED) == "0.11.1"
    assert rv.next_version("0.11.0", [*RELEASED, "v1", "nightly", "v0.11.0-beta"]) == "0.11.1"
    with pytest.raises(ValueError):
        rv.next_version("0.11", RELEASED)


def test_the_pull_request_labels_choose_the_step():
    assert rv.level_from_labels([]) == "patch"
    assert rv.level_from_labels(["enhancement", "bug", ""]) == "patch"
    assert rv.level_from_labels(["release: minor"]) == "minor"
    assert rv.level_from_labels(["Release: Major ", "release: minor"]) == "major"
    assert rv.level_from_labels(["release: major", "release: skip"]) == "skip"


def test_the_version_line_is_the_one_the_release_workflow_checks():
    text = (ROOT / "co2response" / "__init__.py").read_text(encoding="utf-8")
    current = rv.VERSION_LINE.search(text)[1]
    new = rv.set_version(text, "9.8.7")
    assert new == text.replace(f'__version__ = "{current}"', '__version__ = "9.8.7"') != text
    # the same reading as release.yml's: sed -n 's/^__version__ = "\(.*\)"$/\1/p'
    assert re.findall(r'^__version__ = "(.*)"$', new, re.M) == ["9.8.7"]
    release = (ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    on_merge = (ROOT / ".github" / "workflows" / "release-on-merge.yml").read_text(encoding="utf-8")
    sed = """sed -n 's/^__version__ = "\\(.*\\)"$/\\1/p' co2response/__init__.py"""
    assert sed in release and sed in on_merge
    with pytest.raises(ValueError):
        rv.set_version("no version here", "1.0.0")


def test_the_labels_are_documented_where_people_look():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    on_merge = (ROOT / ".github" / "workflows" / "release-on-merge.yml").read_text(encoding="utf-8")
    for level in ("minor", "major", "skip"):
        assert f"release: {level}" in readme and f"release: {level}" in on_merge
    assert "python scripts/release_version.py" in on_merge


@pytest.mark.skipif(shutil.which("git") is None, reason="needs git")
def test_the_script_reads_the_tags_and_rewrites_the_version(tmp_path, monkeypatch, capsys):
    (tmp_path / "co2response").mkdir()
    init = tmp_path / "co2response" / "__init__.py"
    init.write_bytes(b'"""The app."""\n\nAPP_NAME = "X"\n__version__ = "0.11.0"\n')

    def git(*args):
        subprocess.run(["git", *args], cwd=tmp_path, check=True, capture_output=True)

    git("init", "-q")
    git("-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-q", "--allow-empty", "-m", "start")
    git("tag", "v0.11.0")

    monkeypatch.setenv("PR_LABELS", "documentation\nrelease: minor\n")
    assert rv.main(tmp_path) == {"version": "0.12.0", "level": "minor", "changed": "true", "release": "true"}
    assert init.read_bytes() == b'"""The app."""\n\nAPP_NAME = "X"\n__version__ = "0.12.0"\n'
    assert capsys.readouterr().out == "version=0.12.0\nlevel=minor\nchanged=true\nrelease=true\n"

    # not released yet: released as it is
    monkeypatch.setenv("PR_LABELS", "")
    assert rv.main(tmp_path)["version"] == "0.12.0"
    assert rv.main(tmp_path)["changed"] == "false"

    # skipped: nothing changes
    git("tag", "v0.12.0")
    monkeypatch.setenv("PR_LABELS", "release: skip")
    assert rv.main(tmp_path) == {"version": "0.12.0", "level": "skip", "changed": "false", "release": "false"}
    assert b'"0.12.0"' in init.read_bytes()
