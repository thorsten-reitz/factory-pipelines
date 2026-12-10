"""Konfiguration, Versionen, POMs, CHANGELOG, Ausgaben."""

import copy
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from support import BASE_CONFIG, CHANGELOG, ROOT, parse_outputs, run_cli, write_project

from factory_release import changelog, config, log, pom, versions
from factory_release.log import Failure


class ConfigTest(unittest.TestCase):
    def test_examples_are_valid(self):
        for path in (ROOT / "templates" / "release.example.json", ROOT / "examples" / "java-release" / ".factory" / "release.json"):
            with self.subTest(path=path.name):
                config.load(path)

    def test_defaults(self):
        parsed = config.parse(copy.deepcopy(BASE_CONFIG))
        self.assertEqual(parsed["java"], ["21"])
        self.assertEqual(parsed["environment"], "release")
        self.assertEqual(parsed["build"]["verify"], "./mvnw -B verify")
        modules = {m["artifactId"]: m for m in parsed["central"]["modules"]}
        self.assertEqual(modules["demo-parent"]["path"], ".")
        self.assertEqual(modules["demo-core"]["path"], "demo-core")
        self.assertEqual(modules["demo-cli"]["classifiers"], ["all"])
        self.assertEqual(parsed["image"]["rehearsal"], "ghcr.io/example-org/demo-rehearsal")
        self.assertEqual(parsed["image"]["platforms"], ["linux/amd64"])
        self.assertTrue(parsed["central"]["sbom"])
        # Ablegen ohne Tests, ITs (Failsafe) und Abdeckungsprüfung: die liefen in den Checks (off-core 0.2.0)
        for flag in ("-DskipTests", "-DskipITs", "-Djacoco.skip=true", "release-staging::file://$STAGING"):
            self.assertIn(flag, parsed["central"]["stage"])

    def test_every_problem_at_once(self):
        raw = {"name": "x", "javaa": ["21"], "java": ["21", "21"], "image": {"name": "GHCR.io/x:1"}, "jar": {"path": "a.jar", "asset": "a.jar"}}
        with self.assertRaises(Failure) as caught:
            config.parse(raw)
        message = str(caught.exception)
        self.assertIn('unbekannter Schlüssel "javaa"', message)
        self.assertIn("java: Einträge doppelt", message)
        self.assertIn("image.name", message)
        self.assertIn("jar.asset", message)

    def test_semantics(self):
        with self.assertRaisesRegex(Failure, "nichts zu veröffentlichen"):
            config.parse({"name": "x"})
        with self.assertRaisesRegex(Failure, "image.rehearsal muss sich"):
            config.parse({"name": "x", "image": {"name": "ghcr.io/o/x", "rehearsal": "ghcr.io/o/x"}})
        doubled = copy.deepcopy(BASE_CONFIG)
        doubled["central"]["modules"].append({"artifactId": "demo-core"})
        with self.assertRaisesRegex(Failure, "artifactId doppelt"):
            config.parse(doubled)

    def test_wrong_types(self):
        with self.assertRaisesRegex(Failure, r"central\.modules\[0\]: erwartet object"):
            config.parse({"name": "x", "central": {"namespace": "o", "modules": ["a"]}})
        with self.assertRaisesRegex(Failure, "image.scan: erwartet boolean"):
            config.parse({"name": "x", "image": {"name": "ghcr.io/o/x", "scan": "yes"}})


class VersionsTest(unittest.TestCase):
    def test_tags(self):
        self.assertEqual(versions.classify_tag("v1.2.3"), ("release", "1.2.3"))
        self.assertEqual(versions.classify_tag("v0.1.0-rc.1"), ("rehearsal", "0.1.0-rc.1"))
        for tag in ("v1.2", "1.2.3", "v01.2.3", "v1.2.3-rc.0", "v1.2.3-beta", "v1.2.3-rc1", "release-1.2.3", "v1.2.3.4"):
            with self.subTest(tag=tag):
                self.assertIsNone(versions.classify_tag(tag))

    def test_minor_tag(self):
        self.assertTrue(versions.minor_tag_moves("1.2.3", ["1.2.2", "1.3.0", "1.2", "latest", "1.2.4-rc.1"]))
        self.assertFalse(versions.minor_tag_moves("1.2.3", ["1.2.4"]))
        self.assertTrue(versions.minor_tag_moves("0.1.4", ["0.2.0", "0.1.3"]))

    def test_next_snapshot(self):
        self.assertEqual(versions.next_snapshot("1.2.3"), "1.2.4-SNAPSHOT")
        self.assertEqual(versions.base("1.2.3-rc.2"), "1.2.3")
        with self.assertRaises(Failure):
            versions.next_snapshot("1.2.3-rc.1")


class PomTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = write_project(Path(self.tmp.name) / "p")

    def tearDown(self):
        self.tmp.cleanup()

    def test_set_version_every_pom(self):
        pom.set_version(self.root, "0.2.0", "2026-12-08T00:00:00Z")
        for path in pom.pom_files(self.root):
            self.assertEqual(pom.pom_version(path)[1], "0.2.0")
        self.assertIn("<project.build.outputTimestamp>2026-12-08T00:00:00Z<", (self.root / "pom.xml").read_text())
        # die Abhängigkeit mit ${project.version} bleibt
        self.assertIn("${project.version}", (self.root / "demo-cli" / "pom.xml").read_text())
        self.assertEqual(pom.version_problems(self.root, "0.2.0"), [])

    def test_set_version_changes_nothing_on_error(self):
        cli = self.root / "demo-cli" / "pom.xml"
        cli.write_text(cli.read_text().replace("${project.version}", "0.1.0-SNAPSHOT"))
        before = {p: p.read_text() for p in pom.pom_files(self.root)}
        with self.assertRaisesRegex(Failure, "genau einmal"):
            pom.set_version(self.root, "0.2.0")
        self.assertEqual(before, {p: p.read_text() for p in pom.pom_files(self.root)})

    def test_snapshot_anywhere(self):
        pom.set_version(self.root, "0.2.0")
        core = self.root / "demo-core" / "pom.xml"
        core.write_text(core.read_text().replace("</project>", "  <properties><x>1.0-SNAPSHOT</x></properties>\n</project>"))
        problems = pom.version_problems(self.root, "0.2.0")
        self.assertEqual(len(problems), 1)
        self.assertIn("demo-core/pom.xml:", problems[0])

    def test_wrong_version(self):
        problems = pom.version_problems(self.root, "0.1.0")
        self.assertTrue(any("hat Version 0.1.0-SNAPSHOT" in p for p in problems))


class ChangelogTest(unittest.TestCase):
    def test_sections(self):
        found = changelog.sections(CHANGELOG)
        self.assertEqual(set(found), {"Unreleased", "0.1.0"})
        self.assertNotIn("[0.1.0]:", found["0.1.0"])

    def test_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "CHANGELOG.md"
            path.write_text(CHANGELOG)
            self.assertIn("First release", changelog.section_for(path, "0.1.0", fallback=False))
            self.assertIn("Something new", changelog.section_for(path, "0.2.0", fallback=True))
            self.assertIn("First release", changelog.section_for(path, "0.1.0-rc.1", fallback=True))
            with self.assertRaises(Failure):
                changelog.section_for(path, "0.2.0", fallback=False)

    def test_add_unreleased(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "CHANGELOG.md"
            path.write_text("# Changelog\n\n## [0.1.0] - 2026-11-01\n\n- x\n")
            self.assertTrue(changelog.add_unreleased(path))
            self.assertFalse(changelog.add_unreleased(path))
            self.assertIn("## [Unreleased]\n\n## [0.1.0]", path.read_text())


class OutputTest(unittest.TestCase):
    def test_outputs_go_to_github_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "out"
            with mock.patch.dict(os.environ, {"GITHUB_OUTPUT": str(target)}):
                log.write_outputs({"a": "1", "b": "zwei\nzeilen"})
            self.assertEqual(parse_outputs(target.read_text()), {"a": "1", "b": "zwei\nzeilen"})

    def test_cli_stdout_stays_empty_in_actions(self):
        """Lehre aus off-catalogue: Annotationen nie auf stdout, Ergebnisse nur über $GITHUB_OUTPUT."""
        with tempfile.TemporaryDirectory() as tmp:
            root = write_project(Path(tmp) / "p")
            result = run_cli(root, "check-version", "0.1.0", "--changelog", "warn")
            self.assertEqual(result.code, 1)  # POMs stehen auf SNAPSHOT
            self.assertEqual(result.stdout, "")
            self.assertIn("::error::Versionsprüfung fehlgeschlagen", result.stderr)

            result = run_cli(root, "set-version", "0.2.0")
            self.assertEqual((result.code, result.stdout), (0, ""), result)
            result = run_cli(root, "check-version", "0.2.0", "--changelog", "warn")
            self.assertEqual((result.code, result.stdout), (0, ""), result)
            self.assertIn("::warning::CHANGELOG.md hat keinen Abschnitt [0.2.0]", result.stderr)

            result = run_cli(root, "next-snapshot", "0.2.0")
            self.assertEqual(result.stdout, "")
            self.assertEqual(result.outputs["next"], "0.2.1-SNAPSHOT")
            self.assertEqual(result.outputs["branch"], "release/next-snapshot-0.2.0")
            self.assertEqual(result.outputs["message"], "chore(release): prepare the next development version 0.2.1-SNAPSHOT")

    def test_outside_actions_results_on_stdout(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = write_project(Path(tmp) / "p", version="0.2.0")
            result = run_cli(root, "next-snapshot", "0.2.0", actions=False)
            self.assertEqual(result.code, 0, result)
            self.assertIn("next=0.2.1-SNAPSHOT\n", result.stdout)
            self.assertNotIn("::", result.stdout)


class PrepareVersionTest(unittest.TestCase):
    def test_unreleased_becomes_the_version(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = write_project(Path(tmp) / "p")
            result = run_cli(root, "prepare-version", "0.2.0", "--date", "2026-12-08")
            self.assertEqual(result.code, 0, result)
            text = (root / "CHANGELOG.md").read_text()
            self.assertIn("## [0.2.0] - 2026-12-08\n\n### Added\n\n- Something new.", text)
            self.assertNotIn("Unreleased", text)
            self.assertEqual(pom.project_version(root), "0.2.0")
            self.assertIn("2026-12-08T00:00:00Z", (root / "pom.xml").read_text())

    def test_nothing_to_release(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = write_project(Path(tmp) / "p", changelog="# Changelog\n\n## [Unreleased]\n\n## [0.1.0]\n\n- x\n")
            before = (root / "pom.xml").read_text()
            result = run_cli(root, "prepare-version", "0.2.0")
            self.assertEqual(result.code, 1)
            self.assertEqual(before, (root / "pom.xml").read_text())


if __name__ == "__main__":
    unittest.main()
