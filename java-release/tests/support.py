"""Hilfen der Tests: CLI als Unterprozess wie in GitHub Actions, Projekte im Temp-Ordner, Fakes.

Alle Fakes schicken Header-Namen klein geschrieben, wie GitHub und GHCR (link, www-authenticate).
Die CLI läuft immer mit GITHUB_ACTIONS=true: so wird der Weg getestet, den die Workflows nehmen.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import threading
import unittest
import urllib.parse
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
RELEASE_PY = ROOT / "java-release" / "release.py"
FAKE_SKOPEO = Path(__file__).resolve().parent / "fake_skopeo.py"
sys.path.insert(0, str(ROOT / "java-release"))

REQUIRE_TOOLS = os.environ.get("REQUIRE_TOOLS") == "1"


def require(available: bool, what: str) -> None:
    """Überspringt einen Test ohne Werkzeug; mit REQUIRE_TOOLS=1 (Selbsttest) scheitert er stattdessen."""
    if not available:
        if REQUIRE_TOOLS:
            raise AssertionError(f"{what} fehlt, REQUIRE_TOOLS=1")
        raise unittest.SkipTest(f"{what} fehlt")


_gpg_ok: bool | None = None


def gpg_works() -> bool:
    global _gpg_ok
    if _gpg_ok is None:
        _gpg_ok = False
        if shutil.which("gpg"):
            from factory_release import gpg

            try:
                with gpg.temp_home() as home:
                    gpg.throwaway(home)
                _gpg_ok = True
            except Exception:  # noqa: BLE001
                _gpg_ok = False
    return _gpg_ok


# --- CLI ------------------------------------------------------------------------------------------


class Result:
    def __init__(self, done: subprocess.CompletedProcess, outputs: dict[str, str], summary: str) -> None:
        self.code = done.returncode
        self.stdout = done.stdout
        self.stderr = done.stderr
        self.outputs = outputs
        self.summary = summary

    def __repr__(self) -> str:
        return f"Result(code={self.code}, outputs={self.outputs}, stdout={self.stdout!r}, stderr=...{self.stderr[-1500:]})"


def parse_outputs(text: str) -> dict[str, str]:
    outputs: dict[str, str] = {}
    lines = text.splitlines()
    index = 0
    while index < len(lines):
        line = lines[index]
        heredoc = re.match(r"^([^=<]+)<<(\S+)$", line)
        if heredoc:
            key, delimiter = heredoc.groups()
            value = []
            index += 1
            while lines[index] != delimiter:
                value.append(lines[index])
                index += 1
            outputs[key] = "\n".join(value)
        elif "=" in line:
            key, value = line.split("=", 1)
            outputs[key] = value
        index += 1
    return outputs


def run_cli(project: Path, *args: str, env: dict[str, str] | None = None, actions: bool = True) -> Result:
    with tempfile.TemporaryDirectory(prefix="fr-test-out-") as work:
        output = Path(work) / "output"
        summary = Path(work) / "summary"
        output.write_text("", encoding="utf-8")
        summary.write_text("", encoding="utf-8")
        full_env = {k: v for k, v in os.environ.items() if not k.startswith("GITHUB_") and not k.startswith("INPUT_")}
        full_env.update({"PYTHONIOENCODING": "utf-8", "CENTRAL_POLL_SECONDS": "0", "FACTORY_RELEASE_RETRY_DELAY": "0"})
        if actions:
            full_env.update({"GITHUB_ACTIONS": "true", "GITHUB_OUTPUT": str(output), "GITHUB_STEP_SUMMARY": str(summary)})
        full_env.update(env or {})
        done = subprocess.run(
            [sys.executable, str(RELEASE_PY), "--project", str(project), *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=full_env,
        )
        return Result(done, parse_outputs(output.read_text(encoding="utf-8")), summary.read_text(encoding="utf-8"))


# --- Projekte -------------------------------------------------------------------------------------

POM_HEAD = '<?xml version="1.0" encoding="UTF-8"?>\n<project xmlns="http://maven.apache.org/POM/4.0.0">\n  <modelVersion>4.0.0</modelVersion>\n'

BASE_CONFIG = {
    "name": "demo",
    "central": {
        "namespace": "org.example",
        "modules": [
            {"artifactId": "demo-parent", "packaging": "pom"},
            {"artifactId": "demo-core"},
            {"artifactId": "demo-cli", "classifiers": ["all"]},
        ],
    },
    "image": {"name": "ghcr.io/example-org/demo"},
}

CHANGELOG = """# Changelog

## [Unreleased]

### Added

- Something new.

## [0.1.0] - 2026-11-01

### Added

- First release.

[0.1.0]: https://example.org/v0.1.0
"""


def write_project(root: Path, version: str = "0.1.0-SNAPSHOT", config: dict | None = None, changelog: str = CHANGELOG) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "pom.xml").write_text(
        POM_HEAD
        + "  <groupId>org.example</groupId>\n  <artifactId>demo-parent</artifactId>\n"
        + f"  <version>{version}</version>\n  <packaging>pom</packaging>\n"
        + "  <properties>\n    <project.build.outputTimestamp>2026-01-01T00:00:00Z</project.build.outputTimestamp>\n  </properties>\n"
        + "  <modules>\n    <module>demo-core</module>\n    <module>demo-cli</module>\n  </modules>\n</project>\n",
        encoding="utf-8",
    )
    for module in ("demo-core", "demo-cli"):
        (root / module).mkdir(exist_ok=True)
        dependency = ""
        if module == "demo-cli":
            dependency = (
                "  <dependencies>\n    <dependency>\n      <groupId>org.example</groupId>\n"
                "      <artifactId>demo-core</artifactId>\n      <version>${project.version}</version>\n"
                "    </dependency>\n  </dependencies>\n"
            )
        (root / module / "pom.xml").write_text(
            POM_HEAD
            + f"  <parent>\n    <groupId>org.example</groupId>\n    <artifactId>demo-parent</artifactId>\n    <version>{version}</version>\n  </parent>\n"
            + f"  <artifactId>{module}</artifactId>\n{dependency}</project>\n",
            encoding="utf-8",
        )
    (root / "CHANGELOG.md").write_text(changelog, encoding="utf-8")
    (root / ".factory").mkdir(exist_ok=True)
    (root / ".factory" / "release.json").write_text(json.dumps(config or BASE_CONFIG, indent=2), encoding="utf-8")
    return root


def git(root: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.org", "-c", "commit.gpgsign=false", *args],
        cwd=root,
        capture_output=True,
        text=True,
        check=True,
    )
    return done.stdout.strip()


def git_project(root: Path, **kwargs) -> tuple[Path, str]:
    """Projekt als Git-Repository; origin/main zeigt auf den Commit. Gibt (Ordner, Commit) zurück."""
    write_project(root, **kwargs)
    git(root, "init", "-q", "-b", "main")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "init")
    commit = git(root, "rev-parse", "HEAD")
    git(root, "update-ref", "refs/remotes/origin/main", commit)
    return root, commit


# --- HTTP-Fakes -----------------------------------------------------------------------------------


class FakeServer:
    """HTTP-Server auf 127.0.0.1 mit einem zufälligen Port; route(method, path, query, body, headers) → (status, headers, body)."""

    def __init__(self) -> None:
        self.requests: list[tuple[str, str, dict, bytes]] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args) -> None:  # leise
                pass

            def _handle(self) -> None:
                parsed = urllib.parse.urlsplit(self.path)
                length = int(self.headers.get("content-length") or 0)
                body = self.rfile.read(length) if length else b""
                headers = {k.lower(): v for k, v in self.headers.items()}
                outer.requests.append((self.command, parsed.path, dict(urllib.parse.parse_qsl(parsed.query)), body))
                status, extra, payload = outer.route(self.command, parsed.path, dict(urllib.parse.parse_qsl(parsed.query)), body, headers)
                if isinstance(payload, (dict, list)):
                    payload = json.dumps(payload).encode()
                    extra = {"content-type": "application/json", **extra}
                elif isinstance(payload, str):
                    payload = payload.encode()
                self.send_response(status)
                for name, value in extra.items():
                    self.send_header(name.lower(), value)  # klein geschrieben, wie GitHub und GHCR
                self.send_header("content-length", str(len(payload)))
                self.end_headers()
                if self.command != "HEAD":
                    self.wfile.write(payload)

            do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = do_HEAD = _handle

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc) -> None:
        self.server.shutdown()
        self.server.server_close()

    def route(self, method: str, path: str, query: dict, body: bytes, headers: dict):
        return 404, {}, {"message": "Not Found"}


class FakeGitHub(FakeServer):
    """GitHub-REST-API: Releases (mit Entwürfen, Seiten über einen klein geschriebenen link-Header), Tags,
    Umgebungen, Regelsätze, Pakete."""

    def __init__(self, repo: str = "example-org/demo") -> None:
        super().__init__()
        self.repo = repo
        self.releases: list[dict] = []
        self.tags: dict[str, str] = {}
        self.environments: dict[str, dict] = {"release": {"protection_rules": [{"type": "required_reviewers", "reviewers": [{"type": "User", "reviewer": {"login": "maintainer"}}]}], "deployment_branch_policy": {"custom_branch_policies": True}}}
        self.rulesets: list[dict] = [{"id": 1, "name": "tags", "target": "tag", "enforcement": "active", "conditions": {"ref_name": {"include": ["refs/tags/v*"]}}, "rules": [{"type": "deletion"}, {"type": "update"}], "bypass_actors": []}]
        self.packages: dict[str, int] = {}
        self.uploads: dict[int, list[str]] = {}
        self.page_size = 2
        self.fail_environment: int | None = None
        self.fail_releases: int | None = None
        self._next_id = 1

    def route(self, method, path, query, body, headers):
        prefix = f"/repos/{self.repo}"
        if path.startswith("/upload/"):
            release_id = int(path.split("/")[2])
            self.uploads.setdefault(release_id, []).append(query["name"])
            return 201, {}, {"name": query["name"]}
        if path.startswith("/orgs/") or path.startswith("/users/"):
            key = path.split("/packages/container/")[-1]
            status = self.packages.get(urllib.parse.unquote(key), 404)
            return status, {}, {"name": key} if status == 200 else {"message": "Package not found."}
        if not path.startswith(prefix):
            return 404, {}, {"message": "Not Found"}
        rest = path[len(prefix):]
        if rest == "/releases" and method == "GET":
            if self.fail_releases:
                return self.fail_releases, {}, {"message": "boom"}
            page = int(query.get("page", "1"))
            items = self.releases[(page - 1) * self.page_size: page * self.page_size]
            extra = {}
            if page * self.page_size < len(self.releases):
                extra["link"] = f'<{self.url}{prefix}/releases?per_page=100&page={page + 1}>; rel="next"'
            return 200, extra, items
        if rest.startswith("/releases/tags/"):
            if self.fail_releases:
                return self.fail_releases, {}, {"message": "boom"}
            tag = urllib.parse.unquote(rest.split("/releases/tags/")[1])
            found = [r for r in self.releases if r["tag_name"] == tag and not r["draft"]]
            return (200, {}, found[0]) if found else (404, {}, {"message": "Not Found"})
        if rest == "/releases" and method == "POST":
            data = json.loads(body)
            release = {**data, "id": self._next_id, "upload_url": f"{self.url}/upload/{self._next_id}/assets{{?name,label}}", "html_url": f"https://example.org/r/{self._next_id}"}
            self._next_id += 1
            self.releases.append(release)
            return 201, {}, release
        match = re.fullmatch(r"/releases/(\d+)", rest)
        if match:
            release = next((r for r in self.releases if r["id"] == int(match.group(1))), None)
            if release is None:
                return 404, {}, {"message": "Not Found"}
            if method == "PATCH":
                release.update(json.loads(body))
                return 200, {}, release
            if method == "DELETE":
                self.releases.remove(release)
                return 204, {}, b""
        if rest.startswith("/git/ref/tags/"):
            tag = urllib.parse.unquote(rest.split("/git/ref/tags/")[1])
            if tag not in self.tags:
                return 404, {}, {"message": "Not Found"}
            return 200, {}, {"object": {"type": "commit", "sha": self.tags[tag]}}
        if rest.startswith("/environments/"):
            if self.fail_environment:
                return self.fail_environment, {}, {"message": "boom"}
            name = urllib.parse.unquote(rest.split("/environments/")[1])
            env = self.environments.get(name)
            return (200, {}, env) if env is not None else (404, {}, {"message": "Not Found"})
        if rest.startswith("/rulesets"):
            if rest == "/rulesets":
                return 200, {}, [{"id": r["id"]} for r in self.rulesets]
            found = [r for r in self.rulesets if str(r["id"]) == rest.split("/")[-1]]
            return (200, {}, found[0]) if found else (404, {}, {})
        return 404, {}, {"message": "Not Found"}


class FakeCentral(FakeServer):
    """Central Portal: Upload, Status (Zustände nacheinander), Verwerfen, published; Benutzer user/secret."""

    def __init__(self, states: list[str] | None = None, errors: dict | None = None, published: bool = False) -> None:
        super().__init__()
        import base64

        self.auth = "Bearer " + base64.b64encode(b"user:secret").decode()
        self.states = list(states or ["PENDING", "VALIDATING", "PUBLISHING", "PUBLISHED"])
        self.errors = errors or {}
        self.published = published
        self.uploads: list[dict] = []
        self.dropped: list[str] = []

    def route(self, method, path, query, body, headers):
        if headers.get("authorization") != self.auth:
            return 401, {}, {"error": "unauthorized"}
        if path == "/api/v1/publisher/published":
            return 200, {}, {"published": self.published}
        if path == "/api/v1/publisher/upload":
            self.uploads.append({"query": query, "size": len(body)})
            return 201, {}, f"deployment-{len(self.uploads)}"
        if path == "/api/v1/publisher/status":
            state = self.states.pop(0) if len(self.states) > 1 else self.states[0]
            data = {"deploymentId": query["id"], "deploymentState": state, "purls": ["pkg:maven/org.example/demo-core@1.0.0"]}
            if state == "FAILED":
                data["errors"] = self.errors
            return 200, {}, data
        if path.startswith("/api/v1/publisher/deployment/") and method == "DELETE":
            self.dropped.append(path.rsplit("/", 1)[-1])
            return 204, {}, b""
        return 404, {}, {}


class FakeMavenRepo(FakeServer):
    def __init__(self, existing: set[str] | None = None, status: int | None = None) -> None:
        super().__init__()
        self.existing = existing or set()
        self.status = status

    def route(self, method, path, query, body, headers):
        if self.status:
            return self.status, {}, b""
        return (200, {}, b"<project/>") if path in self.existing else (404, {}, b"")


class FakeRegistry(FakeServer):
    """Registry-API v2 mit Token-Ablauf wie GHCR: 401 mit www-authenticate (klein), Token-Endpunkt, Manifeste,
    Tag-Listen mit link-Header (klein). denied: Repositories, für die es kein Token gibt; broken: 500."""

    def __init__(self) -> None:
        super().__init__()
        self.manifests: dict[tuple[str, str], bytes] = {}
        self.denied: set[str] = set()
        self.broken: set[str] = set()
        self.tag_page = 2

    def add(self, repository: str, tag: str, body: bytes) -> str:
        digest = "sha256:" + hashlib.sha256(body).hexdigest()
        self.manifests[(repository, tag)] = body
        self.manifests[(repository, digest)] = body
        return digest

    def route(self, method, path, query, body, headers):
        if path == "/token":
            repository = query.get("scope", "").split(":")[1] if ":" in query.get("scope", "") else ""
            if repository in self.denied:
                return 403, {}, {"errors": [{"code": "DENIED", "message": "requested access to the resource is denied"}]}
            return 200, {}, {"token": "t0ken"}
        if headers.get("authorization") != "Bearer t0ken":
            challenge = f'Bearer realm="{self.url}/token",service="fake"'
            match = re.match(r"/v2/(.+)/(manifests|tags)/", path)
            if match:
                challenge += f',scope="repository:{match.group(1)}:pull"'
            return 401, {"www-authenticate": challenge, "docker-distribution-api-version": "registry/2.0"}, {"errors": [{"code": "UNAUTHORIZED"}]}
        if path == "/v2/":
            return 200, {"docker-distribution-api-version": "registry/2.0"}, {}
        match = re.fullmatch(r"/v2/(.+)/manifests/([^/]+)", path)
        if match:
            repository, ref = match.groups()
            if repository in self.broken:
                return 500, {}, {"errors": [{"code": "UNKNOWN", "message": "internal error"}]}
            data = self.manifests.get((repository, ref))
            if data is None:
                return 404, {}, {"errors": [{"code": "MANIFEST_UNKNOWN", "message": "manifest unknown"}]}
            digest = "sha256:" + hashlib.sha256(data).hexdigest()
            media = json.loads(data).get("mediaType", "application/vnd.oci.image.manifest.v1+json")
            return 200, {"content-type": media, "docker-content-digest": digest}, data
        match = re.fullmatch(r"/v2/(.+)/tags/list", path)
        if match:
            repository = match.group(1)
            tags = sorted({ref for (repo, ref) in self.manifests if repo == repository and not ref.startswith("sha256:")})
            if not tags:
                return 404, {}, {"errors": [{"code": "NAME_UNKNOWN", "message": "repository name not known to registry"}]}
            start = tags.index(query["last"]) + 1 if "last" in query else 0
            page = tags[start: start + self.tag_page]
            extra = {}
            if start + self.tag_page < len(tags):
                extra["link"] = f'</v2/{repository}/tags/list?n={self.tag_page}&last={page[-1]}>; rel="next"'
            return 200, extra, {"name": repository, "tags": page}
        return 404, {}, {"errors": [{"code": "NAME_UNKNOWN"}]}


# --- OCI-Archive und Artefakte ---------------------------------------------------------------------


def blob(data: bytes) -> tuple[str, bytes]:
    return "sha256:" + hashlib.sha256(data).hexdigest(), data


def oci_archive(path: Path, platforms: list[str], with_sbom: bool = True, seed: str = "a") -> tuple[str, dict[str, str], bytes]:
    """Synthetisches OCI-Archiv wie aus "skopeo copy --all": Index mit Plattform-Manifesten und je einer
    Attestierung mit SPDX-SBOM. Gibt (Index-Digest, Plattform → Digest, Index-Bytes) zurück."""
    blobs: dict[str, bytes] = {}

    def put(data: bytes) -> str:
        digest, _ = blob(data)
        blobs[digest] = data
        return digest

    manifests = []
    digests = {}
    for platform in platforms:
        os_name, arch = platform.split("/")
        config = put(json.dumps({"architecture": arch, "os": os_name, "seed": seed}).encode())
        manifest = json.dumps({"schemaVersion": 2, "mediaType": "application/vnd.oci.image.manifest.v1+json", "config": {"digest": config, "size": 1, "mediaType": "application/vnd.oci.image.config.v1+json"}, "layers": []}).encode()
        digest = put(manifest)
        digests[platform] = digest
        manifests.append({"mediaType": "application/vnd.oci.image.manifest.v1+json", "digest": digest, "size": len(manifest), "platform": {"os": os_name, "architecture": arch}})
        if with_sbom:
            statement = put(json.dumps({"predicateType": "https://spdx.dev/Document", "predicate": {"spdxVersion": "SPDX-2.3", "name": platform, "packages": [{"name": "p"}]}}).encode())
            attestation = json.dumps({"schemaVersion": 2, "mediaType": "application/vnd.oci.image.manifest.v1+json", "layers": [{"digest": statement, "annotations": {"in-toto.io/predicate-type": "https://spdx.dev/Document/v2.3"}}]}).encode()
            att = put(attestation)
            manifests.append({"mediaType": "application/vnd.oci.image.manifest.v1+json", "digest": att, "size": len(attestation), "platform": {"os": "unknown", "architecture": "unknown"}, "annotations": {"vnd.docker.reference.type": "attestation-manifest", "vnd.docker.reference.digest": digest}})
    index = json.dumps({"schemaVersion": 2, "mediaType": "application/vnd.oci.image.index.v1+json", "manifests": manifests}).encode()
    index_digest = put(index)
    layout = json.dumps({"schemaVersion": 2, "manifests": [{"mediaType": "application/vnd.oci.image.index.v1+json", "digest": index_digest, "size": len(index), "annotations": {"org.opencontainers.image.ref.name": "image"}}]}).encode()
    path.parent.mkdir(parents=True, exist_ok=True)
    with tarfile.open(path, "w") as tar:
        def add(name: str, data: bytes) -> None:
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))

        add("oci-layout", b'{"imageLayoutVersion":"1.0.0"}')
        add("index.json", layout)
        for digest, data in blobs.items():
            add(f"blobs/sha256/{digest.split(':')[1]}", data)
    return index_digest, digests, index


def jar_bytes(entries: dict[str, str]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as jar:
        for name, text in entries.items():
            jar.writestr(name, text)
    return buffer.getvalue()


def manifest(version: str | None, main: str | None = None) -> str:
    lines = ["Manifest-Version: 1.0"]
    if version:
        lines.append(f"Implementation-Version: {version}")
    if main:
        lines.append(f"Main-Class: {main}")
    return "\r\n".join(lines) + "\r\n"


APACHE_POM_META = (
    "  <url>https://example.org</url>\n"
    "  <licenses><license><name>Apache License, Version 2.0</name><url>https://www.apache.org/licenses/LICENSE-2.0</url></license></licenses>\n"
    "  <developers><developer><id>dev</id><name>Dev</name></developer></developers>\n"
    "  <scm><connection>scm:git:https://example.org/x.git</connection><developerConnection>scm:git:git@example.org:x.git</developerConnection><url>https://example.org/x</url></scm>\n"
)


def staging_files(version: str = "1.0.0", config: dict | None = None) -> dict[str, bytes]:
    """Primäre Dateien, wie central.stage sie für BASE_CONFIG ablegt; alles gültig."""
    config = config or BASE_CONFIG
    namespace = config["central"]["namespace"]
    gp = namespace.replace(".", "/")
    files: dict[str, bytes] = {}
    license_text = "                                 Apache License\n                           Version 2.0, January 2004\n"
    for module in config["central"]["modules"]:
        artifact = module["artifactId"]
        base = f"{gp}/{artifact}/{version}/{artifact}-{version}"
        parent = "" if module.get("packaging") == "pom" else f"  <parent><groupId>{namespace}</groupId><artifactId>demo-parent</artifactId><version>{version}</version></parent>\n"
        meta = APACHE_POM_META if module.get("packaging") == "pom" else ""
        files[f"{base}.pom"] = (POM_HEAD + parent + f"  <groupId>{namespace}</groupId>\n  <artifactId>{artifact}</artifactId>\n  <version>{version}</version>\n  <name>{artifact}</name>\n  <description>d</description>\n{meta}</project>\n").encode()
        sbom = {"bomFormat": "CycloneDX", "metadata": {"component": {"name": artifact, "version": version}}, "components": []}
        files[f"{base}-cyclonedx.json"] = json.dumps(sbom).encode()
        files[f"{base}-cyclonedx.xml"] = b"<bom/>"
        if module.get("packaging", "jar") == "jar":
            for suffix in ["", "-sources", "-javadoc"] + [f"-{c}" for c in module.get("classifiers", [])]:
                files[f"{base}{suffix}.jar"] = jar_bytes({"META-INF/MANIFEST.MF": manifest(version), "META-INF/LICENSE": license_text})
    return files


def write_tree(root: Path, files: dict[str, bytes]) -> None:
    for rel, data in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)


# --- Fake skopeo ----------------------------------------------------------------------------------


class SkopeoState:
    """Zustand für fake_skopeo.py: Tags je Image (roher Index), verweigerte und kaputte Images, Aufrufe."""

    def __init__(self, directory: Path) -> None:
        self.path = directory / "skopeo-state.json"
        self.log = directory / "skopeo-calls.log"
        self.data = {"tags": {}, "denied": [], "broken": [], "notfound_rc1": []}
        self.save()

    def save(self) -> None:
        self.path.write_text(json.dumps(self.data), encoding="utf-8")

    def load(self) -> dict:
        self.data = json.loads(self.path.read_text(encoding="utf-8"))
        return self.data

    def set_tag(self, image: str, tag: str, raw: bytes) -> None:
        self.data["tags"][f"{image}:{tag}"] = raw.decode()
        self.save()

    def calls(self) -> list[list[str]]:
        if not self.log.exists():
            return []
        return [json.loads(line) for line in self.log.read_text(encoding="utf-8").splitlines()]

    def env(self) -> dict[str, str]:
        return {
            "FACTORY_RELEASE_SKOPEO": f'"{sys.executable}" "{FAKE_SKOPEO}"',
            "FAKE_SKOPEO_STATE": str(self.path),
            "FAKE_SKOPEO_LOG": str(self.log),
        }
