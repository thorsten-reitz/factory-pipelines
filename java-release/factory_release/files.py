"""Dateien des GitHub Release: lauffähiges JAR, seine SBOM, weitere Dateien des Projekts, Image-SBOMs."""

from __future__ import annotations

import hashlib
import shutil
from pathlib import Path

from . import build, jars
from .log import fail, info


def jar_sbom_name(asset: str) -> str:
    return (asset[:-4] if asset.endswith(".jar") else asset) + ".cdx.json"


def release_files(config: dict, root: Path, version: str, commit: str, mode: str, out: Path) -> list[str]:
    """Sammelt die Dateien der Build-Stufe in out (eigene Dateien des Projekts über "assets")."""
    out.mkdir(parents=True, exist_ok=True)
    env = {"VERSION": version, "COMMIT": commit, "MODE": mode, "ASSETS": str(out.resolve())}
    jar = config.get("jar")
    if jar:
        source = jars.runnable_jar(config, root, version)
        asset = jar["asset"].replace("{version}", version)
        if source is None or not source.is_file():
            fail(f"{jar['path']}: lauffähiges JAR fehlt nach dem Build")
        shutil.copyfile(source, out / asset)
        sbom = jar.get("sbom")
        if sbom:
            if sbom.get("command"):
                build.run_command(sbom["command"], root, env, "SBOM des lauffähigen JARs")
            path = root / sbom["path"].replace("{version}", version)
            if not path.is_file():
                fail(f"{sbom['path']}: SBOM des lauffähigen JARs fehlt")
            shutil.copyfile(path, out / jar_sbom_name(asset))
    build.run_commands(config["assets"], root, env)
    names = sorted(p.name for p in out.iterdir() if p.is_file())
    if "SHA256SUMS" in names:
        fail("eine Datei des Projekts heißt SHA256SUMS; den Namen vergibt die Komponente")
    info("Dateien des Release: " + (", ".join(names) or "keine"))
    return names


def checksums(directory: Path) -> Path:
    lines = []
    for path in sorted(p for p in directory.iterdir() if p.is_file() and p.name != "SHA256SUMS"):
        lines.append(f"{hashlib.sha256(path.read_bytes()).hexdigest()}  {path.name}\n")
    target = directory / "SHA256SUMS"
    target.write_text("".join(lines), encoding="utf-8", newline="\n")
    return target
