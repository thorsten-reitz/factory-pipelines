"""CHANGELOG.md im Format Keep a Changelog."""

from __future__ import annotations

import re
from pathlib import Path

from .log import fail, warn


def sections(text: str) -> dict[str, str]:
    """Abschnitte zweiter Ebene: Überschrift ("Unreleased", "0.1.0") → Inhalt.

    Linkdefinitionen am Dateiende gehören zu keinem Abschnitt.
    """
    found: dict[str, str] = {}
    current: str | None = None
    lines: list[str] = []

    def close() -> None:
        if current is not None:
            found[current] = "\n".join(lines).strip("\n")

    for line in text.splitlines():
        heading = re.match(r"^## \[([^\]]+)\]", line)
        if heading or re.match(r"^\[[^\]]+\]: \S+", line):
            close()
            current = heading.group(1) if heading else None
            lines = []
        elif current is not None:
            lines.append(line)
    close()
    return found


def read(path: Path) -> dict[str, str]:
    return sections(path.read_text(encoding="utf-8")) if path.is_file() else {}


def section_for(path: Path, version: str, fallback: bool) -> str:
    """Abschnitt der Version. fallback (Probelauf, Trockenlauf): sonst X.Y.Z, sonst Unreleased, mit Warnung."""
    found = read(path)
    candidates = [version]
    if fallback:
        if "-" in version:
            candidates.append(version.split("-", 1)[0])
        candidates.append("Unreleased")
    for candidate in candidates:
        if candidate in found:
            if candidate != version:
                warn(f"{path.name} hat keinen Abschnitt [{version}]; verwendet wird [{candidate}]")
            return found[candidate].strip() or "_No changes listed._"
    fail(f"{path.name} hat keinen Abschnitt '## [{version}]'")


def add_unreleased(path: Path) -> bool:
    """Leerer Abschnitt "## [Unreleased]" über dem neuesten, falls er fehlt. True, wenn geändert."""
    if not path.is_file():
        fail(f"{path.name} fehlt")
    text = path.read_text(encoding="utf-8")
    if "Unreleased" in sections(text):
        return False
    first = re.search(r"^## \[", text, re.M)
    if first is None:
        text = text.rstrip("\n") + "\n\n## [Unreleased]\n"
    else:
        text = text[: first.start()] + "## [Unreleased]\n\n" + text[first.start():]
    path.write_text(text, encoding="utf-8", newline="")
    return True
