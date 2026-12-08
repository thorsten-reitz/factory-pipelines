"""Image: Digests je Plattform, Labels und die SBOM aus dem OCI-Archiv."""

from __future__ import annotations

import hashlib
import json
import tarfile
from pathlib import Path

from .log import fail

INDEX_TYPES = {
    "application/vnd.oci.image.index.v1+json",
    "application/vnd.docker.distribution.manifest.list.v2+json",
}


def platform_digests(index: bytes, platforms: list[str]) -> dict[str, str]:
    """Plattform → Digest aus dem Index; bricht ab, wenn eine erwartete Plattform fehlt."""
    data = json.loads(index)
    if data.get("mediaType") not in INDEX_TYPES and "manifests" not in data:
        fail("das Image ist kein Index (gebaut ohne sbom/provenance?); erwartet wird ein Index mit Attestierungen")
    found: dict[str, str] = {}
    for manifest in data.get("manifests") or []:
        platform = manifest.get("platform") or {}
        key = f"{platform.get('os')}/{platform.get('architecture')}"
        if key in platforms:
            found[key] = manifest["digest"]
    missing = sorted(set(platforms) - set(found))
    if missing:
        fail(f"im Index fehlen die Plattformen {missing}; vorhanden: {sorted(found)}")
    return found


def label_problems(labels: dict[str, str], version: str, commit: str, source: str) -> list[str]:
    expected = {
        "org.opencontainers.image.version": version,
        "org.opencontainers.image.revision": commit,
        "org.opencontainers.image.source": source,
    }
    return [
        f"Label {name} ist {labels.get(name)!r}, erwartet {value!r}"
        for name, value in expected.items()
        if labels.get(name) != value
    ]


def _read_member(archive: tarfile.TarFile, name: str) -> bytes:
    for candidate in (name, f"./{name}"):
        try:
            member = archive.getmember(candidate)
        except KeyError:
            continue
        handle = archive.extractfile(member)
        if handle is not None:
            return handle.read()
    fail(f"{name} fehlt im OCI-Archiv")


def _read_blob(archive: tarfile.TarFile, digest: str) -> bytes:
    algorithm, _, value = digest.partition(":")
    data = _read_member(archive, f"blobs/{algorithm}/{value}")
    if hashlib.sha256(data).hexdigest() != value:
        fail(f"Blob {digest} im Archiv passt nicht zu seinem Digest")
    return data


def archive_digest(path: Path) -> str:
    with tarfile.open(path) as archive:
        layout = json.loads(_read_member(archive, "index.json"))
    entries = layout.get("manifests") or []
    if len(entries) != 1:
        fail(f"{path.name}: erwartet ein Image im Archiv, gefunden {len(entries)}")
    return entries[0]["digest"]


def sboms(path: Path, expected: str, platforms: dict[str, str]) -> dict[str, dict]:
    """SPDX-SBOM je Plattform aus den Attestierungen, die der Build angehängt hat."""
    with tarfile.open(path) as archive:
        layout = json.loads(_read_member(archive, "index.json"))
        entries = layout.get("manifests") or []
        if len(entries) != 1 or entries[0].get("digest") != expected:
            fail(f"{path.name} enthält nicht das getestete Image {expected}")
        index = json.loads(_read_blob(archive, expected))
        by_subject: dict[str, dict] = {}
        for manifest in index.get("manifests") or []:
            annotations = manifest.get("annotations") or {}
            if annotations.get("vnd.docker.reference.type") != "attestation-manifest":
                continue
            subject = annotations.get("vnd.docker.reference.digest")
            attestation = json.loads(_read_blob(archive, manifest["digest"]))
            for layer in attestation.get("layers") or []:
                predicate = (layer.get("annotations") or {}).get("in-toto.io/predicate-type", "")
                if predicate.startswith("https://spdx.dev/Document"):
                    by_subject[subject] = json.loads(_read_blob(archive, layer["digest"]))["predicate"]
    result = {}
    for platform, digest in platforms.items():
        if digest not in by_subject:
            fail(f"das Image hat keine SPDX-SBOM für {platform} ({digest}); mit sbom: true bauen")
        result[platform] = by_subject[digest]
    return result


def sbom_name(name: str, version: str, platform: str, single: bool) -> str:
    if single:
        return f"{name}-{version}-image.spdx.json"
    return f"{name}-{version}-image-{platform.split('/')[-1]}.spdx.json"
