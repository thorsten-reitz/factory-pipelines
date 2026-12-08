"""Versionen und Tags.

- Release:   Tag vX.Y.Z      → Version X.Y.Z
- Probelauf: Tag vX.Y.Z-rc.N → Version X.Y.Z-rc.N (vor dem ersten echten Tag, eigenes Image, Central nur validiert)
- Entwicklung: X.Y.Z-SNAPSHOT in den POMs zwischen zwei Releases
"""

from __future__ import annotations

import re

from .log import fail

_NUM = r"(0|[1-9][0-9]*)"
RELEASE = re.compile(rf"{_NUM}\.{_NUM}\.{_NUM}")
REHEARSAL = re.compile(rf"{_NUM}\.{_NUM}\.{_NUM}-rc\.([1-9][0-9]*)")
SNAPSHOT = re.compile(rf"{_NUM}\.{_NUM}\.{_NUM}-SNAPSHOT")


def classify_tag(tag: str) -> tuple[str, str] | None:
    """("release", "1.2.3") für v1.2.3, ("rehearsal", "1.2.3-rc.1") für v1.2.3-rc.1, sonst None."""
    if not tag.startswith("v"):
        return None
    version = tag[1:]
    if RELEASE.fullmatch(version):
        return "release", version
    if REHEARSAL.fullmatch(version):
        return "rehearsal", version
    return None


def is_build_version(version: str) -> bool:
    """Version, die gebaut und veröffentlicht werden darf: X.Y.Z oder X.Y.Z-rc.N."""
    return bool(RELEASE.fullmatch(version) or REHEARSAL.fullmatch(version))


def require_build_version(version: str) -> None:
    if not is_build_version(version):
        fail(
            f"'{version}' ist keine Release-Version X.Y.Z (nur Ziffern, ohne führende Nullen) "
            "und keine Probelauf-Version X.Y.Z-rc.N"
        )


def require_release(version: str) -> None:
    if not RELEASE.fullmatch(version):
        fail(f"'{version}' ist keine Release-Version X.Y.Z (nur Ziffern, ohne führende Nullen, ohne Zusatz)")


def key(version: str) -> tuple[int, int, int]:
    match = RELEASE.fullmatch(version) or REHEARSAL.fullmatch(version)
    if match is None:
        raise ValueError(version)
    return int(match.group(1)), int(match.group(2)), int(match.group(3))


def base(version: str) -> str:
    """X.Y.Z einer Release- oder Probelauf-Version."""
    major, minor, patch = key(version)
    return f"{major}.{minor}.{patch}"


def minor_line(version: str) -> str:
    major, minor, _ = key(version)
    return f"{major}.{minor}"


def next_snapshot(version: str) -> str:
    require_release(version)
    major, minor, patch = key(version)
    return f"{major}.{minor}.{patch + 1}-SNAPSHOT"


def minor_tag_moves(version: str, tags: list[str]) -> bool:
    """True, wenn X.Y auf version zeigen darf: kein höherer Patch derselben Linie ist veröffentlicht."""
    mine = key(version)
    for tag in tags:
        if RELEASE.fullmatch(tag):
            other = key(tag)
            if other[:2] == mine[:2] and other > mine:
                return False
    return True
