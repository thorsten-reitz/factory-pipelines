"""Maven Central: Staging prüfen, signieren, Bundle prüfen, Central Portal (Release, Probelauf, Fehler)."""

import copy
import json
import os
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from support import (
    BASE_CONFIG,
    FakeCentral,
    FakeMavenRepo,
    gpg_works,
    jar_bytes,
    manifest,
    require,
    run_cli,
    staging_files,
    write_project,
    write_tree,
)

from factory_release import central, config, gpg
from factory_release.log import Failure

CONFIG = config.parse(copy.deepcopy(BASE_CONFIG))
GP = "org/example"


class StagingCheckTest(unittest.TestCase):
    def test_valid(self):
        self.assertEqual(central.check_primary(staging_files(), CONFIG, "1.0.0"), [])

    def test_collect_skips_checksums_metadata_and_excluded(self):
        cfg = copy.deepcopy(CONFIG)
        cfg["central"]["exclude"] = ["*-tests.jar"]
        with tempfile.TemporaryDirectory() as tmp:
            files = staging_files()
            files[f"{GP}/demo-core/1.0.0/demo-core-1.0.0-tests.jar"] = b"x"
            files[f"{GP}/demo-core/1.0.0/demo-core-1.0.0.jar.sha1"] = b"x"
            files[f"{GP}/demo-core/maven-metadata.xml"] = b"<metadata/>"
            write_tree(Path(tmp), files)
            primary, skipped = central.collect(Path(tmp), cfg["central"])
        self.assertEqual(skipped, [f"{GP}/demo-core/1.0.0/demo-core-1.0.0-tests.jar"])
        self.assertEqual(set(primary), set(staging_files()))

    def problems(self, change):
        files = staging_files()
        change(files)
        return central.check_primary(files, CONFIG, "1.0.0")

    def test_missing_and_unexpected(self):
        problems = self.problems(lambda f: f.pop(f"{GP}/demo-cli/1.0.0/demo-cli-1.0.0-all.jar"))
        self.assertEqual(problems, [f"fehlt: {GP}/demo-cli/1.0.0/demo-cli-1.0.0-all.jar"])
        problems = self.problems(lambda f: f.update({f"{GP}/demo-e2e/1.0.0/demo-e2e-1.0.0.pom": b"<project/>"}))
        self.assertEqual(problems, [f"nicht erwartet (in central.modules aufnehmen, central.exclude oder maven.deploy.skip): ['{GP}/demo-e2e/1.0.0/demo-e2e-1.0.0.pom']"])

    def test_pom_metadata(self):
        def strip(f):
            pom = f"{GP}/demo-core/1.0.0/demo-core-1.0.0.pom"
            f[pom] = f[pom].replace(b"<description>d</description>", b"")
            parent = f"{GP}/demo-parent/1.0.0/demo-parent-1.0.0.pom"
            f[parent] = f[parent].replace(b"<developers>", b"<x>").replace(b"</developers>", b"</x>")

        problems = self.problems(strip)
        self.assertIn(f"{GP}/demo-core/1.0.0/demo-core-1.0.0.pom: kein <description> (Central verlangt es in jedem POM)", problems)
        self.assertEqual(sum("keine <developers>" in p for p in problems), 3, "das Parent-POM vererbt an alle Module")

    def test_license(self):
        def mit(f):
            parent = f"{GP}/demo-parent/1.0.0/demo-parent-1.0.0.pom"
            f[parent] = f[parent].replace(b"Apache License, Version 2.0", b"MIT").replace(b"apache.org/licenses/LICENSE-2.0", b"x")

        self.assertEqual(sum("Lizenz ist nicht Apache-2.0" in p for p in self.problems(mit)), 3)

        def license_file(f):
            f[f"{GP}/demo-core/1.0.0/demo-core-1.0.0.jar"] = jar_bytes({"META-INF/MANIFEST.MF": manifest("1.0.0")})

        self.assertEqual(self.problems(license_file), [f"{GP}/demo-core/1.0.0/demo-core-1.0.0.jar: kein META-INF/LICENSE"])

    def test_snapshot_and_version(self):
        def snapshot(f):
            pom = f"{GP}/demo-cli/1.0.0/demo-cli-1.0.0.pom"
            f[pom] = f[pom].replace(b"</project>", b"<properties><x>2-SNAPSHOT</x></properties></project>")
            f[f"{GP}/demo-cli/1.0.0/demo-cli-1.0.0-all.jar"] = jar_bytes({"META-INF/MANIFEST.MF": manifest("0.9.0"), "META-INF/LICENSE": "Apache License"})

        problems = self.problems(snapshot)
        self.assertIn(f"{GP}/demo-cli/1.0.0/demo-cli-1.0.0.pom: nennt eine SNAPSHOT-Version", problems)
        self.assertIn(f"{GP}/demo-cli/1.0.0/demo-cli-1.0.0-all.jar: Implementation-Version ist '0.9.0', erwartet 1.0.0", problems)

    def test_sbom_against_runtime_dependencies(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for module in ("demo-core", "demo-cli"):
                (root / module / "target").mkdir(parents=True)
                (root / module / "target" / "runtime-dependencies.txt").write_text("The following files have been resolved:\n   none\n")
            (root / "target").mkdir()
            (root / "target" / "runtime-dependencies.txt").write_text("")
            (root / "demo-cli" / "target" / "runtime-dependencies.txt").write_text(
                "The following files have been resolved:\n   org.example:demo-core:jar:1.0.0:compile -- module demo.core\n"
            )
            problems = central.check_primary(staging_files(), CONFIG, "1.0.0", root)
        self.assertEqual(len(problems), 1)
        self.assertIn("demo-cli-1.0.0-cyclonedx.json: Komponenten weichen", problems[0])
        self.assertIn("org.example:demo-core:1.0.0", problems[0])


class BundleTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        require(gpg_works(), "gpg")

    def test_sign_bundle_and_verify(self):
        with tempfile.TemporaryDirectory() as tmp, gpg.temp_home() as home:
            staging = Path(tmp) / "staging"
            write_tree(staging, staging_files())
            primary, _ = central.collect(staging, CONFIG["central"])
            key = gpg.throwaway(home)
            bundle = Path(tmp) / "bundle.zip"
            self.assertEqual(central.build_bundle(primary, key, bundle), len(primary))
            self.assertEqual(central.check_bundle(bundle, CONFIG, "1.0.0", verify_home=home), [])
            names = zipfile.ZipFile(bundle).namelist()
            self.assertEqual(len(names), 4 * len(primary))
            self.assertFalse(any("maven-metadata" in n for n in names))

            # eine nachträglich geänderte Datei: Prüfsummen und Signatur passen nicht mehr
            tampered = Path(tmp) / "tampered.zip"
            with zipfile.ZipFile(bundle) as source, zipfile.ZipFile(tampered, "w") as target:
                for name in source.namelist():
                    data = source.read(name)
                    if name.endswith("demo-core-1.0.0.pom"):
                        data = data.replace(b"<name>", b"<name>x")
                    target.writestr(name, data)
            problems = central.check_bundle(tampered, CONFIG, "1.0.0", verify_home=home)
            self.assertTrue(any("Prüfsumme passt nicht" in p for p in problems))
            self.assertTrue(any("Signatur ungültig" in p for p in problems))

    def test_cli_bundle_with_throwaway_key(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = write_project(Path(tmp) / "p")
            write_tree(Path(tmp) / "staging", staging_files())
            result = run_cli(root, "bundle", "1.0.0", "--staging", str(Path(tmp) / "staging"), "--out", str(Path(tmp) / "b.zip"), "--throwaway")
            self.assertEqual(result.code, 0, result)
            self.assertEqual(result.stdout, "")
            self.assertEqual(result.outputs["files"], str(len(staging_files())))


class PortalTest(unittest.TestCase):
    def setUp(self):
        self.env = mock.patch.dict(os.environ, {"CENTRAL_POLL_SECONDS": "0", "FACTORY_RELEASE_RETRY_DELAY": "0"})
        self.env.start()
        self.tmp = tempfile.TemporaryDirectory()
        self.bundle = Path(self.tmp.name) / "bundle.zip"
        self.bundle.write_bytes(b"PK")

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def test_release_waits_until_published(self):
        with FakeCentral() as portal:
            state = central.publish(central.Portal("user", "secret", portal.url), self.bundle, "demo 1.0.0", rehearsal=False, sleep=lambda s: None)
        self.assertEqual(state, "PUBLISHED")
        self.assertEqual(portal.uploads[0]["query"], {"name": "demo 1.0.0", "publishingType": "AUTOMATIC"})
        self.assertEqual(portal.dropped, [])

    def test_rehearsal_validates_and_drops(self):
        with FakeCentral(states=["PENDING", "VALIDATING", "VALIDATED"]) as portal:
            state = central.publish(central.Portal("user", "secret", portal.url), self.bundle, "demo 1.0.0-rc.1", rehearsal=True, sleep=lambda s: None)
        self.assertEqual(state, "VALIDATED")
        self.assertEqual(portal.uploads[0]["query"]["publishingType"], "USER_MANAGED")
        self.assertEqual(portal.dropped, ["deployment-1"])

    def test_failed_shows_portal_messages(self):
        errors = {"pkg:maven/org.example/demo-core@1.0.0": ["Invalid signature"]}
        with FakeCentral(states=["PENDING", "FAILED"], errors=errors) as portal:
            with self.assertRaises(Failure) as caught:
                central.publish(central.Portal("user", "secret", portal.url), self.bundle, "demo", rehearsal=False, sleep=lambda s: None)
        self.assertIn("Invalid signature", str(caught.exception))
        self.assertIn("nichts veröffentlicht", str(caught.exception))

    def test_wrong_credentials(self):
        with FakeCentral() as portal:
            with self.assertRaises(central.PortalError) as caught:
                central.Portal("user:secret", "", portal.url).published("org.example", "demo-core", "1.0.0")
        self.assertIn("lehnt die Zugangsdaten ab", str(caught.exception))

    def test_cli_skips_upload_when_already_published(self):
        with FakeCentral(published=True) as portal:
            root = write_project(Path(self.tmp.name) / "p")
            env = {"CENTRAL_PORTAL_URL": portal.url, "MAVEN_CENTRAL_USERNAME": "user", "MAVEN_CENTRAL_TOKEN": "secret"}
            result = run_cli(root, "central-publish", "1.0.0", "--bundle", str(self.bundle), "--mode", "release", env=env)
        self.assertEqual(result.code, 0, result)
        self.assertEqual(result.outputs, {"state": "PUBLISHED"})
        self.assertEqual(portal.uploads, [])
        self.assertIn("nicht erneut hochgeladen", result.stderr)

    def test_released_in_repository(self):
        with FakeMavenRepo({"/org/example/demo-core/1.0.0/demo-core-1.0.0.pom"}) as repo:
            with mock.patch.dict(os.environ, {"MAVEN_REPO_URL": repo.url}):
                self.assertTrue(central.released_in_repository("org.example", "demo-core", "1.0.0"))
                self.assertFalse(central.released_in_repository("org.example", "demo-core", "1.0.1"))
        with FakeMavenRepo(status=500) as repo:
            with mock.patch.dict(os.environ, {"MAVEN_REPO_URL": repo.url}):
                with self.assertRaises(Failure):
                    central.released_in_repository("org.example", "demo-core", "1.0.0")


if __name__ == "__main__":
    unittest.main()
