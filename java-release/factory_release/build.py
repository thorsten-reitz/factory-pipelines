"""Befehle des Projekts ausführen, Reproduzierbarkeit prüfen."""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from .log import fail, group, info


def bash() -> str:
    found = shutil.which("bash")
    if found is None:
        fail("bash fehlt")
    return found


def run_command(command: str, root: Path, env: dict[str, str], title: str | None = None) -> None:
    """Ein Befehl des Projekts in bash -euo pipefail; bricht beim ersten Fehler ab. Ausgabe auf stderr."""
    with group(title or command):
        sys.stderr.flush()
        # stdout des Befehls auf stderr: stdout der Komponente trägt außerhalb von Actions die Ergebnisse
        done = subprocess.run(
            [bash(), "-euo", "pipefail", "-c", command],
            cwd=root,
            env={**os.environ, **env},
            stdout=sys.stderr.fileno(),
        )
    if done.returncode != 0:
        fail(f"'{command}' endet mit {done.returncode}")


def run_commands(commands: list[str], root: Path, env: dict[str, str]) -> None:
    for command in commands:
        run_command(command, root, env)


def _jars(root: Path) -> dict[str, Path]:
    found = {}
    for path in root.rglob("target/*.jar"):
        name = path.name
        if name.endswith("-tests.jar") or name.startswith("original-") or ".git" in path.parts:
            continue
        found[path.relative_to(root).as_posix()] = path
    return found


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def reproducible(root: Path, command: str, env: dict[str, str], required: list[Path] | None = None) -> None:
    """Zweiter Build in einer Kopie (ohne .git und target/). Jede JAR, die beide Builds erzeugen, muss bytegleich
    sein; die JARs in required (veröffentlichte Module, lauffähiges JAR) muss der zweite Build erzeugen."""
    first = _jars(root)
    if not first:
        fail("keine JARs unter */target/ gefunden; erst bauen (build.verify)")
    must = {path.relative_to(root).as_posix() for path in required or [] if path.is_relative_to(root)}
    with tempfile.TemporaryDirectory(prefix="fr-repro-") as work:
        copy = Path(work) / "src"

        def ignore(directory: str, names: list[str]) -> list[str]:
            return [n for n in names if n in (".git", "target")]

        shutil.copytree(root, copy, ignore=ignore, symlinks=True)
        run_command(command, copy, env, "zweiter Build in einer Kopie")
        second = _jars(copy)
        differ = []
        compared = 0
        for rel, path in sorted(first.items()):
            other = second.get(rel)
            if other is None:
                if rel in must:
                    differ.append(f"{rel}: fehlt im zweiten Build (build.reproducible muss sie bauen)")
                else:
                    info(f"nicht verglichen (baut build.reproducible nicht): {rel}")
                continue
            compared += 1
            a, b = _sha256(path), _sha256(other)
            if a != b:
                differ.append(f"{rel}: erster Build {a}, zweiter Build {b}")
            else:
                info(f"reproduzierbar: {rel} {a}")
    if differ:
        fail("der zweite Build ist nicht bytegleich (project.build.outputTimestamp gesetzt?):\n  - " + "\n  - ".join(differ))
    if compared == 0:
        fail("build.reproducible hat keine JAR des ersten Builds erzeugt; nichts verglichen")
    info(f"alle {compared} verglichenen JARs sind in einem zweiten Build bytegleich")
