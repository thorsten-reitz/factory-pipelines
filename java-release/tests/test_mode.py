"""Erster Job: Release, Probelauf oder Trockenlauf und die Prüfungen vor dem Build."""

import copy
import tempfile
import unittest
from pathlib import Path

from support import BASE_CONFIG, FakeGitHub, FakeMavenRepo, SkopeoState, git, git_project, run_cli


class ModeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.root, self.commit = git_project(self.dir / "p")
        self.skopeo = SkopeoState(self.dir)
        self.github = FakeGitHub().__enter__()
        self.maven = FakeMavenRepo().__enter__()

    def tearDown(self):
        self.github.__exit__()
        self.maven.__exit__()
        self.tmp.cleanup()

    def prepare(self, event: str, ref_type: str = "", ref: str = "", **extra) -> object:
        env = {
            "GITHUB_EVENT_NAME": event,
            "GITHUB_REF_TYPE": ref_type,
            "GITHUB_REF_NAME": ref,
            "GITHUB_REPOSITORY": "example-org/demo",
            "GITHUB_API_URL": self.github.url,
            "GITHUB_TOKEN": "t",
            "REGISTRY_USER": "bot",
            "REGISTRY_TOKEN": "t",
            "MAVEN_REPO_URL": self.maven.url,
            "DEFAULT_BRANCH": "main",
            **self.skopeo.env(),
            **extra,
        }
        return run_cli(self.root, "prepare", env=env)

    # --- Trockenläufe ---

    def test_pull_request_is_a_dry_run(self):
        result = self.prepare("pull_request")
        self.assertEqual(result.code, 0, result)
        self.assertEqual(result.stdout, "")
        out = result.outputs
        self.assertEqual((out["mode"], out["version"], out["dry-run"], out["changelog"]), ("dry-run", "0.1.0", "true", "warn"))
        self.assertEqual(out["commit"], self.commit)
        self.assertEqual(out["image"], "")
        self.assertEqual(out["java"], '["21"]')
        self.assertEqual(out["local-image"], "localhost:5000/demo")
        self.assertEqual(self.github.requests, [], "ein Trockenlauf fragt GitHub nicht")

    def test_manual_dry_run_with_version_is_strict(self):
        result = self.prepare("workflow_dispatch", INPUT_DRY_RUN="true", INPUT_VERSION="0.3.0")
        self.assertEqual((result.outputs["version"], result.outputs["changelog"]), ("0.3.0", "strict"))

    def test_manual_release_refused(self):
        result = self.prepare("workflow_dispatch", INPUT_DRY_RUN="false")
        self.assertEqual(result.code, 1)
        self.assertIn("nur ein Trockenlauf", result.stderr)

    def test_branch_push_needs_dry_run(self):
        self.assertEqual(self.prepare("push", "branch", "main").code, 1)
        self.assertEqual(self.prepare("push", "branch", "main", INPUT_DRY_RUN="true").outputs["mode"], "dry-run")

    # --- Tags ---

    def tag(self, name: str) -> None:
        git(self.root, "tag", name)
        self.github.tags[name] = self.commit

    def test_wrong_tag_forms(self):
        for tag in ("v1.2", "1.2.3", "v1.2.3-beta.1"):
            with self.subTest(tag=tag):
                result = self.prepare("push", "tag", tag)
                self.assertEqual(result.code, 1)
                self.assertIn("es wird nichts gebaut", result.stderr)
                self.assertEqual(result.outputs, {})

    def test_release(self):
        self.tag("v0.2.0")
        result = self.prepare("push", "tag", "v0.2.0")
        self.assertEqual(result.code, 0, result)
        out = result.outputs
        self.assertEqual((out["mode"], out["version"], out["changelog"], out["image"]), ("release", "0.2.0", "strict", "ghcr.io/example-org/demo"))
        self.assertIn("Freigabe durch maintainer", result.stderr)
        self.assertNotIn("::warning::", result.stderr)
        # Image-Tag gelesen, Maven Central gefragt
        self.assertTrue(any("inspect" in call for call in self.skopeo.calls()))
        self.assertEqual([r[1] for r in self.maven.requests], ["/org/example/demo-parent/0.2.0/demo-parent-0.2.0.pom"])

    def test_rehearsal(self):
        self.tag("v0.2.0-rc.1")
        result = self.prepare("push", "tag", "v0.2.0-rc.1")
        self.assertEqual(result.code, 0, result)
        self.assertEqual((result.outputs["mode"], result.outputs["version"]), ("rehearsal", "0.2.0-rc.1"))
        self.assertEqual(result.outputs["image"], "ghcr.io/example-org/demo-rehearsal")
        self.assertEqual(self.maven.requests, [], "ein Probelauf veröffentlicht nie auf Central, also keine Prüfung")

    def test_tag_not_on_main(self):
        git(self.root, "commit", "--allow-empty", "-q", "-m", "side")
        self.tag("v0.2.0")
        result = self.prepare("push", "tag", "v0.2.0")
        self.assertEqual(result.code, 1)
        self.assertIn("nicht auf main", result.stderr)

    def test_already_released_and_unprotected_environment_reported_together(self):
        self.tag("v0.2.0")
        self.github.releases.append({"id": 9, "tag_name": "v0.2.0", "draft": False})
        self.github.environments["release"] = {"protection_rules": []}
        self.skopeo.set_tag("ghcr.io/example-org/demo", "0.2.0", b'{"schemaVersion":2}')
        self.maven.existing.add("/org/example/demo-parent/0.2.0/demo-parent-0.2.0.pom")
        result = self.prepare("push", "tag", "v0.2.0")
        self.assertEqual(result.code, 1)
        for text in ("GitHub Release v0.2.0", "Image-Tag ghcr.io/example-org/demo:0.2.0", "auf Maven Central", "keine Pflicht-Freigabe"):
            self.assertIn(text, result.stderr)
        self.assertIn("(4):", result.stderr)

    def test_missing_environment(self):
        self.tag("v0.2.0")
        del self.github.environments["release"]
        result = self.prepare("push", "tag", "v0.2.0")
        self.assertEqual(result.code, 1)
        self.assertIn("die Umgebung 'release' gibt es nicht", result.stderr)

    def test_registry_read_error_is_an_error_not_unpublished(self):
        """Lehre aus off-catalogue: ein Lesefehler darf nie als "nicht veröffentlicht" durchgehen."""
        self.tag("v0.2.0")
        self.skopeo.data["broken"].append("ghcr.io/example-org/demo")
        self.skopeo.save()
        result = self.prepare("push", "tag", "v0.2.0")
        self.assertEqual(result.code, 1)
        self.assertIn("nicht prüfbar, ob ghcr.io/example-org/demo:0.2.0 existiert", result.stderr)
        self.assertEqual(sum(1 for c in self.skopeo.calls() if c[0] == "inspect"), 3, "vorübergehende Fehler werden wiederholt")

    def test_ghcr_denied_only_unpublished_if_package_api_says_404(self):
        self.tag("v0.2.0")
        self.skopeo.data["denied"].append("ghcr.io/example-org/demo")
        self.skopeo.save()
        result = self.prepare("push", "tag", "v0.2.0")
        self.assertEqual(result.code, 0, result)
        self.assertIn("das Paket gibt es laut Paket-API noch nicht", result.stderr)
        paths = [r[1] for r in self.github.requests]
        self.assertIn("/orgs/example-org/packages/container/demo", paths)
        self.assertIn("/users/example-org/packages/container/demo", paths)

        self.github.packages["demo"] = 200
        result = self.prepare("push", "tag", "v0.2.0")
        self.assertEqual(result.code, 1)
        self.assertIn("Zugriff verweigert", result.stderr)

    def test_github_error_is_not_unreleased(self):
        self.tag("v0.2.0")
        self.github.fail_releases = 502
        result = self.prepare("push", "tag", "v0.2.0", FACTORY_RELEASE_RETRY_DELAY="0")
        self.assertEqual(result.code, 1)
        self.assertIn("nicht prüfbar, ob das GitHub Release v0.2.0 existiert", result.stderr)

    def test_tag_rule_warning(self):
        self.tag("v0.2.0")
        self.github.rulesets[0]["bypass_actors"] = [{"actor_type": "RepositoryRole"}]
        result = self.prepare("push", "tag", "v0.2.0")
        self.assertEqual(result.code, 0, result)
        self.assertIn("::warning::Tag-Regel 'tags' hat Ausnahmen", result.stderr)
        self.github.rulesets.clear()
        result = self.prepare("push", "tag", "v0.2.0")
        self.assertIn("keine aktive Tag-Regel", result.stderr)

    @staticmethod
    def ruleset(id_: int, name: str, include: list[str], rules: list[str], bypass: bool = False, exclude=None) -> dict:
        return {
            "id": id_, "name": name, "target": "tag", "enforcement": "active",
            "conditions": {"ref_name": {"include": include, "exclude": exclude or []}},
            "rules": [{"type": t} for t in rules],
            "bypass_actors": [{"actor_type": "RepositoryRole"}] if bypass else [],
        }

    def test_tag_rules_all_rulesets_count_in_any_order(self):
        # off-engine: "[tf] Prevent tag deletion" mit Admin-Bypass vor "Release tags" ohne Bypass
        self.tag("v0.2.0")
        with_bypass = self.ruleset(1, "[tf] Prevent tag deletion", ["~ALL"], ["deletion", "update"], bypass=True)
        strict = self.ruleset(2, "Release tags", ["refs/tags/v*"], ["deletion", "update"])
        for order in ([with_bypass, strict], [strict, with_bypass]):
            self.github.rulesets[:] = order
            result = self.prepare("push", "tag", "v0.2.0")
            self.assertEqual(result.code, 0, result)
            self.assertNotIn("::warning::Tag-Regel", result.stderr)
            self.assertNotIn("keine aktive Tag-Regel", result.stderr)
            self.assertIn("Tag-Schutz: v0.2.0", result.stderr)

    def test_tag_rules_combine_and_match_patterns(self):
        self.tag("v0.2.0")
        # Regeln zweier Regelsätze ohne Bypass ergeben zusammen den Schutz; '**' und '*' decken v-Tags ab
        self.github.rulesets[:] = [
            self.ruleset(1, "no deletion", ["refs/tags/**"], ["deletion"]),
            self.ruleset(2, "no update", ["refs/tags/*"], ["non_fast_forward"]),
        ]
        result = self.prepare("push", "tag", "v0.2.0")
        self.assertIn("Tag-Schutz: v0.2.0", result.stderr)
        # exclude nimmt den Tag heraus; ein Muster mit '/' passt nicht über '*'
        self.github.rulesets[:] = [
            self.ruleset(1, "all but v0", ["~ALL"], ["deletion", "update"], exclude=["refs/tags/v0.*"]),
            self.ruleset(2, "nested only", ["refs/tags/*/v*"], ["deletion", "update"]),
        ]
        result = self.prepare("push", "tag", "v0.2.0")
        self.assertIn("keine aktive Tag-Regel gefunden, die v0.2.0", result.stderr)
        # nur mit Bypass geschützt: Warnung nennt alle betroffenen Regelsätze
        self.github.rulesets[:] = [
            self.ruleset(1, "a", ["refs/tags/v*.*.*"], ["deletion"], bypass=True),
            self.ruleset(2, "b", ["refs/tags/v*"], ["update"], bypass=True),
        ]
        result = self.prepare("push", "tag", "v0.2.0")
        self.assertIn("::warning::Tag-Regeln 'a', 'b' haben Ausnahmen", result.stderr)

    def test_ref_pattern(self):
        from factory_release.mode import ref_pattern

        self.assertTrue(ref_pattern("refs/tags/v*").match("refs/tags/v1.2.3"))
        self.assertTrue(ref_pattern("refs/tags/v*.*.*").match("refs/tags/v1.2.3"))
        self.assertTrue(ref_pattern("refs/tags/**").match("refs/tags/a/b"))
        self.assertFalse(ref_pattern("refs/tags/*").match("refs/tags/a/b"))
        self.assertFalse(ref_pattern("refs/tags/v?").match("refs/tags/v10"))
        self.assertFalse(ref_pattern("refs/tags/v1.*").match("refs/tags/v10.0.0"))

    def test_without_image_and_central(self):
        config = copy.deepcopy(BASE_CONFIG)
        del config["image"], config["central"]
        config["jar"] = {"path": "demo-cli/target/demo.jar", "asset": "demo-{version}.jar"}
        (self.root / ".factory" / "release.json").write_text(__import__("json").dumps(config))
        git(self.root, "commit", "-qam", "jar only")
        self.commit = git(self.root, "rev-parse", "HEAD")
        git(self.root, "update-ref", "refs/remotes/origin/main", self.commit)
        self.tag("v0.2.0")
        result = self.prepare("push", "tag", "v0.2.0")
        self.assertEqual(result.code, 0, result)
        self.assertEqual((result.outputs["image-enabled"], result.outputs["central"], result.outputs["files"]), ("false", "false", "true"))
        self.assertEqual(result.outputs["jar-asset"], "demo-0.2.0.jar")
        self.assertEqual(self.skopeo.calls(), [])


if __name__ == "__main__":
    unittest.main()
