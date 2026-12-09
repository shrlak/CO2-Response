"""Works out the version to release after a merge into main, and writes it into the app.

Run by .github/workflows/release-on-merge.yml after every merge into main, with the merged
pull request's labels, one per line, in PR_LABELS:

    PR_LABELS="release: minor" python scripts/release_version.py

- When main's version (``__version__`` in co2response/__init__.py) is newer than every
  released version (every tag ``v...``), the merged pull request set it on purpose: it is
  released as it is.
- Otherwise it goes one step up from the newest released version: a patch step
  (0.11.0 -> 0.11.1), or, with the label "release: minor" or "release: major", a minor step
  (0.12.0) or a major one (1.0.0).
- With the label "release: skip" nothing changes and nothing is released.

It prints ``version=...``, ``level=...``, ``changed=true|false`` (whether
co2response/__init__.py was rewritten) and ``release=true|false``, one per line.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
from collections.abc import Iterable
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
INIT = Path("co2response") / "__init__.py"
LABEL = "release: "
SKIP = "skip"
# the same line release.yml reads the version from
VERSION_LINE = re.compile(r'^__version__ = "([^"]*)"$', re.M)


def parse(version: str) -> tuple[int, int, int] | None:
    """``"v0.11.0"`` or ``"0.11.0"`` -> ``(0, 11, 0)``; None for anything else."""
    m = re.fullmatch(r"v?(\d+)\.(\d+)\.(\d+)", version.strip())
    return (int(m[1]), int(m[2]), int(m[3])) if m else None


def level_from_labels(labels: Iterable[str]) -> str:
    """"skip", "major", "minor" or "patch" (no release label), from a pull request's labels."""
    names = {name.strip().lower() for name in labels}
    for level in (SKIP, "major", "minor"):
        if LABEL + level in names:
            return level
    return "patch"


def step_up(version: tuple[int, int, int], level: str) -> str:
    major, minor, patch = version
    if level == "major":
        return f"{major + 1}.0.0"
    if level == "minor":
        return f"{major}.{minor + 1}.0"
    return f"{major}.{minor}.{patch + 1}"


def next_version(current: str, released: Iterable[str], level: str = "patch") -> str:
    """The version to release: *current* when it is newer than every released version, else
    one *level* step up from the newest of them (never a version that is already released,
    so every installed app sees the new one as newer)."""
    now = parse(current)
    if now is None:
        raise ValueError(f"__version__ is not a version like 0.11.0: {current!r}")
    newest = max((v for v in map(parse, released) if v is not None), default=None)
    if newest is None or now > newest:
        return current
    return step_up(newest, level)


def set_version(text: str, version: str) -> str:
    new, n = VERSION_LINE.subn(f'__version__ = "{version}"', text)
    if n != 1:
        raise ValueError(f"expected one __version__ line, found {n}")
    return new


def released_tags(root: Path) -> list[str]:
    out = subprocess.run(["git", "tag", "--list", "v*"], cwd=root, capture_output=True, text=True, check=True)
    return out.stdout.split()


def main(root: Path = ROOT) -> dict[str, str]:
    level = level_from_labels(os.environ.get("PR_LABELS", "").splitlines())
    path = root / INIT
    text = path.read_bytes().decode("utf-8")
    m = VERSION_LINE.search(text)
    if m is None:
        raise ValueError(f"no __version__ line in {INIT}")
    current = m[1]
    version = current if level == SKIP else next_version(current, released_tags(root), level)
    if version != current:
        path.write_bytes(set_version(text, version).encode("utf-8"))
    result = {
        "version": version,
        "level": level,
        "changed": str(version != current).lower(),
        "release": str(level != SKIP).lower(),
    }
    sys.stdout.write("".join(f"{k}={v}\n" for k, v in result.items()))
    return result


if __name__ == "__main__":
    main()
