"""Erster Job der Build-Stufe: Release, Probelauf oder Trockenlauf, und alle Prüfungen vor dem Build.

- Tag vX.Y.Z: Release. Tag vX.Y.Z-rc.N: Probelauf. Jeder andere Tag bricht ab, bevor etwas gebaut wird.
- Für Release und Probelauf: der Commit des Tags liegt auf dem Standard-Branch, die Version ist noch
  nicht veröffentlicht (GitHub Release, Image-Tag, Maven Central), die GitHub-Umgebung verlangt eine
  Freigabe. Alle Probleme kommen auf einmal.
- pull_request, workflow_dispatch und (mit dry-run: true) push auf einen Branch: Trockenlauf.
"""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

from . import central, pom, versions
from .github import GitHub, GitHubError
from .log import fail, info, notice, warn
from .registry import RegistryError, Skopeo


def _git(root: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=root, capture_output=True, text=True)


def environment_problems(gh: GitHub, name: str) -> list[str]:
    """Die Umgebung existiert und hat mindestens eine Pflicht-Freigabe. Sonst legte GitHub sie beim
    ersten Gebrauch ohne Schutz an, und es würde ohne Freigabe veröffentlicht."""
    how = (
        f"Einrichten unter Settings → Environments: Umgebung '{name}', 'Required reviewers' mit dem Maintainer, "
        "'Deployment branches and tags' nur Tags 'v*'. Dann den Lauf wiederholen"
    )
    try:
        environment = gh.environment(name)
    except GitHubError as error:
        return [f"Umgebung '{name}' nicht lesbar ({error}); die Aufrufer-Workflow braucht permissions: actions: read"]
    if environment is None:
        return [f"die Umgebung '{name}' gibt es nicht. {how}"]
    reviewers = []
    for rule in environment.get("protection_rules") or []:
        if rule.get("type") == "required_reviewers":
            for entry in rule.get("reviewers") or []:
                reviewer = entry.get("reviewer") or {}
                reviewers.append(reviewer.get("login") or reviewer.get("slug") or "?")
    if not reviewers:
        return [f"die Umgebung '{name}' hat keine Pflicht-Freigabe (required reviewers). {how}"]
    info(f"Umgebung '{name}': Freigabe durch {', '.join(reviewers)}")
    if environment.get("deployment_branch_policy") is None:
        warn(f"Umgebung '{name}': jeder Branch und Tag darf sie benutzen; auf Tags 'v*' beschränken")
    return []


def ref_pattern(pattern: str) -> re.Pattern[str]:
    """Muster eines Regelsatzes (fnmatch wie bei GitHub): '*' ohne '/', '**' auch über '/', '?' ein Zeichen."""
    out, i = "", 0
    while i < len(pattern):
        if pattern.startswith("**", i):
            out, i = out + ".*", i + 2
        elif pattern[i] == "*":
            out, i = out + "[^/]*", i + 1
        elif pattern[i] == "?":
            out, i = out + "[^/]", i + 1
        else:
            out, i = out + re.escape(pattern[i]), i + 1
    return re.compile(out + r"\Z")


def _ruleset_covers(ruleset: dict, ref: str) -> bool:
    condition = (ruleset.get("conditions") or {}).get("ref_name") or {}

    def matches(pattern: str) -> bool:
        if pattern == "~ALL":
            return True
        if pattern.startswith("~"):  # ~DEFAULT_BRANCH gilt nur für Branches
            return False
        return bool(ref_pattern(pattern).match(ref))

    return any(matches(p) for p in condition.get("include") or []) and not any(
        matches(p) for p in condition.get("exclude") or []
    )


def _protects(types: set) -> bool:
    return "deletion" in types and bool(types & {"update", "non_fast_forward"})


def tag_rules_check(gh: GitHub, tag: str = "v1.0.0") -> None:
    """Warnung, wenn keine aktive Tag-Regel ohne Ausnahme den Tag vor Verschieben und Löschen schützt
    (ohne Tag, etwa im Befehl `environment`: ein beispielhafter Release-Tag).

    Alle Regelsätze zählen, ihre Regeln addieren sich (wie bei GitHub); die Reihenfolge der API spielt keine Rolle.
    Muster werden gegen den Tag selbst geprüft, mit include und exclude."""
    try:
        rulesets = gh.rulesets()
    except GitHubError as error:
        notice(f"Regelsätze nicht lesbar ({error}); Tag-Schutz nicht geprüft")
        return
    ref = f"refs/tags/{tag}"
    covering = [
        r for r in rulesets
        if r.get("target") == "tag" and r.get("enforcement") == "active" and _ruleset_covers(r, ref)
    ]

    def types(selection: list[dict]) -> set:
        return {rule.get("type") for r in selection for rule in r.get("rules") or []}

    strict = [r for r in covering if not r.get("bypass_actors")]
    if _protects(types(strict)):
        info(f"Tag-Schutz: {tag} lässt sich nicht verschieben oder löschen ({', '.join(repr(r.get('name')) for r in strict)})")
        return
    if _protects(types(covering)):
        loose = [f"'{r.get('name')}'" for r in covering if r.get("bypass_actors")]
        which = f"Tag-Regel {loose[0]} hat" if len(loose) == 1 else f"Tag-Regeln {', '.join(loose)} haben"
        warn(f"{which} Ausnahmen (bypass), und keine Regel ohne Ausnahme schützt {tag}; Release-Tags sollen sich nie verschieben lassen")
        return
    warn(
        f"keine aktive Tag-Regel gefunden, die {tag} vor Verschieben und Löschen schützt "
        "(Settings → Rules → Rulesets: Ziel Tags, refs/tags/v*, 'Restrict updates' und 'Restrict deletions', ohne Bypass)"
    )


def released_problems(config: dict, mode: str, version: str, gh: GitHub, skopeo: Skopeo) -> list[str]:
    problems = []
    tag = f"v{version}"
    try:
        if gh.published_release(tag):
            problems.append(f"Version {version} ist veröffentlicht (GitHub Release {tag}). Neue Version taggen; Tags werden nie verschoben")
    except GitHubError as error:
        problems.append(f"nicht prüfbar, ob das GitHub Release {tag} existiert: {error}; Lauf wiederholen")
    image = config.get("image")
    if image:
        target = image["rehearsal"] if mode == "rehearsal" else image["name"]
        try:
            if skopeo.digest(target, version) is not None:
                problems.append(
                    f"Version {version} ist veröffentlicht (Image-Tag {target}:{version}). Neue Version taggen. "
                    "Nach einem Fehler beim Veröffentlichen stattdessen im ursprünglichen Lauf 'Re-run failed jobs'"
                )
        except RegistryError as error:
            problems.append(f"nicht prüfbar, ob {target}:{version} existiert: {error}; Lauf wiederholen")
    module = next((m for m in (config.get("central") or {}).get("modules", [])), None)
    if module and mode == "release":
        if central.released_in_repository(config["central"]["namespace"], module["artifactId"], version):
            problems.append(f"Version {version} ist auf Maven Central ({module['artifactId']}). Neue Version taggen")
    return problems


def resolve(config: dict, root: Path, env: dict[str, str] | None = None) -> dict[str, str]:
    env = dict(os.environ if env is None else env)
    event = env.get("GITHUB_EVENT_NAME", "")
    dry_input = env.get("INPUT_DRY_RUN", "").strip().lower()
    version_input = env.get("INPUT_VERSION", "").strip()
    default_branch = env.get("DEFAULT_BRANCH", "").strip() or "main"
    changelog = "warn"

    if event == "push" and env.get("GITHUB_REF_TYPE") == "tag":
        tag = env.get("GITHUB_REF_NAME", "")
        kind = versions.classify_tag(tag)
        if kind is None:
            fail(f"Tag '{tag}' ist weder vX.Y.Z (Release) noch vX.Y.Z-rc.N (Probelauf); es wird nichts gebaut")
        mode, version = kind
        if mode == "release":
            changelog = "strict"
    elif event == "push":
        if dry_input != "true":
            fail(f"auf Branch {env.get('GITHUB_REF_NAME', '?')} nur als Trockenlauf (dry-run: true); ein Release startet mit einem Tag vX.Y.Z")
        mode, version = "dry-run", ""
    elif event == "workflow_dispatch":
        if dry_input == "false":
            fail("ein manueller Lauf ist nur ein Trockenlauf; ein Release startet mit einem Tag vX.Y.Z auf dem Standard-Branch")
        mode, version = "dry-run", ""
    elif event in ("pull_request", "merge_group"):
        mode, version = "dry-run", ""
    else:
        fail(f"Ereignis '{event}' wird nicht unterstützt")

    if mode == "dry-run":
        if version_input:
            version, changelog = version_input, "strict"
        else:
            version = pom.project_version(root).removesuffix("-SNAPSHOT")
    versions.require_build_version(version)

    commit = _git(root, "rev-parse", "HEAD^{commit}").stdout.strip()
    if not re.fullmatch(r"[0-9a-f]{40}", commit):
        fail("Commit des Checkouts nicht lesbar")

    if mode != "dry-run":
        problems: list[str] = []
        remote = f"origin/{default_branch}"
        if _git(root, "rev-parse", "--verify", "--quiet", remote).returncode != 0:
            problems.append(f"{remote} fehlt im Checkout (fetch-depth: 0), der Tag ist nicht prüfbar")
        elif _git(root, "merge-base", "--is-ancestor", commit, remote).returncode != 0:
            problems.append(f"Tag v{version} zeigt auf {commit}, der nicht auf {default_branch} liegt; getaggt wird nur auf {default_branch}")
        gh = GitHub(token=env.get("GITHUB_TOKEN", ""))
        skopeo = Skopeo(env.get("REGISTRY_USER", ""), env.get("REGISTRY_TOKEN", ""), github=gh)
        problems += released_problems(config, mode, version, gh, skopeo)
        problems += environment_problems(gh, config["environment"])
        if problems:
            fail(f"{'Release' if mode == 'release' else 'Probelauf'} {version} abgebrochen, bevor etwas gebaut ist ({len(problems)}):\n  - " + "\n  - ".join(problems))
        tag_rules_check(gh, f"v{version}")

    image = config.get("image")
    target = ""
    if image and mode != "dry-run":
        target = image["rehearsal"] if mode == "rehearsal" else image["name"]
    label = {"release": "Release", "rehearsal": "Probelauf", "dry-run": "Trockenlauf"}[mode]
    info(f"{label} {version}, Commit {commit}, CHANGELOG {changelog}")
    return {
        "version": version,
        "mode": mode,
        "dry-run": "true" if mode == "dry-run" else "false",
        "changelog": changelog,
        "commit": commit,
        "image": target,
    }
