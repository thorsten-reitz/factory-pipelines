"""Maven Central: Artefakte ablegen, prüfen, signieren, als Bundle hochladen.

Ablauf: Die Build-Stufe legt die Artefakte ohne Signatur in einem Maven-Repository-Layout ab
(central.stage, deploy in ein Verzeichnis) und prüft sie. Die Veröffentlichung nimmt genau diese
Dateien, signiert sie mit dem Release-Schlüssel, schreibt .md5 und .sha1, packt das Bundle, prüft es
noch einmal (mit Signaturen) und lädt es zum Central Portal hoch. Im Probelauf (Tag vX.Y.Z-rc.N)
validiert das Portal das Bundle (USER_MANAGED) und die Komponente verwirft das Deployment danach;
veröffentlicht wird nichts.

CENTRAL_PORTAL_URL, MAVEN_REPO_URL, CENTRAL_WAIT_SECONDS und CENTRAL_POLL_SECONDS ersetzen die
Standardwerte (Tests).
"""

from __future__ import annotations

import base64
import fnmatch
import hashlib
import io
import json
import os
import re
import shutil
import tempfile
import time
import uuid
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from typing import Callable
from urllib.parse import urlencode

from . import gpg, http
from .log import fail, info, warn

NS = {"m": "http://maven.apache.org/POM/4.0.0"}
SIDE_FILES = (".asc", ".md5", ".sha1", ".sha256", ".sha512")
LICENSES = {
    # SPDX: (Muster für Name oder URL im POM, Kennzeichen im Text von META-INF/LICENSE)
    "Apache-2.0": (r"Apache License,? Version 2\.0|Apache-2\.0|apache\.org/licenses/LICENSE-2\.0", "Apache License"),
    "MIT": (r"\bMIT\b|opensource\.org/licenses/MIT", "Permission is hereby granted"),
    "EPL-2.0": (r"Eclipse Public License.*2\.0|EPL-2\.0|eclipse\.org/legal/epl-2\.0", "Eclipse Public License"),
}
LICENSE_FILES = ("META-INF/LICENSE", "META-INF/LICENSE.txt", "META-INF/LICENSE.md")


def group_path(namespace: str) -> str:
    return namespace.replace(".", "/")


def expected_files(central: dict, version: str) -> dict[str, list[str]]:
    files: dict[str, list[str]] = {}
    for module in central["modules"]:
        artifact = module["artifactId"]
        base = f"{group_path(central['namespace'])}/{artifact}/{version}/{artifact}-{version}"
        names = [f"{base}.pom"]
        if central["sbom"]:
            names += [f"{base}-cyclonedx.json", f"{base}-cyclonedx.xml"]
        if module["packaging"] == "jar":
            names += [f"{base}.jar", f"{base}-sources.jar", f"{base}-javadoc.jar"]
            names += [f"{base}-{classifier}.jar" for classifier in module["classifiers"]]
        files[artifact] = names
    return files


def _excluded(path: str, patterns: list[str]) -> bool:
    name = path.rsplit("/", 1)[-1]
    return any(fnmatch.fnmatch(name, p) or fnmatch.fnmatch(path, p) for p in patterns)


def collect(staging: Path, central: dict) -> tuple[dict[str, Path], list[str]]:
    """Primäre Dateien des Staging-Verzeichnisses (ohne Prüfsummen, Signaturen, maven-metadata).

    Gibt (relativer Pfad → Datei, ausgelassene Pfade) zurück.
    """
    if not staging.is_dir():
        fail(f"{staging}: Staging-Verzeichnis fehlt (central.stage hat nichts abgelegt?)")
    primary: dict[str, Path] = {}
    skipped: list[str] = []
    for path in sorted(p for p in staging.rglob("*") if p.is_file()):
        rel = path.relative_to(staging).as_posix()
        name = path.name
        if name.startswith("maven-metadata") or name.endswith(SIDE_FILES):
            continue
        if _excluded(rel, central["exclude"]):
            skipped.append(rel)
            continue
        primary[rel] = path
    return primary, skipped


# --- Prüfungen ----------------------------------------------------------------------------------


def _text(element: ET.Element | None, path: str) -> str:
    if element is None:
        return ""
    return (element.findtext(path, default="", namespaces=NS) or "").strip()


def _check_pom(name: str, data: bytes, parents: list[ET.Element], license_id: str, problems: list[str]) -> None:
    if b"SNAPSHOT" in data:
        problems.append(f"{name}: nennt eine SNAPSHOT-Version")
    try:
        project = ET.fromstring(data)
    except ET.ParseError as error:
        problems.append(f"{name}: kein gültiges XML: {error}")
        return

    def inherited(path: str) -> ET.Element | None:
        for element in [project, *parents]:
            found = element.find(path, NS)
            if found is not None:
                return found
        return None

    for field in ("name", "description"):
        if not _text(project, f"m:{field}"):
            problems.append(f"{name}: kein <{field}> (Central verlangt es in jedem POM)")
    if not any(_text(element, "m:url") for element in [project, *parents]):
        problems.append(f"{name}: kein <url>")
    licenses = inherited("m:licenses")
    entries = list(licenses) if licenses is not None else []
    if not entries:
        problems.append(f"{name}: keine <licenses>")
    elif license_id in LICENSES:
        names = " ".join(_text(lic, "m:name") + " " + _text(lic, "m:url") for lic in entries)
        if not re.search(LICENSES[license_id][0], names):
            problems.append(f"{name}: Lizenz ist nicht {license_id}")
    developers = inherited("m:developers")
    if developers is None or not any(_text(d, "m:name") or _text(d, "m:id") for d in developers):
        problems.append(f"{name}: keine <developers>")
    scm = inherited("m:scm")
    for field in ("connection", "developerConnection", "url"):
        if not _text(scm, f"m:{field}"):
            problems.append(f"{name}: kein <scm><{field}>")


def _manifest(jar: zipfile.ZipFile) -> dict[str, str]:
    entries: dict[str, str] = {}
    if "META-INF/MANIFEST.MF" not in jar.namelist():
        return entries
    last = None
    for line in jar.read("META-INF/MANIFEST.MF").decode("utf-8", "replace").splitlines():
        if line.startswith(" ") and last is not None:
            entries[last] += line[1:]
        elif ": " in line:
            last, value = line.split(": ", 1)
            entries[last] = value.strip()
    return entries


def _check_jar(name: str, data: bytes, version: str, license_id: str, license_in_jars: bool, problems: list[str]) -> None:
    try:
        jar = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        problems.append(f"{name}: kein gültiges JAR")
        return
    with jar:
        names = set(jar.namelist())
        if license_in_jars:
            found = next((f for f in LICENSE_FILES if f in names), None)
            if found is None:
                problems.append(f"{name}: kein META-INF/LICENSE")
            elif license_id in LICENSES and LICENSES[license_id][1] not in jar.read(found).decode("utf-8", "replace")[:2000]:
                problems.append(f"{name}: {found} ist nicht die Lizenz {license_id}")
        if not (name.endswith("-sources.jar") or name.endswith("-javadoc.jar")):
            found_version = _manifest(jar).get("Implementation-Version")
            if found_version != version:
                problems.append(f"{name}: Implementation-Version ist {found_version!r}, erwartet {version}")


def runtime_dependencies(listing: Path) -> set[str]:
    deps = set()
    for line in listing.read_text(encoding="utf-8").splitlines():
        match = re.match(r"^\s+([^:\s]+):([^:\s]+):[^:\s]+:(?:[^:\s]+:)?([^:\s]+):(compile|runtime)\b", line)
        if match:
            deps.add(f"{match.group(1)}:{match.group(2)}:{match.group(3)}")
    return deps


def _check_sbom(name: str, data: bytes, artifact: str, version: str, expected: set[str] | None, problems: list[str]) -> None:
    try:
        sbom = json.loads(data)
    except ValueError as error:
        problems.append(f"{name}: kein JSON: {error}")
        return
    if sbom.get("bomFormat") != "CycloneDX":
        problems.append(f"{name}: keine CycloneDX-SBOM")
    component = (sbom.get("metadata") or {}).get("component") or {}
    if component.get("name") != artifact or component.get("version") != version:
        problems.append(f"{name}: beschreibt {component.get('name')} {component.get('version')}, erwartet {artifact} {version}")
    listed = set()
    for entry in sbom.get("components") or []:
        if not entry.get("version"):
            problems.append(f"{name}: Komponente {entry.get('group')}:{entry.get('name')} ohne Version")
        listed.add(f"{entry.get('group')}:{entry.get('name')}:{entry.get('version')}")
    if expected is not None and listed != expected:
        problems.append(
            f"{name}: Komponenten weichen von den Laufzeit-Abhängigkeiten ab; fehlen {sorted(expected - listed)}, "
            f"nicht zur Laufzeit {sorted(listed - expected)}"
        )


def check_primary(
    files: dict[str, bytes],
    config: dict,
    version: str,
    runtime_root: Path | None = None,
) -> list[str]:
    """Inhaltliche Prüfung der primären Dateien (ohne Signaturen und Prüfsummen)."""
    central = config["central"]
    problems: list[str] = []
    wanted = expected_files(central, version)
    for names in wanted.values():
        problems += [f"fehlt: {name}" for name in names if name not in files]
    unexpected = sorted(set(files) - {n for names in wanted.values() for n in names})
    if unexpected:
        problems.append(f"nicht erwartet (in central.modules aufnehmen, central.exclude oder maven.deploy.skip): {unexpected}")

    gp = group_path(central["namespace"])
    poms: dict[str, ET.Element] = {}
    for module in central["modules"]:
        artifact = module["artifactId"]
        data = files.get(f"{gp}/{artifact}/{version}/{artifact}-{version}.pom")
        if data is not None:
            try:
                poms[artifact] = ET.fromstring(data)
            except ET.ParseError:
                pass

    def parents_of(artifact: str) -> list[ET.Element]:
        chain, seen = [], {artifact}
        current = poms.get(artifact)
        while current is not None:
            parent_id = _text(current, "m:parent/m:artifactId")
            if not parent_id or parent_id in seen or parent_id not in poms:
                break
            seen.add(parent_id)
            current = poms[parent_id]
            chain.append(current)
        return chain

    for module in central["modules"]:
        artifact = module["artifactId"]
        base = f"{gp}/{artifact}/{version}/{artifact}-{version}"
        if f"{base}.pom" in files:
            _check_pom(f"{base}.pom", files[f"{base}.pom"], parents_of(artifact), config["license"], problems)
        if central["sbom"] and f"{base}-cyclonedx.json" in files:
            expected = None
            if runtime_root is not None:
                listing = runtime_root / module["path"] / "target" / "runtime-dependencies.txt"
                if listing.is_file():
                    expected = runtime_dependencies(listing)
                else:
                    problems.append(f"{listing}: fehlt (central.stage schreibt sie mit dependency:list)")
            _check_sbom(f"{base}-cyclonedx.json", files[f"{base}-cyclonedx.json"], artifact, version, expected, problems)
    for name, data in sorted(files.items()):
        if name.endswith(".jar"):
            _check_jar(name, data, version, config["license"], central["licenseInJars"], problems)
    return problems


def check_bundle(bundle: Path, config: dict, version: str, verify_home: Path | None = None) -> list[str]:
    """Bundle wie es hochgeladen wird: Inhalt, je Datei .asc/.md5/.sha1, Prüfsummen, optional Signaturen."""
    if not bundle.is_file():
        return [f"{bundle}: Bundle fehlt"]
    with zipfile.ZipFile(bundle) as archive:
        contents = {name: archive.read(name) for name in archive.namelist() if not name.endswith("/")}
    primary = {name: data for name, data in contents.items() if not name.endswith(SIDE_FILES)}
    problems = []
    for name, data in sorted(primary.items()):
        for side in (".asc", ".md5", ".sha1"):
            if name + side not in contents:
                problems.append(f"{name}: kein {side}")
        for side, algorithm in ((".md5", "md5"), (".sha1", "sha1")):
            if name + side in contents:
                stated = contents[name + side].decode("ascii", "replace").split()[:1]
                if stated != [hashlib.new(algorithm, data).hexdigest()]:
                    problems.append(f"{name}{side}: Prüfsumme passt nicht")
    problems += check_primary(primary, config, version)
    if verify_home is not None:
        with tempfile.TemporaryDirectory(prefix="fr-verify-") as work:
            for name, data in sorted(primary.items()):
                if name + ".asc" not in contents:
                    continue
                file = Path(work) / "file"
                signature = Path(work) / "file.asc"
                file.write_bytes(data)
                signature.write_bytes(contents[name + ".asc"])
                problem = gpg.verify(verify_home, file, signature)
                if problem:
                    problems.append(f"{name}.asc: Signatur ungültig: {problem}")
    return problems


def build_bundle(primary: dict[str, Path], key: gpg.Key, out: Path) -> int:
    """Signiert jede Datei, schreibt .md5/.sha1 und packt das Bundle. Gibt die Zahl der Dateien zurück."""
    with tempfile.TemporaryDirectory(prefix="fr-bundle-") as work:
        root = Path(work)
        entries: list[str] = []
        for rel, source in sorted(primary.items()):
            target = root / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
            data = target.read_bytes()
            gpg.sign(key, target)
            (root / f"{rel}.md5").write_text(hashlib.md5(data).hexdigest(), encoding="ascii")
            (root / f"{rel}.sha1").write_text(hashlib.sha1(data).hexdigest(), encoding="ascii")
            entries += [rel, f"{rel}.asc", f"{rel}.md5", f"{rel}.sha1"]
        out.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
            for rel in sorted(entries):
                archive.write(root / rel, rel)
    return len(primary)


# --- Central Portal ------------------------------------------------------------------------------


class PortalError(Exception):
    pass


class Portal:
    """Publisher-API des Central Portal (https://central.sonatype.org/publish/publish-portal-api/)."""

    WAITING = {"PENDING", "VALIDATING"}

    def __init__(self, user: str, token: str, base: str | None = None) -> None:
        self.base = (base or os.environ.get("CENTRAL_PORTAL_URL") or "https://central.sonatype.com").rstrip("/")
        self.auth = "Bearer " + base64.b64encode(f"{user}:{token}".encode()).decode()

    def _call(self, method: str, path: str, data: bytes | None = None, content_type: str | None = None) -> http.Response:
        headers = {"Authorization": self.auth}
        if content_type:
            headers["Content-Type"] = content_type
        try:
            return http.request(method, self.base + path, headers, data, timeout=300, attempts=3 if method == "GET" else 1)
        except http.HttpError as error:
            raise PortalError(f"Central Portal nicht erreichbar: {error}") from error

    def _expect(self, response: http.Response, what: str, ok: tuple[int, ...]) -> http.Response:
        if response.status in (401, 403):
            raise PortalError(
                f"{what}: HTTP {response.status}, das Portal lehnt die Zugangsdaten ab. MAVEN_CENTRAL_USERNAME und "
                "MAVEN_CENTRAL_TOKEN müssen Name und Passwort eines Portal-Benutzertokens sein (je ein eigenes Secret)"
            )
        if response.status not in ok:
            raise PortalError(f"{what}: HTTP {response.status} {response.text()}")
        return response

    def published(self, namespace: str, name: str, version: str) -> bool:
        query = urlencode({"namespace": namespace, "name": name, "version": version})
        response = self._expect(self._call("GET", f"/api/v1/publisher/published?{query}"), "Veröffentlichung prüfen", (200,))
        return bool((response.json() or {}).get("published"))

    def upload(self, bundle: Path, name: str, publishing_type: str) -> str:
        boundary = uuid.uuid4().hex
        body = (
            f'--{boundary}\r\nContent-Disposition: form-data; name="bundle"; filename="{bundle.name}"\r\n'
            "Content-Type: application/octet-stream\r\n\r\n"
        ).encode() + bundle.read_bytes() + f"\r\n--{boundary}--\r\n".encode()
        query = urlencode({"name": name, "publishingType": publishing_type})
        response = self._call("POST", f"/api/v1/publisher/upload?{query}", body, f"multipart/form-data; boundary={boundary}")
        deployment = self._expect(response, "Bundle hochladen", (200, 201)).body.decode().strip()
        if not deployment:
            raise PortalError("Central Portal hat keine Deployment-ID geliefert")
        return deployment

    def status(self, deployment: str) -> dict:
        response = self._call("POST", f"/api/v1/publisher/status?id={deployment}")
        return self._expect(response, f"Status von {deployment}", (200,)).json() or {}

    def drop(self, deployment: str) -> None:
        response = self._call("DELETE", f"/api/v1/publisher/deployment/{deployment}")
        self._expect(response, f"Deployment {deployment} verwerfen", (200, 204))


def publish(
    portal: Portal,
    bundle: Path,
    name: str,
    rehearsal: bool,
    sleep: Callable[[float], None] = time.sleep,
) -> str:
    """Lädt hoch und wartet. Release: AUTOMATIC bis PUBLISHED. Probelauf: USER_MANAGED bis VALIDATED, dann verwerfen.

    Gibt den Endzustand zurück; bei FAILED bricht es mit den Meldungen des Portals ab.
    """
    wait = int(os.environ.get("CENTRAL_WAIT_SECONDS", "3600"))
    poll = float(os.environ.get("CENTRAL_POLL_SECONDS", "10"))
    kind = "USER_MANAGED" if rehearsal else "AUTOMATIC"
    deployment = portal.upload(bundle, name, kind)
    info(f"Bundle {bundle.name} hochgeladen: Deployment {deployment} ({kind})")
    deadline = time.monotonic() + wait
    last = None
    while True:
        status = portal.status(deployment)
        state = status.get("deploymentState")
        if state != last:
            info(f"Deployment {deployment}: {state}")
            last = state
        if state == "FAILED":
            errors = json.dumps(status.get("errors", {}), indent=2, ensure_ascii=False)
            if rehearsal:
                try:
                    portal.drop(deployment)
                except PortalError as error:
                    warn(f"fehlgeschlagenes Deployment {deployment} nicht verworfen: {error}")
            fail(f"Central Portal lehnt Deployment {deployment} ab; nichts veröffentlicht. Meldungen des Portals:\n{errors}")
        if rehearsal and state == "VALIDATED":
            portal.drop(deployment)
            info(f"Probelauf: Deployment {deployment} hat die Validierung bestanden und ist verworfen; nichts veröffentlicht")
            return "VALIDATED"
        if not rehearsal and state == "PUBLISHED":
            info("veröffentlicht: " + ", ".join(status.get("purls") or []))
            return state
        allowed = Portal.WAITING | ({"VALIDATED", "PUBLISHING"} if not rehearsal else set())
        if state not in allowed:
            fail(f"Deployment {deployment}: unerwarteter Zustand {state!r}: {json.dumps(status)[:500]}")
        if time.monotonic() >= deadline:
            if state == "PUBLISHING":
                warn(f"Deployment {deployment} ist nach {wait} s noch PUBLISHING; die Validierung ist bestanden, es läuft von selbst zu Ende")
                return state
            fail(f"Deployment {deployment} ist nach {wait} s noch {state}; siehe https://central.sonatype.com/publishing/deployments")
        sleep(poll)


def released_in_repository(namespace: str, artifact: str, version: str) -> bool:
    """Ist die Version schon in Maven Central (repo1)? Nur 404 heißt nein; jede andere Antwort ist ein Fehler."""
    base = (os.environ.get("MAVEN_REPO_URL") or "https://repo1.maven.org/maven2").rstrip("/")
    url = f"{base}/{group_path(namespace)}/{artifact}/{version}/{artifact}-{version}.pom"
    try:
        response = http.request("HEAD", url, timeout=30, attempts=3)
    except http.HttpError as error:
        fail(f"Maven Central nicht erreichbar ({error}); Lauf wiederholen")
    if response.status == 200:
        return True
    if response.status == 404:
        return False
    fail(f"Maven Central antwortet {response.status} für {url}; Lauf wiederholen")
