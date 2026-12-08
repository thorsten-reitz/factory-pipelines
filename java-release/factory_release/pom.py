"""POMs: Versionen lesen, setzen und prüfen.

set-version ändert nur die Projektversion im Wurzel-POM und die Parent-Version in den Modul-POMs.
Jedes POM muss die bisherige Version genau einmal als <version>…</version> enthalten; Abhängigkeiten
auf Geschwister-Module nennen ${project.version}. Alle POMs werden geprüft, bevor das erste
geschrieben wird.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from pathlib import Path

from . import versions
from .log import fail, info

NS = {"m": "http://maven.apache.org/POM/4.0.0"}
TIMESTAMP = re.compile(r"(<project\.build\.outputTimestamp>)([^<]*)(</project\.build\.outputTimestamp>)")


def _parse(pom: Path) -> ET.Element:
    try:
        return ET.parse(pom).getroot()
    except (OSError, ET.ParseError) as error:
        fail(f"{pom}: nicht lesbar: {error}")


def pom_files(root: Path) -> list[Path]:
    """Wurzel-POM und rekursiv jedes Modul, das es unter <modules> nennt."""
    result: list[Path] = []
    pending = [root / "pom.xml"]
    while pending:
        pom = pending.pop(0)
        if not pom.is_file():
            fail(f"{pom}: fehlt (genannt unter <modules>)")
        result.append(pom)
        for module in _parse(pom).findall("m:modules/m:module", NS):
            pending.append(pom.parent / (module.text or "").strip() / "pom.xml")
    return result


def pom_version(pom: Path) -> tuple[str, str]:
    """(artifactId, Version); die eigene Version oder sonst die des Parents."""
    project = _parse(pom)
    artifact = (project.findtext("m:artifactId", default="?", namespaces=NS) or "?").strip()
    version = project.findtext("m:version", namespaces=NS)
    if version is None:
        version = project.findtext("m:parent/m:version", default="", namespaces=NS)
    return artifact, version.strip()


def project_version(root: Path) -> str:
    return pom_version(root / "pom.xml")[1]


def plan_version(root: Path, version: str, timestamp: str | None = None) -> list[tuple[Path, str]]:
    """Neuer Inhalt jedes POMs; bricht ab, bevor etwas geschrieben ist."""
    if not (versions.is_build_version(version) or versions.SNAPSHOT.fullmatch(version)):
        fail(f"'{version}' ist weder X.Y.Z noch X.Y.Z-rc.N noch X.Y.Z-SNAPSHOT")
    if timestamp is not None and not re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", timestamp):
        fail(f"Zeitstempel '{timestamp}' ist nicht YYYY-MM-DDTHH:MM:SSZ")
    old = project_version(root)
    tag = f"<version>{old}</version>"
    planned = []
    for pom in pom_files(root):
        text = pom.read_text(encoding="utf-8")
        count = text.count(tag)
        if count != 1:
            fail(
                f"{pom.relative_to(root)}: erwartet genau einmal {tag}, gefunden {count}mal "
                "(Abhängigkeiten auf Module desselben Projekts mit ${project.version} angeben)"
            )
        text = text.replace(tag, f"<version>{version}</version>")
        if timestamp is not None and pom == root / "pom.xml":
            if not TIMESTAMP.search(text):
                fail("pom.xml hat keine Eigenschaft project.build.outputTimestamp (reproduzierbare Archive)")
            text = TIMESTAMP.sub(lambda m: m.group(1) + timestamp + m.group(3), text)
        planned.append((pom, text))
    return planned


def write_planned(root: Path, planned: list[tuple[Path, str]], version: str) -> None:
    old = project_version(root)
    for pom, text in planned:
        pom.write_text(text, encoding="utf-8", newline="")
    for pom, _ in planned:
        artifact, found = pom_version(pom)
        if found != version:
            fail(f"{artifact}: Version nach der Änderung {found}, erwartet {version}")
    info(f"Version {old} → {version} in {len(planned)} POMs")


def set_version(root: Path, version: str, timestamp: str | None = None) -> None:
    write_planned(root, plan_version(root, version, timestamp), version)


def version_problems(root: Path, version: str) -> list[str]:
    """Jedes POM hat genau diese Version, und kein POM nennt irgendwo eine SNAPSHOT-Version."""
    problems = []
    for pom in pom_files(root):
        name = pom.relative_to(root).as_posix()
        artifact, found = pom_version(pom)
        if found != version:
            problems.append(f"{artifact} ({name}) hat Version {found}, das Release ist {version}")
        for number, line in enumerate(pom.read_text(encoding="utf-8").splitlines(), 1):
            if "SNAPSHOT" in line:
                problems.append(f"{name}:{number} nennt eine SNAPSHOT-Version: {line.strip()}")
    return problems
