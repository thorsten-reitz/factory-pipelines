"""Registry-Zugriff mit skopeo.

Regel: Ein Lesefehler ist ein Fehler. Nur eine echte 404-Antwort der Registry (skopeo endet mit 2 und
meldet "not found") oder einer der 404-Codes "manifest unknown"/"name unknown" bedeutet "nicht
veröffentlicht". Bei GHCR kommt hinzu: für
ein Paket, das es noch nicht gibt, antwortet GHCR womöglich mit "denied". Dann fragt der Client die
Paket-API von GitHub; nur deren 404 für Organisation und Nutzer bedeutet "nicht veröffentlicht".

FACTORY_RELEASE_SKOPEO ersetzt den Befehl (Tests).
"""

from __future__ import annotations

import base64
import contextlib
import hashlib
import json
import os
import re
import shlex
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Iterator

from .log import info, warn

# Die 404-Fehlercodes der Distribution-Spezifikation; "not found" allein zählt nur mit Exit 2 von skopeo
EXPLICIT_404 = re.compile(r"manifest unknown|name unknown", re.I)
NOT_FOUND = re.compile(r"not found", re.I)
DENIED = re.compile(r"denied|unauthorized|authentication required|status 40[13]|\b40[13]\b", re.I)


class RegistryError(Exception):
    def __init__(self, message: str, denied: bool = False) -> None:
        super().__init__(message)
        self.denied = denied


def split_image(image: str) -> tuple[str, str]:
    """("ghcr.io", "org/name") aus "ghcr.io/org/name"; Tag oder Digest sind nicht erlaubt."""
    host, _, repository = image.partition("/")
    if not host or not repository or "@" in image or ":" in repository:
        raise ValueError(f"'{image}' ist nicht <Registry>/<Repository> ohne Tag und Digest")
    return host, repository


def is_local(image: str) -> bool:
    host = image.split("/", 1)[0]
    return host.startswith("localhost") or host.startswith("127.0.0.1")


class Skopeo:
    def __init__(self, user: str = "", password: str = "", github=None) -> None:
        self.command = shlex.split(os.environ.get("FACTORY_RELEASE_SKOPEO", "skopeo"))
        self.delay = float(os.environ.get("FACTORY_RELEASE_RETRY_DELAY", "3"))
        self.user = user
        self.password = password
        self.github = github

    @contextlib.contextmanager
    def _auth(self, image: str) -> Iterator[list[str]]:
        """--authfile mit den Zugangsdaten, damit das Token in keiner Befehlszeile steht."""
        if not self.password:
            yield []
            return
        host = image.split("/", 1)[0]
        with tempfile.TemporaryDirectory(prefix="fr-auth-") as work:
            path = Path(work) / "auth.json"
            token = base64.b64encode(f"{self.user or 'token'}:{self.password}".encode()).decode()
            path.write_text(json.dumps({"auths": {host: {"auth": token}}}), encoding="utf-8")
            os.chmod(path, 0o600)
            yield ["--authfile", str(path)]

    def _tls(self, *refs: str) -> list[str]:
        args = []
        for flag, ref in refs:
            if ref.startswith("docker://") and is_local(ref.removeprefix("docker://")):
                args.append(f"--{flag}tls-verify=false")
        return args

    def run(self, args: list[str], image: str) -> subprocess.CompletedProcess:
        with self._auth(image) as auth:
            full = [*self.command, *args[:1], *auth, *args[1:]]
            return subprocess.run(full, capture_output=True)

    def _read(self, args: list[str], image: str, what: str) -> subprocess.CompletedProcess | None:
        """Lesender Aufruf; None bei 404, RegistryError sonst. Wiederholt vorübergehende Fehler."""
        last = ""
        for attempt in range(3):
            done = self.run(args, image)
            stderr = done.stderr.decode("utf-8", "replace").strip()
            if done.returncode == 0:
                return done
            if EXPLICIT_404.search(stderr) or (done.returncode == 2 and NOT_FOUND.search(stderr)):
                return None
            if DENIED.search(stderr):
                raise RegistryError(f"{what}: Zugriff verweigert ({stderr[-300:]})", denied=True)
            last = stderr[-300:] or f"Exit {done.returncode}"
            if attempt < 2:
                time.sleep(self.delay * (attempt + 1))
        raise RegistryError(f"{what}: {last}")

    def _missing_on_ghcr(self, image: str, error: RegistryError) -> bool:
        """Bei "denied" auf GHCR: gibt es das Paket laut Paket-API gar nicht?"""
        host, repository = split_image(image)
        if host != "ghcr.io" or self.github is None:
            return False
        owner, _, package = repository.partition("/")
        try:
            exists = self.github.container_package_exists(owner, package)
        except Exception as api_error:  # noqa: BLE001 - jede Antwort außer 404 ist hier ein Fehler
            raise RegistryError(f"{error}; Paket-API: {api_error}", denied=True) from api_error
        if exists:
            return False
        info(f"{image}: GHCR verweigert das Lesen, das Paket gibt es laut Paket-API noch nicht")
        return True

    def raw(self, ref: str) -> bytes | None:
        """Manifest bzw. Index (roh) von <image>:<tag> oder <image>@<digest>; None bei 404."""
        image = re.split(r"[:@](?=[^/]*$)", ref, maxsplit=1)[0]
        docker = f"docker://{ref}"
        try:
            done = self._read(["inspect", *self._tls(("", docker)), "--raw", docker], image, ref)
        except RegistryError as error:
            if error.denied and self._missing_on_ghcr(image, error):
                return None
            raise
        return None if done is None else done.stdout

    def digest(self, image: str, tag: str) -> str | None:
        """Digest des Manifests oder Index, auf das der Tag zeigt; None, wenn der Tag nicht existiert."""
        body = self.raw(f"{image}:{tag}")
        return None if body is None else "sha256:" + hashlib.sha256(body).hexdigest()

    def tags(self, image: str) -> list[str]:
        """Alle Tags; leer, wenn es das Repository nicht gibt."""
        docker = f"docker://{image}"
        try:
            done = self._read(["list-tags", *self._tls(("", docker)), docker], image, f"Tags von {image}")
        except RegistryError as error:
            if error.denied and self._missing_on_ghcr(image, error):
                return []
            raise
        if done is None:
            return []
        try:
            return list(json.loads(done.stdout).get("Tags") or [])
        except ValueError as error:
            raise RegistryError(f"Tags von {image}: Antwort ist kein JSON: {error}") from error

    def labels(self, ref: str, platform: str) -> dict[str, str]:
        """Labels der Image-Konfiguration für eine Plattform (linux/amd64)."""
        os_name, _, arch = platform.partition("/")
        image = re.split(r"[:@](?=[^/]*$)", ref, maxsplit=1)[0]
        docker = f"docker://{ref}"
        args = ["inspect", *self._tls(("", docker)), "--override-os", os_name, "--override-arch", arch, docker]
        done = self._read(args, image, f"{ref} ({platform})")
        if done is None:
            raise RegistryError(f"{ref} ({platform}) gibt es nicht")
        return json.loads(done.stdout).get("Labels") or {}

    def copy(self, source: str, target: str) -> None:
        """Kopiert alle Plattformen unverändert (Digests bleiben erhalten)."""
        image = target.removeprefix("docker://")
        image = re.split(r"[:@](?=[^/]*$)", image, maxsplit=1)[0]
        args = ["copy", "--all", "--preserve-digests", "--retry-times", "3"]
        args += self._tls(("src-", source), ("dest-", target))
        done = self.run([*args, source, target], image)
        if done.returncode != 0:
            raise RegistryError(f"Kopieren nach {target}: {done.stderr.decode('utf-8', 'replace').strip()[-500:]}")


def publish_action(existing: str | None, tested: str) -> str:
    """'push', wenn der Tag frei ist; 'skip', wenn er schon den getesteten Digest hat; sonst 'refuse'."""
    if existing is None:
        return "push"
    return "skip" if existing == tested else "refuse"


def warn_if_public_unknown(image: str) -> None:
    if image.startswith("ghcr.io/"):
        warn(
            f"Nach dem ersten Release: Paket {image.split('/')[-1]} öffentlich machen "
            "(Organisation → Packages → Package settings → Change visibility), falls es öffentlich sein soll"
        )
