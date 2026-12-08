"""Versionen in den JARs des Builds und die Probe des lauffähigen JARs."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import zipfile
from pathlib import Path

from .central import _manifest
from .log import info


def java_command() -> str:
    home = os.environ.get("JAVA_HOME")
    if home:
        for name in ("java", "java.exe"):
            candidate = Path(home) / "bin" / name
            if candidate.is_file():
                return str(candidate)
    return shutil.which("java") or "java"


def runnable_jar(config: dict, root: Path, version: str) -> Path | None:
    jar = config.get("jar")
    return None if jar is None else root / jar["path"].replace("{version}", version)


def jar_paths(config: dict, root: Path, version: str) -> list[Path]:
    paths = [root / pattern.replace("{version}", version) for pattern in config["jars"]]
    central = config.get("central")
    if central:
        for module in central["modules"]:
            if module["packaging"] != "jar":
                continue
            target = root / module["path"] / "target"
            artifact = module["artifactId"]
            paths.append(target / f"{artifact}-{version}.jar")
            paths += [target / f"{artifact}-{version}-{classifier}.jar" for classifier in module["classifiers"]]
    runnable = runnable_jar(config, root, version)
    if runnable is not None:
        paths.append(runnable)
    unique: list[Path] = []
    for path in paths:
        if path not in unique:
            unique.append(path)
    return unique


def probe_problem(jar: Path, args: list[str], expect: str, version: str) -> str | None:
    pattern = expect.replace("{version}", re.escape(version))
    try:
        run = subprocess.run([java_command(), "-jar", str(jar), *args], capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.TimeoutExpired) as error:
        return f"{jar.name}: 'java -jar {jar.name} {' '.join(args)}' nicht ausführbar: {error}"
    if run.returncode != 0:
        return f"{jar.name}: '{' '.join(args)}' endet mit {run.returncode}: {run.stderr.strip()[-300:]}"
    lines = [line for line in run.stdout.splitlines() if line.strip()]
    first = lines[0] if lines else ""
    if not re.search(pattern, first):
        return f"{jar.name}: '{' '.join(args)}' gibt {first!r} aus, erwartet passend zu {expect!r} mit Version {version}"
    info(f"{jar.name} {' '.join(args)}: {first}")
    return None


def problems(config: dict, root: Path, version: str) -> list[str]:
    found: list[str] = []
    runnable = runnable_jar(config, root, version)
    for path in jar_paths(config, root, version):
        rel = path.relative_to(root).as_posix() if path.is_relative_to(root) else str(path)
        if not path.is_file():
            found.append(f"{rel}: fehlt nach dem Build")
            continue
        try:
            with zipfile.ZipFile(path) as jar:
                entries = _manifest(jar)
        except zipfile.BadZipFile:
            found.append(f"{rel}: kein gültiges JAR")
            continue
        value = entries.get("Implementation-Version")
        if value != version:
            found.append(f"{rel}: Implementation-Version ist {value!r}, erwartet {version}")
        else:
            info(f"{rel}: Implementation-Version {version}")
        if path == runnable:
            if "Main-Class" not in entries:
                found.append(f"{rel}: kein Main-Class im Manifest; das lauffähige JAR startet nicht")
            probe = config["jar"].get("probe")
            if probe and "Main-Class" in entries:
                problem = probe_problem(path, probe["args"], probe["expect"], version)
                if problem:
                    found.append(problem)
    return found
