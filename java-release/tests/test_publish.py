"""Veröffentlichen: Vorprüfung, GitHub Release, Notizen, Dateien, Image-SBOMs; JAR-Probe, Reproduzierbarkeit."""

import copy
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from support import (
    BASE_CONFIG,
    FakeCentral,
    FakeGitHub,
    SkopeoState,
    gpg_works,
    jar_bytes,
    manifest,
    oci_archive,
    require,
    run_cli,
    write_project,
)

from factory_release import config, image, jars, notes
from factory_release.log import Failure

COMMIT = "a" * 40


class PreflightTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.root = write_project(self.dir / "p")
        self.github = FakeGitHub().__enter__()
        self.central = FakeCentral().__enter__()
        self.skopeo = SkopeoState(self.dir)
        self.github.tags["v1.0.0"] = COMMIT

    def tearDown(self):
        self.github.__exit__()
        self.central.__exit__()
        self.tmp.cleanup()

    def preflight(self, mode="release", version="1.0.0", **secrets):
        env = {
            "GITHUB_REPOSITORY": "example-org/demo", "GITHUB_API_URL": self.github.url, "GITHUB_TOKEN": "t",
            "CENTRAL_PORTAL_URL": self.central.url, "REGISTRY_USER": "bot", "REGISTRY_TOKEN": "t",
            "FACTORY_RELEASE_RETRY_DELAY": "0", **self.skopeo.env(), **secrets,
        }
        return run_cli(self.root, "preflight", version, "--mode", mode, "--commit", COMMIT, env=env)

    def test_every_problem_at_once_and_nothing_published(self):
        self.github.tags["v1.0.0"] = "b" * 40
        self.skopeo.data["broken"].append("ghcr.io/example-org/demo")
        self.skopeo.save()
        result = self.preflight(MAVEN_CENTRAL_USERNAME="user", MAVEN_CENTRAL_TOKEN="user:secret", RELEASE_APP_CLIENT_ID="Iv1.x")
        self.assertEqual(result.code, 1)
        self.assertEqual(result.stdout, "")
        for text in (
            "Tag v1.0.0 zeigt jetzt auf bbbb",
            "MAVEN_CENTRAL_TOKEN enthält ':'",
            "GPG_PRIVATE_KEY ist leer",
            "Registry ghcr.io/example-org/demo",
            "RELEASE_APP_CLIENT_ID und RELEASE_APP_PRIVATE_KEY nur zusammen",
        ):
            self.assertIn(text, result.stderr)
        self.assertIn("Vorprüfung fehlgeschlagen, nichts veröffentlicht (5)", result.stderr)
        self.assertEqual(self.central.uploads, [])

    def test_missing_app_warns_in_rehearsal_and_names_the_cause(self):
        self.github.tags["v1.0.0-rc.1"] = COMMIT
        result = self.preflight("rehearsal", "1.0.0-rc.1", MAVEN_CENTRAL_USERNAME="user", MAVEN_CENTRAL_TOKEN="secret")
        self.assertEqual(result.stdout, "")
        self.assertIn("::warning::keine GitHub App für den Snapshot-PR", result.stderr)
        self.assertIn("namentlich übergeben: secrets: inherit reicht nicht", result.stderr)

    def test_wrong_central_credentials(self):
        result = self.preflight(MAVEN_CENTRAL_USERNAME="user", MAVEN_CENTRAL_TOKEN="wrong")
        self.assertIn("lehnt die Zugangsdaten ab", result.stderr)

    def test_valid(self):
        require(gpg_works(), "gpg")
        from factory_release import gpg

        with gpg.temp_home() as home:
            key = gpg.throwaway(home)
            armored = subprocess.run(
                ["gpg", "--homedir", str(home), "--batch", "--pinentry-mode", "loopback", "--passphrase-fd", "0",
                 "--armor", "--export-secret-keys", key.fingerprint],
                input=key.passphrase.encode(), capture_output=True, check=True,
            ).stdout.decode()
            passphrase = key.passphrase
        result = self.preflight(MAVEN_CENTRAL_USERNAME="user", MAVEN_CENTRAL_TOKEN="secret", GPG_PRIVATE_KEY=armored, GPG_PASSPHRASE=passphrase)
        self.assertEqual(result.code, 0, result)
        self.assertIn("::warning::GPG_PRIVATE_KEY enthält den geheimen Hauptschlüssel", result.stderr)
        self.assertIn("::warning::keine GitHub App für den Snapshot-PR", result.stderr)
        wrong = self.preflight(MAVEN_CENTRAL_USERNAME="user", MAVEN_CENTRAL_TOKEN="secret", GPG_PRIVATE_KEY=armored, GPG_PASSPHRASE="falsch")
        self.assertEqual(wrong.code, 1)
        self.assertIn("Signierschlüssel", wrong.stderr)


class GitHubReleaseTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.root = write_project(self.dir / "p")
        self.github = FakeGitHub().__enter__()
        self.github.tags["v1.0.0"] = COMMIT
        self.assets = self.dir / "assets"
        self.assets.mkdir()
        (self.assets / "demo-1.0.0.jar").write_bytes(b"jar")
        (self.assets / "SHA256SUMS").write_text("x  demo-1.0.0.jar\n")
        (self.dir / "notes.md").write_text("notes")

    def tearDown(self):
        self.github.__exit__()
        self.tmp.cleanup()

    def release(self, mode="release", version="1.0.0"):
        env = {"GITHUB_REPOSITORY": "example-org/demo", "GITHUB_API_URL": self.github.url, "GITHUB_TOKEN": "t"}
        return run_cli(self.root, "github-release", version, "--mode", mode, "--commit", COMMIT,
                       "--notes", str(self.dir / "notes.md"), "--assets-dir", str(self.assets), env=env)

    def test_create_then_rerun(self):
        # andere Releases auf mehreren Seiten (link-Header klein geschrieben)
        for n in range(5):
            self.github.releases.append({"id": 100 + n, "tag_name": f"v0.{n}.0", "draft": False})
        result = self.release()
        self.assertEqual(result.code, 0, result)
        self.assertEqual(result.outputs, {"release": "created"})
        created = [r for r in self.github.releases if r["tag_name"] == "v1.0.0"][0]
        self.assertEqual((created["draft"], created["prerelease"], created["name"]), (False, False, "demo 1.0.0"))
        self.assertEqual(sorted(self.github.uploads[created["id"]]), ["SHA256SUMS", "demo-1.0.0.jar"])
        self.assertEqual(self.release().outputs, {"release": "exists"})

    def test_draft_of_failed_attempt_is_replaced(self):
        self.github.releases.append({"id": 50, "tag_name": "v1.0.0", "draft": True})
        result = self.release()
        self.assertEqual(result.outputs, {"release": "created"}, result)
        self.assertEqual([r["id"] for r in self.github.releases if r["tag_name"] == "v1.0.0"], [1])

    def test_rehearsal_is_a_prerelease(self):
        self.github.tags["v1.0.0-rc.1"] = COMMIT
        result = self.release("rehearsal", "1.0.0-rc.1")
        self.assertEqual(result.code, 0, result)
        created = self.github.releases[-1]
        self.assertTrue(created["prerelease"])
        self.assertIn("publish rehearsal", created["name"])

    def test_tag_must_exist_and_match(self):
        del self.github.tags["v1.0.0"]
        self.assertIn("legt keine Tags an", self.release().stderr)
        self.github.tags["v1.0.0"] = "c" * 40
        result = self.release()
        self.assertEqual(result.code, 1)
        self.assertIn("nie verschoben", result.stderr)
        self.assertEqual(self.github.releases, [])


class NotesAndFilesTest(unittest.TestCase):
    def test_notes(self):
        cfg = config.parse(copy.deepcopy(BASE_CONFIG))
        with tempfile.TemporaryDirectory() as tmp:
            root = write_project(Path(tmp) / "p", changelog="# C\n\n## [1.0.0] - 2026-12-08\n\n- Fixed it.\n")
            scan = Path(tmp) / "scan.json"
            scan.write_text(json.dumps({"Results": [{"Target": "img", "Vulnerabilities": [
                {"Severity": "CRITICAL", "VulnerabilityID": "CVE-1", "PkgName": "libx", "InstalledVersion": "1"},
                {"Severity": "CRITICAL", "VulnerabilityID": "CVE-2", "PkgName": "liby", "InstalledVersion": "1", "FixedVersion": "2"},
            ]}]}))
            text = notes.build(cfg, root, "1.0.0", "release", "example-org/demo", image="ghcr.io/example-org/demo",
                               digest="sha256:" + "1" * 64, platforms={"linux/amd64": "sha256:" + "2" * 64}, minor_tag="move",
                               scan=scan, assets=["demo-1.0.0.jar", "SHA256SUMS", "demo-1.0.0-image.spdx.json"])
            self.assertIn("- Fixed it.", text)
            self.assertIn("[`org.example:demo-core:1.0.0`]", text)
            self.assertIn("Tags: `1.0.0` and `1.0`", text)
            self.assertIn("CVE-1 in libx", text)
            self.assertNotIn("CVE-2", text)
            self.assertIn("gh attestation verify demo-1.0.0.jar", text)
            self.assertNotIn("verify SHA256SUMS", text)
            rehearsal = notes.build(cfg, root, "1.0.0-rc.1", "rehearsal", "example-org/demo")
            self.assertIn("**Publish rehearsal**", rehearsal)
            self.assertIn("Validated by the Central Portal and dropped", rehearsal)
            self.assertIn("- Fixed it.", rehearsal)

    def test_verify_commands_name_the_signing_workflow_repository(self):
        # Die Attestierungen signiert der Release-Workflow in factory-pipelines; ohne --signer-repo scheitert verify
        cfg = config.parse(copy.deepcopy(BASE_CONFIG))
        with tempfile.TemporaryDirectory() as tmp:
            root = write_project(Path(tmp) / "p", changelog="# C\n\n## [1.0.0] - 2026-12-08\n\n- Fixed it.\n")
            text = notes.build(cfg, root, "1.0.0", "release", "example-org/demo", image="ghcr.io/example-org/demo",
                               digest="sha256:" + "1" * 64, assets=["demo-1.0.0.jar", "SHA256SUMS"],
                               signer_repo="thorsten-reitz/factory-pipelines")
            commands = [line for line in text.splitlines() if "gh attestation verify" in line]
            self.assertEqual(len(commands), 3, commands)  # angehängte Datei, Central-JAR, Image
            for command in commands:
                self.assertIn("--repo example-org/demo --signer-repo thorsten-reitz/factory-pipelines`", command)
            self.assertIn("gh attestation verify oci://ghcr.io/example-org/demo:1.0.0 --repo", text)

    def test_sbom_commands_name_what_the_workflow_attests(self):
        # Die SBOM des Images hängt am Digest der Plattform, nicht am Tag (Befund aus off-deploy 0.1.0)
        base = {"name": "demo", "image": {"name": "ghcr.io/example-org/demo", "platforms": ["linux/amd64", "linux/arm64"]}}
        with_jar = {"path": "target/demo.jar", "asset": "demo-{version}.jar", "sbom": {"path": "target/sbom.json"}}
        without_sbom = {"path": "target/demo.jar", "asset": "demo-{version}.jar"}
        owner = "--repo example-org/demo --signer-repo thorsten-reitz/factory-pipelines"
        amd64, arm64 = "sha256:" + "2" * 64, "sha256:" + "3" * 64

        def sbom_lines(cfg: dict, **image_args) -> list[str]:
            text = notes.build(config.parse(cfg), root, "1.0.0", "release", "example-org/demo",
                               assets=["demo-1.0.0.jar", "SHA256SUMS"], signer_repo="thorsten-reitz/factory-pipelines", **image_args)
            self.assertEqual("SBOM attestations:" in text, "--predicate-type" in text)
            return [line for line in text.splitlines() if "--predicate-type" in line]

        with tempfile.TemporaryDirectory() as tmp:
            root = write_project(Path(tmp) / "p", changelog="# C\n\n## [1.0.0] - 2026-12-08\n\n- Fixed it.\n")
            pushed = {"image": "ghcr.io/example-org/demo", "digest": "sha256:" + "1" * 64,
                      "platforms": {"linux/arm64": arm64, "linux/amd64": amd64}}
            spdx = [f"- `gh attestation verify oci://ghcr.io/example-org/demo@{digest} {owner} "
                    f"--predicate-type https://spdx.dev/Document/v2.3` (image, `{platform}`)"
                    for platform, digest in (("linux/amd64", amd64), ("linux/arm64", arm64))]
            cyclonedx = (f"- `gh attestation verify demo-1.0.0.jar {owner} "
                         "--predicate-type https://cyclonedx.org/bom` (`demo-1.0.0.cdx.json`)")
            self.assertEqual(sbom_lines(base, **pushed), spdx)
            self.assertEqual(sbom_lines({**base, "jar": with_jar}, **pushed), [cyclonedx, *spdx])
            self.assertEqual(sbom_lines({"name": "demo", "jar": with_jar}), [cyclonedx])
            self.assertEqual(sbom_lines({"name": "demo", "jar": without_sbom}), [])
            self.assertEqual(sbom_lines({"name": "demo", "central": copy.deepcopy(BASE_CONFIG["central"])}), [])

    def test_notes_command_passes_the_signer_repo(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            root = write_project(tmp / "p")
            (tmp / "assets").mkdir()
            (tmp / "assets" / "demo-0.2.0.jar").write_bytes(b"jar")
            result = run_cli(root, "notes", "0.2.0", "--mode", "dry-run", "--out", str(tmp / "notes.md"),
                             "--assets-dir", str(tmp / "assets"), "--signer-repo", "thorsten-reitz/factory-pipelines")
            self.assertEqual(result.code, 0, result)
            text = (tmp / "notes.md").read_text(encoding="utf-8")
            self.assertIn("gh attestation verify demo-0.2.0.jar --repo", text)
            self.assertIn("--signer-repo thorsten-reitz/factory-pipelines`", text)

    def test_rehearsal_banner_names_only_configured_targets(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = write_project(Path(tmp) / "p", changelog="# C\n\n## [1.0.0] - 2026-12-08\n\n- Fixed it.\n")
            image_only = config.parse({"name": "demo", "image": {"name": "ghcr.io/example-org/demo"}})
            central_only = config.parse({"name": "demo", "central": copy.deepcopy(BASE_CONFIG["central"])})

            def banner(cfg: dict) -> str:
                return notes.build(cfg, root, "1.0.0-rc.1", "rehearsal", "example-org/demo").splitlines()[0]

            self.assertIn("separate rehearsal name", banner(image_only))
            self.assertNotIn("Maven Central", banner(image_only))
            self.assertIn("Maven Central only validated", banner(central_only))
            self.assertNotIn("image", banner(central_only))
            self.assertTrue(banner(central_only).endswith("Do not use these files."))

    def test_collect_assets_and_checksums(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            root = write_project(tmp / "p")
            (tmp / "files").mkdir()
            (tmp / "files" / "demo-1.0.0.jar").write_bytes(b"jar")
            (tmp / "image").mkdir()
            (tmp / "image" / "image-oci.tar").write_bytes(b"tar")
            (tmp / "image" / "demo-1.0.0-image.spdx.json").write_text("{}")
            (tmp / "image" / "sboms.json").write_text("{}")
            result = run_cli(root, "collect-assets", "--files", str(tmp / "files"), "--image-dir", str(tmp / "image"), "--out", str(tmp / "assets"))
            self.assertEqual(result.code, 0, result)
            self.assertEqual(json.loads(result.outputs["assets"]), ["demo-1.0.0-image.spdx.json", "demo-1.0.0.jar", "SHA256SUMS"])
            sums = (tmp / "assets" / "SHA256SUMS").read_text()
            self.assertIn("  demo-1.0.0.jar\n", sums)
            self.assertNotIn("SHA256SUMS", sums)

    def test_image_sboms_per_platform(self):
        with tempfile.TemporaryDirectory() as tmp:
            archive = Path(tmp) / "image-oci.tar"
            digest, platforms, index = oci_archive(archive, ["linux/amd64", "linux/arm64"])
            self.assertEqual(image.archive_digest(archive), digest)
            self.assertEqual(image.platform_digests(index, ["linux/amd64", "linux/arm64"]), platforms)
            sboms = image.sboms(archive, digest, platforms)
            self.assertEqual({p: s["name"] for p, s in sboms.items()}, {"linux/amd64": "linux/amd64", "linux/arm64": "linux/arm64"})
            with self.assertRaisesRegex(Failure, "fehlen die Plattformen"):
                image.platform_digests(index, ["linux/amd64", "linux/s390x"])
            with self.assertRaisesRegex(Failure, "nicht das getestete Image"):
                image.sboms(archive, "sha256:" + "0" * 64, platforms)
            bare = Path(tmp) / "bare.tar"
            digest, platforms, _ = oci_archive(bare, ["linux/amd64"], with_sbom=False)
            with self.assertRaisesRegex(Failure, "keine SPDX-SBOM"):
                image.sboms(bare, digest, platforms)

    def test_labels(self):
        labels = {"org.opencontainers.image.version": "1.0.0", "org.opencontainers.image.revision": COMMIT, "org.opencontainers.image.source": "https://github.com/o/r"}
        self.assertEqual(image.label_problems(labels, "1.0.0", COMMIT, "https://github.com/o/r"), [])
        self.assertEqual(len(image.label_problems(labels, "1.0.1", "b" * 40, "https://github.com/o/r")), 2)


class JarsTest(unittest.TestCase):
    def test_implementation_version(self):
        cfg = config.parse(copy.deepcopy(BASE_CONFIG))
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for module, names in (("demo-core", ["demo-core-1.0.0.jar"]), ("demo-cli", ["demo-cli-1.0.0.jar", "demo-cli-1.0.0-all.jar"])):
                (root / module / "target").mkdir(parents=True)
                for name in names:
                    (root / module / "target" / name).write_bytes(jar_bytes({"META-INF/MANIFEST.MF": manifest("1.0.0")}))
            self.assertEqual(jars.problems(cfg, root, "1.0.0"), [])
            (root / "demo-core" / "target" / "demo-core-1.0.0.jar").write_bytes(jar_bytes({"META-INF/MANIFEST.MF": manifest(None)}))
            (root / "demo-cli" / "target" / "demo-cli-1.0.0-all.jar").unlink()
            self.assertEqual(
                jars.problems(cfg, root, "1.0.0"),
                ["demo-core/target/demo-core-1.0.0.jar: Implementation-Version ist None, erwartet 1.0.0",
                 "demo-cli/target/demo-cli-1.0.0-all.jar: fehlt nach dem Build"],
            )

    def test_probe(self):
        require(shutil.which("javac") is not None, "javac")
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            (tmp / "src").mkdir()
            (tmp / "src" / "Main.java").write_text(
                'public class Main { public static void main(String[] a) {'
                ' if (a.length > 0 && a[0].equals("version")) { System.out.println("demo 1.0.0 (commit x)"); } else { System.exit(3); } } }'
            )
            subprocess.run(["javac", "--release", "17", "-d", str(tmp / "classes"), str(tmp / "src" / "Main.java")], check=True)
            entries = {"META-INF/MANIFEST.MF": manifest("1.0.0", "Main")}
            jar = tmp / "demo.jar"
            import zipfile

            with zipfile.ZipFile(jar, "w") as archive:
                archive.writestr("META-INF/MANIFEST.MF", entries["META-INF/MANIFEST.MF"])
                archive.write(tmp / "classes" / "Main.class", "Main.class")
            self.assertIsNone(jars.probe_problem(jar, ["version"], "^demo {version} \\(", "1.0.0"))
            self.assertIn("erwartet passend", jars.probe_problem(jar, ["version"], "^demo {version}$", "1.0.0"))
            self.assertIn("endet mit 3", jars.probe_problem(jar, ["other"], "x", "1.0.0"))
            # Punkte der Version sind keine Platzhalter
            self.assertIsNotNone(jars.probe_problem(jar, ["version"], "^demo {version}", "1x0x0"))


class ReproducibleTest(unittest.TestCase):
    def run_build(self, command: str):
        with tempfile.TemporaryDirectory() as tmp:
            root = write_project(Path(tmp) / "p")
            (root / "build.py").write_text(command)
            env = {"BUILD": f'"{sys.executable}" build.py'}
            subprocess.run([sys.executable, "build.py"], cwd=root, check=True)
            cfg = json.loads((root / ".factory" / "release.json").read_text())
            cfg["build"] = {"reproducible": f'"{Path(sys.executable).as_posix()}" build.py'}
            (root / ".factory" / "release.json").write_text(json.dumps(cfg))
            return run_cli(root, "reproducible", "1.0.0", env=env)

    def test_identical(self):
        script = "import pathlib\nfor m in ('demo-core','demo-cli'):\n    p = pathlib.Path(m, 'target'); p.mkdir(parents=True, exist_ok=True)\n    (p / (m + '.jar')).write_bytes(b'same')\n"
        result = self.run_build(script)
        self.assertEqual(result.code, 0, result)
        self.assertIn("alle 2 verglichenen JARs", result.stderr)

    def test_second_build_may_build_less_but_not_the_published_jars(self):
        # erster Build: alle Module; zweiter Build (in der Kopie, ohne target/) nur demo-core
        script = (
            "import pathlib, os\n"
            "mods = ('demo-core',) if pathlib.Path('second').exists() else ('demo-core', 'demo-e2e', 'demo-cli')\n"
            "for m in mods:\n"
            "    p = pathlib.Path(m, 'target'); p.mkdir(parents=True, exist_ok=True)\n"
            "    (p / (m + '-1.0.0.jar')).write_bytes(b'same')\n"
            "pathlib.Path('second').touch()\n"
        )
        result = self.run_build(script)
        self.assertEqual(result.code, 1)
        self.assertIn("nicht verglichen (baut build.reproducible nicht): demo-e2e/target/demo-e2e-1.0.0.jar", result.stderr)
        self.assertIn("demo-cli/target/demo-cli-1.0.0.jar: fehlt im zweiten Build", result.stderr)

    def test_different(self):
        script = "import pathlib, time\np = pathlib.Path('demo-core', 'target'); p.mkdir(parents=True, exist_ok=True)\n(p / 'demo-core.jar').write_bytes(str(time.time_ns()).encode())\n"
        result = self.run_build(script)
        self.assertEqual(result.code, 1)
        self.assertIn("nicht bytegleich", result.stderr)


if __name__ == "__main__":
    unittest.main()
