"""Nach dem Release: alle POMs auf X.Y.(Z+1)-SNAPSHOT und ein leerer Abschnitt Unreleased."""

from __future__ import annotations

from pathlib import Path

from . import changelog, pom, versions
from .log import info


def prepare(config: dict, root: Path, version: str) -> str:
    """Ändert die Dateien im Checkout und gibt die neue Version zurück (Probelauf: zu X.Y.Z von X.Y.Z-rc.N)."""
    next_version = versions.next_snapshot(versions.base(version))
    current = pom.project_version(root)
    if current == next_version:
        info(f"POMs stehen schon auf {next_version}")
    else:
        pom.set_version(root, next_version)
    if changelog.add_unreleased(root / config["changelog"]):
        info(f"{config['changelog']}: leerer Abschnitt Unreleased ergänzt")
    return next_version


def message(config: dict, version: str, next_version: str) -> str:
    return config["snapshot"]["message"].replace("{next}", next_version).replace("{version}", version)
