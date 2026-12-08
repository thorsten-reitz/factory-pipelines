"""Der Weg der Veröffentlichung von Anfang bis Ende, mit echten Werkzeugen statt der Workflow-YAML:
ein mit buildx gebautes Image (SBOM, Provenienz, zwei Plattformen) in einer echten Registry, echtes skopeo,
echtes gpg mit einem Schlüssel aus GPG_PRIVATE_KEY; Central Portal und GitHub-API als Fakes.

Läuft nur mit E2E_REGISTRY (z. B. localhost:5000, Job java-release-publish-path in self-test.yml).
"""

import copy
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from support import (
    BASE_CONFIG,
    FakeCentral,
    FakeGitHub,
    git_project,
    gpg_works,
    require,
    run_cli,
    staging_files,
    write_tree,
)

REGISTRY = os.environ.get("E2E_REGISTRY", "")


@unittest.skipUnless(REGISTRY, "E2E_REGISTRY nicht gesetzt")
class PublishPathTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        require(shutil.which("skopeo") is not None, "skopeo")
        require(shutil.which("docker") is not None, "docker")
        require(gpg_works(), "gpg")

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        cfg = copy.deepcopy(BASE_CONFIG)
        cfg["image"] = {"name": f"{REGISTRY}/e2e/demo", "platforms": ["linux/amd64", "linux/arm64"]}
        cfg["central"]["licenseInJars"] = True
        changelog = "# Changelog\n\n## [Unreleased]\n\n## [1.0.0] - 2026-12-08\n\n### Added\n\n- Everything.\n"
        self.root, self.commit = git_project(self.dir / "p", version="1.0.0", config=cfg, changelog=changelog)
        self.github = FakeGitHub().__enter__()
        self.central = FakeCentral().__enter__()
        self.github.tags["v1.0.0"] = self.commit
        self.github.tags["v1.0.0-rc.1"] = self.commit

    def tearDown(self):
        self.github.__exit__()
        self.central.__exit__()
        self.tmp.cleanup()

    def env(self, **extra):
        return {
            "GITHUB_REPOSITORY": "example-org/demo", "GITHUB_API_URL": self.github.url, "GITHUB_TOKEN": "t",
            "CENTRAL_PORTAL_URL": self.central.url, "MAVEN_CENTRAL_USERNAME": "user", "MAVEN_CENTRAL_TOKEN": "secret",
            "GPG_PRIVATE_KEY": self.key, "GPG_PASSPHRASE": self.passphrase, **extra,
        }

    def build_image(self, version: str) -> str:
        context = self.dir / "context"
        context.mkdir(exist_ok=True)
        (context / "Dockerfile").write_text("FROM scratch\nARG APP_VERSION\nCOPY hello /hello\n")
        (context / "hello").write_text(f"hello {version}\n")
        metadata = self.dir / "metadata.json"
        subprocess.run(
            ["docker", "buildx", "build", "--platform", "linux/amd64,linux/arm64", "--sbom=true", "--provenance=mode=max",
             "--label", f"org.opencontainers.image.version={version}", "--label", f"org.opencontainers.image.revision={self.commit}",
             "--label", "org.opencontainers.image.source=https://github.com/example-org/demo",
             "--tag", f"{REGISTRY}/e2e/build:{version}", "--push", "--metadata-file", str(metadata), str(context)],
            check=True,
        )
        return json.loads(metadata.read_text())["containerimage.digest"]

    def signing_key(self) -> None:
        """Ein Schlüssel mit Signier-Unterschlüssel; exportiert wird nur der Unterschlüssel, wie im Runbook."""
        home = self.dir / "gnupg"
        home.mkdir(mode=0o700)
        self.passphrase = "e2e-passphrase"
        gpg = ["gpg", "--homedir", str(home), "--batch", "--pinentry-mode", "loopback", "--passphrase", self.passphrase]
        subprocess.run([*gpg, "--quick-generate-key", "e2e <e2e@invalid>", "ed25519", "cert", "1d"], check=True, capture_output=True)
        fpr = subprocess.run(["gpg", "--homedir", str(home), "--batch", "--with-colons", "--list-keys"], capture_output=True, text=True).stdout
        fingerprint = next(line.split(":")[9] for line in fpr.splitlines() if line.startswith("fpr"))
        subprocess.run([*gpg, "--quick-add-key", fingerprint, "ed25519", "sign", "1d"], check=True, capture_output=True)
        self.key = subprocess.run([*gpg, "--armor", "--export-secret-subkeys", fingerprint], check=True, capture_output=True, text=True).stdout
        subprocess.run(["gpgconf", "--homedir", str(home), "--kill", "gpg-agent"], capture_output=True)

    def test_release_then_rerun(self):
        self.signing_key()
        digest = self.build_image("1.0.0")
        built = f"{REGISTRY}/e2e/build@{digest}"

        # Build-Stufe: Digests, Labels, Export mit SBOMs je Plattform
        result = run_cli(self.root, "image-digests", built)
        self.assertEqual(result.code, 0, result)
        platforms = result.outputs["platforms"]
        self.assertEqual(set(json.loads(platforms)), {"linux/amd64", "linux/arm64"})
        result = run_cli(self.root, "check-image", built, "1.0.0", "--commit", self.commit, "--source", "https://github.com/example-org/demo")
        self.assertEqual(result.code, 0, result)
        image_dir = self.dir / "image"
        result = run_cli(self.root, "export-image", built, "1.0.0", "--digest", digest, "--platforms", platforms, "--out", str(image_dir))
        self.assertEqual(result.code, 0, result)
        self.assertEqual(sorted(json.loads((image_dir / "sboms.json").read_text()).values()),
                         ["demo-1.0.0-image-amd64.spdx.json", "demo-1.0.0-image-arm64.spdx.json"])

        staging = self.dir / "staging"
        write_tree(staging, staging_files("1.0.0"))

        # Veröffentlichung
        result = run_cli(self.root, "preflight", "1.0.0", "--mode", "release", "--commit", self.commit, env=self.env())
        self.assertEqual(result.code, 0, result)
        self.assertNotIn("Hauptschlüssel", result.stderr)

        bundle = self.dir / "bundle" / "central-bundle.zip"
        result = run_cli(self.root, "bundle", "1.0.0", "--staging", str(staging), "--out", str(bundle), env=self.env())
        self.assertEqual(result.code, 0, result)
        result = run_cli(self.root, "central-publish", "1.0.0", "--bundle", str(bundle), "--mode", "release", env=self.env())
        self.assertEqual((result.code, result.outputs), (0, {"state": "PUBLISHED"}), result)

        target = f"{REGISTRY}/e2e/demo"
        result = run_cli(self.root, "push-image", "1.0.0", "--dir", str(image_dir), "--image", target, "--digest", digest, "--mode", "release", env=self.env())
        self.assertEqual((result.code, result.outputs), (0, {"pushed": "push", "minor-tag": "move"}), result)
        pushed = subprocess.run(["skopeo", "inspect", "--tls-verify=false", "--raw", f"docker://{target}:1.0"], capture_output=True, check=True).stdout
        self.assertEqual("sha256:" + __import__("hashlib").sha256(pushed).hexdigest(), digest, "X.Y zeigt auf den getesteten Digest")

        assets = self.dir / "assets"
        result = run_cli(self.root, "collect-assets", "--image-dir", str(image_dir), "--out", str(assets))
        self.assertEqual(result.code, 0, result)
        notes = self.dir / "notes.md"
        result = run_cli(self.root, "notes", "1.0.0", "--mode", "release", "--out", str(notes), "--image", target, "--digest", digest,
                         "--platforms", platforms, "--minor-tag", "move", "--assets-dir", str(assets), env=self.env())
        self.assertEqual(result.code, 0, result)
        result = run_cli(self.root, "github-release", "1.0.0", "--mode", "release", "--commit", self.commit, "--notes", str(notes),
                         "--assets-dir", str(assets), env=self.env())
        self.assertEqual((result.code, result.outputs), (0, {"release": "created"}), result)

        # "Re-run failed jobs": alles schon da, nichts doppelt
        self.central.published = True
        rerun = [
            run_cli(self.root, "central-publish", "1.0.0", "--bundle", str(bundle), "--mode", "release", env=self.env()),
            run_cli(self.root, "push-image", "1.0.0", "--dir", str(image_dir), "--image", target, "--digest", digest, "--mode", "release", env=self.env()),
            run_cli(self.root, "github-release", "1.0.0", "--mode", "release", "--commit", self.commit, "--notes", str(notes), "--assets-dir", str(assets), env=self.env()),
        ]
        self.assertEqual([r.outputs for r in rerun], [{"state": "PUBLISHED"}, {"pushed": "skip", "minor-tag": "move"}, {"release": "exists"}])
        self.assertEqual(len(self.central.uploads), 1)

        # Ein anderer Build derselben Version wird nie über den veröffentlichten Tag geschoben
        other = self.build_image("1.0.0-other")
        other_dir = self.dir / "other"
        run_cli(self.root, "export-image", f"{REGISTRY}/e2e/build@{other}", "1.0.0", "--digest", other, "--platforms",
                run_cli(self.root, "image-digests", f"{REGISTRY}/e2e/build@{other}").outputs["platforms"], "--out", str(other_dir))
        refused = run_cli(self.root, "push-image", "1.0.0", "--dir", str(other_dir), "--image", target, "--digest", other, "--mode", "release", env=self.env())
        self.assertEqual(refused.code, 1)
        self.assertIn("nie verschoben", refused.stderr)

    def test_rehearsal(self):
        self.signing_key()
        digest = self.build_image("1.0.0-rc.1")
        built = f"{REGISTRY}/e2e/build@{digest}"
        platforms = run_cli(self.root, "image-digests", built).outputs["platforms"]
        image_dir = self.dir / "image"
        self.assertEqual(run_cli(self.root, "export-image", built, "1.0.0-rc.1", "--digest", digest, "--platforms", platforms, "--out", str(image_dir)).code, 0)
        staging = self.dir / "staging"
        write_tree(staging, staging_files("1.0.0-rc.1"))
        self.central.states = ["PENDING", "VALIDATING", "VALIDATED"]

        bundle = self.dir / "bundle.zip"
        self.assertEqual(run_cli(self.root, "bundle", "1.0.0-rc.1", "--staging", str(staging), "--out", str(bundle), env=self.env()).code, 0)
        result = run_cli(self.root, "central-publish", "1.0.0-rc.1", "--bundle", str(bundle), "--mode", "rehearsal", env=self.env())
        self.assertEqual((result.code, result.outputs), (0, {"state": "VALIDATED"}), result)
        self.assertEqual(self.central.uploads[0]["query"]["publishingType"], "USER_MANAGED")
        self.assertEqual(self.central.dropped, ["deployment-1"])

        target = f"{REGISTRY}/e2e/demo-rehearsal"
        result = run_cli(self.root, "push-image", "1.0.0-rc.1", "--dir", str(image_dir), "--image", target, "--digest", digest, "--mode", "rehearsal", env=self.env())
        self.assertEqual((result.code, result.outputs), (0, {"pushed": "push", "minor-tag": "none"}), result)
        listed = json.loads(subprocess.run(["skopeo", "list-tags", "--tls-verify=false", f"docker://{target}"], capture_output=True, check=True).stdout)
        self.assertEqual(listed["Tags"], ["1.0.0-rc.1"])


if __name__ == "__main__":
    unittest.main()
