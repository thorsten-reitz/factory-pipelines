"""Befehle der Release-Workflows. Aufruf: python3 java-release/release.py [--project DIR] <Befehl> ...

Ergebnisse: $GITHUB_OUTPUT (außerhalb von Actions key=value auf stdout). Meldungen: stderr.
Exit 1 mit ::error:: bei jedem Fehler, Exit 2 bei falschem Aufruf.
"""

from __future__ import annotations

import argparse
import datetime
import json
import os
import re
import shutil
import sys
from pathlib import Path

from . import (
    build,
    central,
    changelog,
    config as config_module,
    files,
    ghrelease,
    gpg,
    image,
    jars,
    mode as mode_module,
    notes,
    pom,
    preflight,
    snapshot,
    versions,
)
from .github import GitHub, GitHubError
from .log import Failure, error, fail, fail_all, info, notice, summary, warn, write_outputs
from .registry import RegistryError, Skopeo, publish_action

ARCHIVE = "image-oci.tar"
ARCHIVE_REF = "image"


class Context:
    def __init__(self, args: argparse.Namespace) -> None:
        self.root = Path(args.project).resolve()
        path = Path(args.config)
        self.config_path = path if path.is_absolute() else self.root / path
        self._config: dict | None = None

    @property
    def config(self) -> dict:
        if self._config is None:
            self._config = config_module.load(self.config_path)
        return self._config


def _env(*names: str) -> dict[str, str]:
    return {name: os.environ.get(name, "") for name in names}


# --- Build-Stufe --------------------------------------------------------------------------------


def cmd_prepare(ctx: Context, args: argparse.Namespace) -> None:
    config = ctx.config
    result = mode_module.resolve(config, ctx.root)
    img = config.get("image")
    outputs = {
        **result,
        "name": config["name"],
        "environment": config["environment"],
        "java": json.dumps(config["java"]),
        "primary-java": config["java"][0],
        "central": "true" if config.get("central") else "false",
        "jar": "true" if config.get("jar") else "false",
        "image-enabled": "true" if img else "false",
        "image-name": img["name"] if img else "",
        "platforms": ",".join(img["platforms"]) if img else "",
        "multi-platform": "true" if img and len(img["platforms"]) > 1 else "false",
        "context": img["context"] if img else "",
        "dockerfile": img["dockerfile"] if img else "",
        "scan": "true" if img and img["scan"] else "false",
        "local-image": "localhost:5000/" + img["name"].rsplit("/", 1)[-1] if img else "",
        "files": "true" if config.get("jar") or config["assets"] else "false",
        "jar-asset": config["jar"]["asset"].replace("{version}", result["version"]) if config.get("jar") else "",
        "jar-sbom": files.jar_sbom_name(config["jar"]["asset"].replace("{version}", result["version"]))
        if config.get("jar") and config["jar"].get("sbom") else "",
    }
    write_outputs(outputs)
    label = {"release": "Release", "rehearsal": "Probelauf", "dry-run": "Trockenlauf"}[result["mode"]]
    summary(f"### {label} {result['version']}\n\nCommit `{result['commit']}`" + (f", Image-Ziel `{result['image']}`" if result["image"] else ""))


def cmd_set_version(ctx: Context, args: argparse.Namespace) -> None:
    pom.set_version(ctx.root, args.version, args.timestamp)


def cmd_check_version(ctx: Context, args: argparse.Namespace) -> None:
    versions.require_build_version(args.version)
    fail_all(pom.version_problems(ctx.root, args.version), "Versionsprüfung fehlgeschlagen")
    info(f"POMs: jedes POM hat Version {args.version}, keines nennt eine SNAPSHOT-Version")
    path = ctx.root / ctx.config["changelog"]
    found = changelog.read(path)
    if args.version in found:
        info(f"{path.name}: Abschnitt [{args.version}] vorhanden")
    elif args.changelog == "warn":
        warn(f"{path.name} hat keinen Abschnitt [{args.version}] (Trockenlauf; ein Release bricht ohne ihn ab)")
    else:
        fail(f"{path.name} hat keinen Abschnitt '## [{args.version}]'; er gehört in den PR, der das Release vorbereitet")


def cmd_check_jars(ctx: Context, args: argparse.Namespace) -> None:
    fail_all(jars.problems(ctx.config, ctx.root, args.version), "JAR-Prüfung fehlgeschlagen")


def cmd_run(ctx: Context, args: argparse.Namespace) -> None:
    config = ctx.config
    if args.kind == "checks":
        commands = config["checks"]
    elif args.kind == "verify":
        commands = [config["build"]["verify"]]
    else:
        test = (config.get("image") or {}).get("test")
        commands = [test] if test else []
    env = {"VERSION": args.version, "COMMIT": args.commit, "MODE": args.mode}
    if args.image:
        env["IMAGE"] = args.image
    if not commands:
        info(f"nichts konfiguriert für {args.kind}")
    build.run_commands(commands, ctx.root, env)


def cmd_reproducible(ctx: Context, args: argparse.Namespace) -> None:
    command = ctx.config["build"]["reproducible"]
    if not command.strip():
        notice("build.reproducible ist leer: Reproduzierbarkeit nicht geprüft")
        return
    required = jars.jar_paths(ctx.config, ctx.root, args.version)
    build.reproducible(ctx.root, command, {"VERSION": args.version}, required)


def cmd_stage(ctx: Context, args: argparse.Namespace) -> None:
    config = ctx.config
    if not config.get("central"):
        fail("keine Konfiguration \"central\"")
    out = Path(args.out).resolve()
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    build.run_command(config["central"]["stage"], ctx.root, {"STAGING": out.as_posix(), "VERSION": args.version}, "Artefakte ablegen (central.stage)")
    primary, skipped = central.collect(out, config["central"])
    for rel in skipped:
        info(f"ausgelassen (central.exclude): {rel}")
    contents = {rel: path.read_bytes() for rel, path in primary.items()}
    fail_all(central.check_primary(contents, config, args.version, ctx.root), "Prüfung der Central-Artefakte fehlgeschlagen")
    for rel in skipped:
        (out / rel).unlink()
    info(f"Central-Artefakte geprüft: {len(primary)} Dateien (Vollständigkeit, POM-Metadaten, SBOMs, JARs mit Implementation-Version {args.version})")
    write_outputs({"files": str(len(primary))})


def cmd_bundle(ctx: Context, args: argparse.Namespace) -> None:
    config = ctx.config
    primary, skipped = central.collect(Path(args.staging), config["central"])
    if skipped:
        fail(f"im Staging liegen ausgeschlossene Dateien: {skipped}")
    out = Path(args.out)
    with gpg.temp_home() as home:
        try:
            if args.throwaway:
                key = gpg.throwaway(home)
                info(f"Wegwerf-Schlüssel {key.fingerprint} (nur dieser Lauf, nicht der Release-Schlüssel)")
            else:
                key = gpg.import_key(home, os.environ.get("GPG_PRIVATE_KEY", ""), os.environ.get("GPG_PASSPHRASE", ""))
            count = central.build_bundle(primary, key, out)
        except gpg.GpgError as problem:
            fail(f"Signieren: {problem}")
        fail_all(central.check_bundle(out, config, args.version, verify_home=home), "Bundle-Prüfung fehlgeschlagen")
    info(f"Bundle {out}: {count} Dateien, je mit .asc, .md5 und .sha1; Signaturen gültig")
    write_outputs({"bundle": str(out), "files": str(count)})


def cmd_central_publish(ctx: Context, args: argparse.Namespace) -> None:
    config = ctx.config
    c = config["central"]
    portal = central.Portal(os.environ.get("MAVEN_CENTRAL_USERNAME", ""), os.environ.get("MAVEN_CENTRAL_TOKEN", ""))
    rehearsal = args.mode == "rehearsal"
    first = c["modules"][0]["artifactId"]
    try:
        if not rehearsal and portal.published(c["namespace"], first, args.version):
            notice(f"{c['namespace']}:{first}:{args.version} ist schon veröffentlicht (Wiederholung); nicht erneut hochgeladen")
            write_outputs({"state": "PUBLISHED"})
            return
        state = central.publish(portal, Path(args.bundle), f"{config['name']} {args.version}", rehearsal)
    except central.PortalError as problem:
        fail(str(problem))
    write_outputs({"state": state})
    summary(f"### Maven Central\n\n{'Probelauf: validiert und verworfen' if rehearsal else 'Zustand ' + state}")


def cmd_release_files(ctx: Context, args: argparse.Namespace) -> None:
    names = files.release_files(ctx.config, ctx.root, args.version, args.commit, args.mode, Path(args.out))
    write_outputs({"files": json.dumps(names)})


# --- Image ---------------------------------------------------------------------------------------


def cmd_image_digests(ctx: Context, args: argparse.Namespace) -> None:
    platforms = ctx.config["image"]["platforms"]
    raw = Skopeo().raw(args.ref)
    if raw is None:
        fail(f"{args.ref} gibt es nicht in der Registry des Jobs")
    found = image.platform_digests(raw, platforms)
    for platform, digest in found.items():
        info(f"{platform}: {digest}")
    write_outputs({"platforms": json.dumps(found)})


def cmd_check_image(ctx: Context, args: argparse.Namespace) -> None:
    skopeo = Skopeo()
    problems = []
    for platform in ctx.config["image"]["platforms"]:
        labels = skopeo.labels(args.ref, platform)
        problems += [f"{platform}: {p}" for p in image.label_problems(labels, args.version, args.commit, args.source)]
    fail_all(problems, "Labels des Images falsch")
    info(f"Labels version {args.version}, revision {args.commit}, source {args.source} auf allen Plattformen")


def cmd_export_image(ctx: Context, args: argparse.Namespace) -> None:
    config = ctx.config
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    archive = out / ARCHIVE
    Skopeo().copy(f"docker://{args.ref}", f"oci-archive:{archive}:{ARCHIVE_REF}")
    digest = image.archive_digest(archive)
    if digest != args.digest:
        fail(f"das Archiv enthält {digest}, nicht das getestete Image {args.digest}")
    (out / "digest").write_text(digest + "\n", encoding="utf-8")
    platforms = json.loads(args.platforms)
    (out / "platforms.json").write_text(json.dumps(platforms, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    single = len(platforms) == 1
    names = {}
    for platform, sbom in image.sboms(archive, digest, platforms).items():
        name = image.sbom_name(config["name"], args.version, platform, single)
        (out / name).write_text(json.dumps(sbom, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        names[platform] = name
        info(f"{name}: SPDX {sbom.get('spdxVersion', '?')}, {len(sbom.get('packages') or [])} Pakete")
    (out / "sboms.json").write_text(json.dumps(names, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    write_outputs({"archive": str(archive), "digest": digest})


def _verify_image_dir(directory: Path, digest: str) -> dict[str, str]:
    archive = directory / ARCHIVE
    if not archive.is_file():
        fail(f"{archive} fehlt (Artefakt der Build-Stufe abgelaufen? Dann die nächste Patch-Version veröffentlichen)")
    stated = (directory / "digest").read_text(encoding="utf-8").strip()
    if stated != digest or image.archive_digest(archive) != digest:
        fail(f"das Image-Archiv ist nicht das getestete Image {digest}")
    return json.loads((directory / "platforms.json").read_text(encoding="utf-8"))


def cmd_push_image(ctx: Context, args: argparse.Namespace) -> None:
    config = ctx.config
    target = args.image
    allowed = {config["image"]["name"], config["image"]["rehearsal"]}
    if target not in allowed:
        fail(f"{target} ist weder image.name noch image.rehearsal")
    if args.mode == "rehearsal" and target != config["image"]["rehearsal"]:
        fail("ein Probelauf veröffentlicht nur nach image.rehearsal")
    if args.mode == "release" and target != config["image"]["name"]:
        fail("ein Release veröffentlicht nach image.name")
    directory = Path(args.dir)
    _verify_image_dir(directory, args.digest)
    skopeo = Skopeo(os.environ.get("REGISTRY_USER", ""), os.environ.get("REGISTRY_TOKEN", ""), github=GitHub())
    try:
        existing = skopeo.digest(target, args.version)
        action = publish_action(existing, args.digest)
        if action == "refuse":
            fail(
                f"{target}:{args.version} hat schon den Digest {existing}, nicht den getesteten {args.digest}. "
                "Ein Versions-Tag wird nie verschoben: neue Version taggen"
            )
        if action == "skip":
            notice(f"{target}:{args.version} hat schon den getesteten Digest (Wiederholung); nicht erneut gepusht")
        else:
            skopeo.copy(f"oci-archive:{directory / ARCHIVE}:{ARCHIVE_REF}", f"docker://{target}:{args.version}")
        found = skopeo.digest(target, args.version)
        if found != args.digest:
            fail(f"{target}:{args.version} hat nach dem Push den Digest {found!r}, nicht den getesteten {args.digest}")
        info(f"{target}:{args.version} → {args.digest}")
        minor = "none"
        if config["image"]["minorTag"]:
            line = versions.minor_line(args.version)
            moves = versions.minor_tag_moves(versions.base(args.version), skopeo.tags(target))
            if args.mode == "rehearsal":
                info(f"Probelauf: {target}:{line} würde {'nachgezogen' if moves else 'bleiben'}; der Probelauf setzt nur den Versions-Tag")
            elif moves:
                skopeo.copy(f"docker://{target}@{args.digest}", f"docker://{target}:{line}")
                if skopeo.digest(target, line) != args.digest:
                    fail(f"{target}:{line} zeigt nach dem Push nicht auf {args.digest}")
                info(f"{target}:{line} → {args.digest}")
                minor = "move"
            else:
                info(f"{target}:{line} bleibt: ein höherer Patch dieser Linie ist schon veröffentlicht")
                minor = "keep"
    except RegistryError as problem:
        fail(f"Registry: {problem}")
    write_outputs({"pushed": action, "minor-tag": minor})
    tags = f"`{target}:{args.version}`" + (f" und `{target}:{versions.minor_line(args.version)}`" if minor == "move" else "")
    summary(f"### Image\n\n{tags} → `{args.digest}`")


# --- Veröffentlichen ------------------------------------------------------------------------------


def cmd_preflight(ctx: Context, args: argparse.Namespace) -> None:
    preflight.run(ctx.config, args.mode, args.version, args.commit, dict(os.environ))


def cmd_collect_assets(ctx: Context, args: argparse.Namespace) -> None:
    out = Path(args.out)
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    # Dateien der Build-Stufe vollständig, aus dem Image-Artefakt nur die SBOMs (nicht das Archiv)
    sources = []
    if args.files:
        sources.append((Path(args.files), lambda name: True))
    if args.image_dir:
        sources.append((Path(args.image_dir), lambda name: name.endswith(".spdx.json")))
    for source, wanted in sources:
        if not source.is_dir():
            fail(f"{source}: fehlt")
        for path in sorted(source.iterdir()):
            if path.is_file() and wanted(path.name):
                if (out / path.name).exists():
                    fail(f"{path.name} gibt es zweimal")
                shutil.copyfile(path, out / path.name)
    names = sorted(p.name for p in out.iterdir())
    if names:
        files.checksums(out)
        names.append("SHA256SUMS")
    info("Dateien des GitHub Release: " + (", ".join(names) or "keine"))
    write_outputs({"assets": json.dumps(names)})


def cmd_notes(ctx: Context, args: argparse.Namespace) -> None:
    platforms = json.loads(args.platforms) if args.platforms else None
    directory = Path(args.assets_dir) if args.assets_dir else None
    assets = sorted(p.name for p in directory.iterdir() if p.is_file()) if directory and directory.is_dir() else []
    text = notes.build(
        ctx.config,
        ctx.root,
        args.version,
        args.mode,
        os.environ.get("GITHUB_REPOSITORY", "<owner>/<repo>"),
        image=args.image or None,
        digest=args.digest or None,
        platforms=platforms,
        minor_tag=args.minor_tag,
        scan=Path(args.scan) if args.scan else None,
        assets=assets,
        signer_repo=args.signer_repo or None,
    )
    Path(args.out).write_text(text, encoding="utf-8")
    info(f"Notizen: {args.out}")


def cmd_github_release(ctx: Context, args: argparse.Namespace) -> None:
    config = ctx.config
    directory = Path(args.assets_dir)
    assets = sorted(p for p in directory.iterdir() if p.is_file()) if directory.is_dir() else []
    rehearsal = args.mode == "rehearsal"
    title = f"{config['name']} {args.version}" + (" (publish rehearsal)" if rehearsal else "")
    try:
        state = ghrelease.publish(
            GitHub(), f"v{args.version}", args.commit, title, Path(args.notes).read_text(encoding="utf-8"), assets, rehearsal
        )
    except GitHubError as problem:
        fail(f"GitHub Release: {problem}")
    write_outputs({"release": state})


def cmd_next_snapshot(ctx: Context, args: argparse.Namespace) -> None:
    next_version = snapshot.prepare(ctx.config, ctx.root, args.version)
    write_outputs({
        "next": next_version,
        "message": snapshot.message(ctx.config, args.version, next_version),
        "branch": f"release/next-snapshot-{versions.base(args.version)}",
    })


def cmd_prepare_version(ctx: Context, args: argparse.Namespace) -> None:
    """Lokal, auf einem Branch: CHANGELOG-Abschnitt datieren, Version und Zeitstempel in alle POMs."""
    version = args.version
    versions.require_release(version)
    date = args.date or datetime.datetime.now(datetime.timezone.utc).date().isoformat()
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date):
        fail(f"--date '{date}' ist nicht YYYY-MM-DD")
    path = ctx.root / ctx.config["changelog"]
    text = path.read_text(encoding="utf-8") if path.is_file() else ""
    found = changelog.sections(text)
    planned = pom.plan_version(ctx.root, version, f"{date}T00:00:00Z")
    if version in found:
        heading = re.compile(r"^## \[" + re.escape(version) + r"\][ \t]*$", re.M)
        text = heading.sub(f"## [{version}] - {date}", text, count=1)
    elif found.get("Unreleased", "").strip():
        text = re.sub(r"^## \[Unreleased\][^\n]*$", f"## [{version}] - {date}", text, count=1, flags=re.M)
        info(f"{path.name}: Abschnitt Unreleased wird zu [{version}] - {date}")
    else:
        fail(f"{path.name} hat weder einen Abschnitt [{version}] noch Einträge unter Unreleased; nichts geändert")
    path.write_text(text, encoding="utf-8", newline="")
    pom.write_planned(ctx.root, planned, version)
    fail_all(pom.version_problems(ctx.root, version), "Versionsprüfung fehlgeschlagen")
    info(f"{version} vorbereitet. Committen, PR auf den Standard-Branch, mergen, dann den Merge-Commit mit v{version} taggen")


def cmd_environment(ctx: Context, args: argparse.Namespace) -> None:
    gh = GitHub()
    fail_all(mode_module.environment_problems(gh, ctx.config["environment"]), "Umgebung nicht bereit")
    mode_module.tag_rules_check(gh)


def cmd_config(ctx: Context, args: argparse.Namespace) -> None:
    info(f"{ctx.config_path}: gültig")
    write_outputs({"config": json.dumps(ctx.config, separators=(",", ":"))})


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="release.py", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--project", default=".", help="Projektordner (Standard: aktueller Ordner)")
    p.add_argument("--config", default=".factory/release.json", help="Konfiguration, relativ zum Projektordner")
    sub = p.add_subparsers(dest="command", required=True)

    def add(name: str, func, *arguments: tuple[tuple, dict]) -> None:
        command = sub.add_parser(name)
        for positional, options in arguments:
            command.add_argument(*positional, **options)
        command.set_defaults(func=func)

    version = (("version",), {})
    mode = (("--mode",), {"choices": ["release", "rehearsal", "dry-run"], "required": True})
    commit = (("--commit",), {"default": ""})
    add("config", cmd_config)
    add("prepare", cmd_prepare)
    add("set-version", cmd_set_version, version, (("--timestamp",), {}))
    add("check-version", cmd_check_version, version, (("--changelog",), {"choices": ["strict", "warn"], "default": "strict"}))
    add("check-jars", cmd_check_jars, version)
    add("run", cmd_run, (("kind",), {"choices": ["verify", "checks", "image-test"]}), version, commit,
        (("--mode",), {"default": "dry-run"}), (("--image",), {"default": ""}))
    add("reproducible", cmd_reproducible, version)
    add("stage", cmd_stage, version, (("--out",), {"required": True}))
    add("bundle", cmd_bundle, version, (("--staging",), {"required": True}), (("--out",), {"required": True}),
        (("--throwaway",), {"action": "store_true"}))
    add("central-publish", cmd_central_publish, version, (("--bundle",), {"required": True}), mode)
    add("release-files", cmd_release_files, version, commit, (("--mode",), {"default": "dry-run"}), (("--out",), {"required": True}))
    add("image-digests", cmd_image_digests, (("ref",), {}))
    add("check-image", cmd_check_image, (("ref",), {}), version, (("--commit",), {"required": True}), (("--source",), {"required": True}))
    add("export-image", cmd_export_image, (("ref",), {}), version, (("--digest",), {"required": True}),
        (("--platforms",), {"required": True}), (("--out",), {"required": True}))
    add("push-image", cmd_push_image, version, (("--dir",), {"required": True}), (("--image",), {"required": True}),
        (("--digest",), {"required": True}), mode)
    add("preflight", cmd_preflight, version, mode, (("--commit",), {"required": True}))
    add("collect-assets", cmd_collect_assets, (("--files",), {"default": ""}), (("--image-dir",), {"default": ""}),
        (("--out",), {"required": True}))
    add("notes", cmd_notes, version, mode, (("--out",), {"required": True}), (("--image",), {"default": ""}),
        (("--digest",), {"default": ""}), (("--platforms",), {"default": ""}),
        (("--minor-tag",), {"choices": ["move", "keep", "none"], "default": "none"}), (("--scan",), {"default": ""}),
        (("--assets-dir",), {"default": ""}), (("--signer-repo",), {"default": ""}))
    add("github-release", cmd_github_release, version, mode, (("--commit",), {"required": True}),
        (("--notes",), {"required": True}), (("--assets-dir",), {"required": True}))
    add("next-snapshot", cmd_next_snapshot, version)
    add("prepare-version", cmd_prepare_version, version, (("--date",), {}))
    add("environment", cmd_environment)
    return p


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    try:
        args.func(Context(args), args)
    except Failure as problem:
        error(str(problem))
        return 1
    except (RegistryError, GitHubError, central.PortalError) as problem:
        error(str(problem))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
