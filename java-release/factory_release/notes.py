"""Notizen des GitHub Release (Inhalt fürs Projekt, deshalb auf Englisch)."""

from __future__ import annotations

import json
from pathlib import Path

from . import changelog, versions
from .central import group_path
from .files import jar_sbom_name

# Prädikat-Typen, mit denen actions/attest die SBOMs signiert
SPDX = "https://spdx.dev/Document/v2.3"
CYCLONEDX = "https://cyclonedx.org/bom"


def unfixed_criticals(report: Path) -> list[str]:
    data = json.loads(report.read_text(encoding="utf-8"))
    found = set()
    for result in data.get("Results") or []:
        for vuln in result.get("Vulnerabilities") or []:
            if vuln.get("Severity") == "CRITICAL" and not vuln.get("FixedVersion"):
                found.add(
                    f"{vuln.get('VulnerabilityID')} in {vuln.get('PkgName')} "
                    f"{vuln.get('InstalledVersion')} ({result.get('Target')})"
                )
    return sorted(found)


def build(
    config: dict,
    root: Path,
    version: str,
    mode: str,
    repository: str,
    image: str | None = None,
    digest: str | None = None,
    platforms: dict[str, str] | None = None,
    minor_tag: str = "none",
    scan: Path | None = None,
    assets: list[str] | None = None,
    signer_repo: str | None = None,
) -> str:
    """signer_repo: Repository der Release-Workflows (factory-pipelines). Die Attestierungen signiert der
    wiederverwendbare Workflow, nicht das Projekt; ohne --signer-repo lehnt `gh attestation verify` sie ab."""
    rehearsal = mode == "rehearsal"
    body = changelog.section_for(root / config["changelog"], version, fallback=mode != "release")
    lines: list[str] = []
    if rehearsal:
        targets = []
        if config.get("image"):
            targets.append("The image went to a separate rehearsal name.")
        if config.get("central"):
            targets.append("Maven Central only validated the bundle and dropped it.")
        lines += [
            " ".join(
                [f"> **Publish rehearsal** for {versions.base(version)}: the whole publish path ran on a pre-release tag."]
                + targets
                + ["Do not use these files."]
            ),
            "",
        ]
    elif mode == "dry-run":
        lines += ["> **Dry run:** nothing was pushed, uploaded, attested or released.", ""]
    lines += [body]

    central = config.get("central")
    if central:
        lines += ["", "## Maven Central", ""]
        if rehearsal:
            lines.append("Validated by the Central Portal and dropped (rehearsal); not published.")
        else:
            for module in central["modules"]:
                coordinate = f"{central['namespace']}:{module['artifactId']}:{version}"
                url = f"https://central.sonatype.com/artifact/{central['namespace']}/{module['artifactId']}/{version}"
                lines.append(f"- [`{coordinate}`]({url})")
            lines += ["", "Signed with the project's release key; every file has `.asc`, `.md5` and `.sha1`."]

    if image and digest:
        platforms = platforms or {}
        lines += ["", "## Image", "", f"`{image}@{digest}`"]
        if platforms:
            lines.append("")
            lines += [f"- `{platform}`: `{platform_digest}`" for platform, platform_digest in sorted(platforms.items())]
        lines.append("")
        line = versions.minor_line(version)
        if minor_tag == "move":
            lines.append(f"Tags: `{version}` and `{line}`. There is no `latest` tag.")
        elif minor_tag == "keep":
            lines.append(
                f"Tag: `{version}`. `{line}` stays on the higher patch of this line that is already released. "
                "There is no `latest` tag."
            )
        else:
            lines.append(f"Tag: `{version}`. There is no `latest` tag.")
        lines += [
            "",
            "This is the image that was tested and scanned in the release run; it was pushed by digest, not rebuilt.",
            "",
            f"Pull by digest: `docker pull {image}@{digest}`",
        ]
    if scan is not None and scan.is_file():
        criticals = unfixed_criticals(scan)
        lines += ["", "## Image scan", ""]
        if criticals:
            lines += [
                "Critical vulnerabilities without an available fix (they do not stop a release; "
                "a critical vulnerability with a fix does):",
                "",
            ]
            lines += [f"- {entry}" for entry in criticals]
        else:
            lines.append("No critical vulnerability without a fix was found in the image.")

    lines += ["", "## Verify", ""]
    if assets:
        lines += ["`SHA256SUMS` covers every attached file: `sha256sum -c SHA256SUMS`.", ""]
    lines.append("Build provenance attestations:")
    lines.append("")
    owner = f"--repo {repository}" + (f" --signer-repo {signer_repo}" if signer_repo else "")
    for asset in assets or []:
        if asset != "SHA256SUMS" and not asset.endswith(".spdx.json") and not asset.endswith(".cdx.json"):
            lines.append(f"- `gh attestation verify {asset} {owner}`")
    if central and not rehearsal:
        module = next((m for m in central["modules"] if m["packaging"] == "jar"), None)
        if module:
            jar = f"{module['artifactId']}-{version}.jar"
            lines.append(
                f"- `gh attestation verify {jar} {owner}` "
                f"(from `{group_path(central['namespace'])}/{module['artifactId']}/{version}/`)"
            )
    if image and digest:
        lines.append(f"- `gh attestation verify oci://{image}:{version} {owner}`")

    # Nur die SBOMs, die der Workflow attestiert: die des lauffähigen JARs und je Plattform die des Images. Die
    # SBOM des Images hängt am Digest der Plattform; mit dem Tag (Digest des Index) findet verify sie nicht.
    sboms = []
    jar = config.get("jar")
    if jar and jar.get("sbom"):
        asset = jar["asset"].replace("{version}", version)
        if asset in (assets or []):
            sboms.append(f"- `gh attestation verify {asset} {owner} --predicate-type {CYCLONEDX}` (`{jar_sbom_name(asset)}`)")
    if image and digest:
        for platform, platform_digest in sorted((platforms or {}).items()):
            sboms.append(
                f"- `gh attestation verify oci://{image}@{platform_digest} {owner} --predicate-type {SPDX}` (image, `{platform}`)"
            )
    if sboms:
        lines += ["", "SBOM attestations:", "", *sboms]
    return "\n".join(lines) + "\n"
