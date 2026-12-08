"""GPG in einem eigenen, temporären GPG-Home: Wegwerf-Schlüssel (Trockenlauf) oder der Signier-
Unterschlüssel aus GPG_PRIVATE_KEY (Release). Das Home wird nach Gebrauch gelöscht; die Passphrase
geht über stdin an gpg, nie über die Befehlszeile.
"""

from __future__ import annotations

import contextlib
import os
import secrets
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator

from .log import fail, warn


class GpgError(Exception):
    pass


@dataclass
class Key:
    home: Path
    passphrase: str
    fingerprint: str
    primary_secret: bool


def _gpg(home: Path, *args: str, stdin: bytes | None = None) -> subprocess.CompletedProcess:
    if shutil.which("gpg") is None:
        fail("gpg ist nicht installiert")
    return subprocess.run(
        ["gpg", "--homedir", str(home), "--batch", "--no-tty", *args],
        input=stdin,
        capture_output=True,
    )


@contextlib.contextmanager
def temp_home() -> Iterator[Path]:
    base = os.environ.get("RUNNER_TEMP") or None
    # kurzer Pfad: der Socket des gpg-agent darf nicht zu lang werden
    home = Path(tempfile.mkdtemp(prefix="fr-gpg-", dir=base))
    os.chmod(home, 0o700)
    try:
        yield home
    finally:
        subprocess.run(["gpgconf", "--homedir", str(home), "--kill", "gpg-agent"], capture_output=True)
        shutil.rmtree(home, ignore_errors=True)


def _listing(home: Path) -> list[list[str]]:
    done = _gpg(home, "--with-colons", "--list-secret-keys")
    return [line.split(":") for line in done.stdout.decode("utf-8", "replace").splitlines()]


def describe(home: Path, passphrase: str) -> Key:
    records = _listing(home)
    fingerprint = next((r[9] for r in records if r[0] == "fpr"), "")
    if not fingerprint:
        raise GpgError("kein geheimer Schlüssel vorhanden")
    sec = next((r for r in records if r[0] == "sec"), None)
    # Feld 15 des sec-Eintrags ist "#", wenn nur ein Stummel des Hauptschlüssels da ist (nur Unterschlüssel)
    primary_secret = sec is not None and (len(sec) < 15 or sec[14] != "#")
    can_sign = any(
        (r[0] == "ssb" and len(r) > 11 and "s" in r[11]) or (r[0] == "sec" and primary_secret and len(r) > 11 and "s" in r[11])
        for r in records
    )
    if not can_sign:
        raise GpgError("kein Schlüssel zum Signieren (Fähigkeit s) vorhanden")
    return Key(home, passphrase, fingerprint, primary_secret)


def throwaway(home: Path) -> Key:
    passphrase = secrets.token_hex(24)
    done = _gpg(
        home,
        "--pinentry-mode", "loopback", "--passphrase-fd", "0",
        "--quick-generate-key", "factory-pipelines dry run (throwaway, not a release key) <dry-run@invalid>",
        "ed25519", "sign", "1d",
        stdin=passphrase.encode(),
    )
    if done.returncode != 0:
        raise GpgError(f"Wegwerf-Schlüssel nicht erzeugt: {done.stderr.decode('utf-8', 'replace').strip()}")
    return describe(home, passphrase)


def import_key(home: Path, armored: str, passphrase: str) -> Key:
    if not armored.strip():
        raise GpgError("GPG_PRIVATE_KEY ist leer")
    if "BEGIN PGP PRIVATE KEY BLOCK" not in armored:
        raise GpgError("GPG_PRIVATE_KEY ist kein ASCII-armierter geheimer Schlüssel (-----BEGIN PGP PRIVATE KEY BLOCK-----)")
    done = _gpg(home, "--import", stdin=armored.encode())
    if done.returncode != 0 and b"secret keys imported" not in done.stderr:
        raise GpgError(f"GPG_PRIVATE_KEY nicht importierbar: {done.stderr.decode('utf-8', 'replace').strip()[-300:]}")
    key = describe(home, passphrase)
    if key.primary_secret:
        warn(
            f"GPG_PRIVATE_KEY enthält den geheimen Hauptschlüssel {key.fingerprint}, nicht nur den "
            "Signier-Unterschlüssel. In die CI gehört nur der Unterschlüssel (gpg --export-secret-subkeys <id>!)"
        )
    return key


def sign(key: Key, path: Path) -> Path:
    target = path.with_name(path.name + ".asc")
    done = _gpg(
        key.home,
        "--pinentry-mode", "loopback", "--passphrase-fd", "0",
        "--armor", "--detach-sign", "--yes", "--output", str(target), str(path),
        stdin=key.passphrase.encode(),
    )
    if done.returncode != 0:
        raise GpgError(f"{path.name} nicht signiert: {done.stderr.decode('utf-8', 'replace').strip()[-300:]}")
    return target


def verify(home: Path, path: Path, signature: Path) -> str | None:
    """None, wenn die Signatur gültig ist, sonst die Meldung von gpg."""
    done = _gpg(home, "--verify", str(signature), str(path))
    return None if done.returncode == 0 else done.stderr.decode("utf-8", "replace").strip()[-300:]


def check_passphrase(key: Key) -> None:
    """Signiert einen Testtext und prüft die Signatur: Schlüssel und Passphrase passen zusammen."""
    with tempfile.TemporaryDirectory(prefix="fr-sig-") as work:
        probe = Path(work) / "probe.txt"
        probe.write_text("factory-pipelines release preflight\n", encoding="utf-8")
        signature = sign(key, probe)
        problem = verify(key.home, probe, signature)
        if problem:
            raise GpgError(f"Testsignatur ungültig: {problem}")
