"""Erster Schritt des Veröffentlichens, direkt nach der Freigabe und bevor irgendetwas hinausgeht:
Secrets, Schlüssel, Zugangsdaten und Ziele prüfen und alle Probleme auf einmal melden.

Fehler aus den ersten Releases, die das abfängt:
- ein Secret im Format "name:passwort" statt zweier Secrets (off-engine);
- ein Lesefehler der Registry, der als "nicht veröffentlicht" durchgeht (off-catalogue);
- Schlüssel und Passphrase, die nicht zusammenpassen.
"""

from __future__ import annotations

import re

from . import gpg
from .central import Portal, PortalError
from .github import GitHub, GitHubError
from .log import fail_all, info, warn
from .registry import RegistryError, Skopeo


def _secret_format(name: str, value: str) -> str | None:
    if not value:
        return (
            f"{name} ist leer: gehört als Secret in die Umgebung release (ein Repository- oder Organisations-Secret "
            "muss der Aufruf namentlich übergeben; secrets: inherit reicht nicht über die Grenze der Organisation)"
        )
    if value != value.strip():
        return f"{name} beginnt oder endet mit Leerraum oder Zeilenumbruch"
    if ":" in value:
        return f"{name} enthält ':'. Name und Passwort des Portal-Benutzertokens sind zwei Secrets (MAVEN_CENTRAL_USERNAME, MAVEN_CENTRAL_TOKEN), nicht 'name:passwort' in einem"
    if re.search(r"\s", value):
        return f"{name} enthält Leerraum"
    return None


def run(config: dict, mode: str, version: str, commit: str, env: dict[str, str]) -> None:
    problems: list[str] = []
    gh = GitHub(token=env.get("GITHUB_TOKEN", ""))

    tag = f"v{version}"
    try:
        tagged = gh.tag_commit(tag)
        if tagged is None:
            problems.append(f"Tag {tag} gibt es nicht (mehr)")
        elif tagged != commit:
            problems.append(f"Tag {tag} zeigt jetzt auf {tagged}, gebaut wurde {commit}; Tags werden nie verschoben")
    except GitHubError as error:
        problems.append(f"Tag {tag} nicht lesbar: {error}")

    central = config.get("central")
    if central:
        user = env.get("MAVEN_CENTRAL_USERNAME", "")
        token = env.get("MAVEN_CENTRAL_TOKEN", "")
        format_problems = [p for p in (_secret_format("MAVEN_CENTRAL_USERNAME", user), _secret_format("MAVEN_CENTRAL_TOKEN", token)) if p]
        problems += format_problems
        if not format_problems:
            module = central["modules"][0]["artifactId"]
            try:
                published = Portal(user, token).published(central["namespace"], module, version)
                info(f"Central Portal: Zugangsdaten gültig; {module} {version} {'ist schon veröffentlicht' if published else 'ist noch nicht veröffentlicht'}")
            except PortalError as error:
                problems.append(str(error))
        with gpg.temp_home() as home:
            try:
                key = gpg.import_key(home, env.get("GPG_PRIVATE_KEY", ""), env.get("GPG_PASSPHRASE", ""))
                gpg.check_passphrase(key)
                info(f"Signierschlüssel {key.fingerprint}: importiert, Testsignatur mit der Passphrase gültig")
            except gpg.GpgError as error:
                problems.append(f"Signierschlüssel: {error} (Secrets GPG_PRIVATE_KEY, GPG_PASSPHRASE)")

    image = config.get("image")
    if image:
        target = image["rehearsal"] if mode == "rehearsal" else image["name"]
        skopeo = Skopeo(env.get("REGISTRY_USER", ""), env.get("REGISTRY_TOKEN", ""), github=gh)
        try:
            existing = skopeo.digest(target, version)
            info(f"Registry: {target} lesbar; {version} {'existiert schon: ' + existing if existing else 'ist frei'}")
        except RegistryError as error:
            problems.append(f"Registry {target}: {error}. Die Aufrufer-Workflow braucht permissions: packages: write")

    app_id = env.get("RELEASE_APP_CLIENT_ID", "")
    app_key = env.get("RELEASE_APP_PRIVATE_KEY", "")
    if bool(app_id) != bool(app_key):
        problems.append("RELEASE_APP_CLIENT_ID und RELEASE_APP_PRIVATE_KEY nur zusammen setzen (GitHub App für den Snapshot-PR)")
    elif not app_id and mode in ("release", "rehearsal"):
        # Auch im Probelauf: er soll zeigen, ob die App beim echten Release ankommt
        warn(
            "keine GitHub App für den Snapshot-PR (RELEASE_APP_CLIENT_ID, RELEASE_APP_PRIVATE_KEY): der PR wird mit dem "
            "GITHUB_TOKEN geöffnet, seine Checks starten erst, wenn jemand den Branch unter eigenem Konto neu pusht "
            "(Schließen und wieder Öffnen startet keine Workflows, die nur auf push laufen). Sind die Secrets gesetzt, "
            "muss der Aufruf sie namentlich übergeben: secrets: inherit reicht nicht über die Grenze der Organisation"
        )

    fail_all(problems, "Vorprüfung fehlgeschlagen, nichts veröffentlicht")
    info("Vorprüfung bestanden")
