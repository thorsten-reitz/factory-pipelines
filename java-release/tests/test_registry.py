"""Registry: Einordnung der skopeo-Antworten, Image veröffentlichen, echtes skopeo gegen eine Fake-Registry."""

import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from support import BASE_CONFIG, FakeGitHub, FakeRegistry, SkopeoState, oci_archive, require, run_cli, write_project

from factory_release.registry import RegistryError, Skopeo

IMAGE = "ghcr.io/example-org/demo"
REHEARSAL = "ghcr.io/example-org/demo-rehearsal"


class FakeSkopeoTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.state = SkopeoState(self.dir)
        self.env = mock.patch.dict(os.environ, {**self.state.env(), "FACTORY_RELEASE_RETRY_DELAY": "0"})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def test_found_and_missing(self):
        self.state.set_tag(IMAGE, "1.0.0", b'{"a":1}')
        skopeo = Skopeo("u", "p")
        self.assertEqual(skopeo.digest(IMAGE, "1.0.0"), "sha256:" + __import__("hashlib").sha256(b'{"a":1}').hexdigest())
        self.assertIsNone(skopeo.digest(IMAGE, "1.0.1"))
        self.assertEqual(skopeo.tags(IMAGE), ["1.0.0"])
        self.assertEqual(skopeo.tags("ghcr.io/example-org/empty"), [])

    def test_manifest_unknown_with_exit_1_is_missing(self):
        self.state.data["notfound_rc1"].append(IMAGE)
        self.state.save()
        self.assertIsNone(Skopeo().digest(IMAGE, "1.0.0"))

    def test_server_error_is_an_error(self):
        self.state.data["broken"].append(IMAGE)
        self.state.save()
        with self.assertRaises(RegistryError) as caught:
            Skopeo().digest(IMAGE, "1.0.0")
        self.assertFalse(caught.exception.denied)
        self.assertEqual(len(self.state.calls()), 3)

    def test_denied_outside_ghcr_is_an_error(self):
        self.state.data["denied"].append("registry.example.org/x")
        self.state.save()
        with self.assertRaises(RegistryError) as caught:
            Skopeo().digest("registry.example.org/x", "1.0.0")
        self.assertTrue(caught.exception.denied)

    def test_credentials_in_an_auth_file_not_on_the_command_line(self):
        Skopeo("bot", "s3cret").digest(IMAGE, "1.0.0")
        call = self.state.calls()[0]
        self.assertNotIn("s3cret", " ".join(call))
        self.assertIn("--authfile", call)


class PushImageTest(unittest.TestCase):
    """push-image: einmal pushen, bei Wiederholung überspringen, nie einen anderen Digest überschreiben."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.root = write_project(self.dir / "p")
        self.state = SkopeoState(self.dir)
        self.github = FakeGitHub().__enter__()
        self.image_dir = self.dir / "image"
        self.digest, self.platforms, self.index = oci_archive(self.image_dir / "image-oci.tar", ["linux/amd64"])
        (self.image_dir / "digest").write_text(self.digest + "\n")
        (self.image_dir / "platforms.json").write_text(json.dumps(self.platforms))

    def tearDown(self):
        self.github.__exit__()
        self.tmp.cleanup()

    def push(self, version="1.2.3", mode="release", image=IMAGE, digest=None):
        env = {**self.state.env(), "GITHUB_REPOSITORY": "example-org/demo", "GITHUB_API_URL": self.github.url, "FACTORY_RELEASE_RETRY_DELAY": "0"}
        return run_cli(self.root, "push-image", version, "--dir", str(self.image_dir), "--image", image,
                       "--digest", digest or self.digest, "--mode", mode, env=env)

    def tags(self):
        return {k: v for k, v in self.state.load()["tags"].items()}

    def test_push_then_rerun_skips(self):
        result = self.push()
        self.assertEqual(result.code, 0, result)
        self.assertEqual(result.stdout, "")
        self.assertEqual(result.outputs, {"pushed": "push", "minor-tag": "move"})
        self.assertEqual(set(self.tags()), {f"{IMAGE}:1.2.3", f"{IMAGE}:1.2"})
        again = self.push()
        self.assertEqual(again.outputs, {"pushed": "skip", "minor-tag": "move"})
        self.assertIn("nicht erneut gepusht", again.stderr)

    def test_other_digest_is_refused(self):
        self.state.set_tag(IMAGE, "1.2.3", b'{"other":true}')
        result = self.push()
        self.assertEqual(result.code, 1)
        self.assertIn("nie verschoben", result.stderr)
        self.assertEqual(self.tags()[f"{IMAGE}:1.2.3"], '{"other":true}')

    def test_minor_tag_stays_on_higher_patch(self):
        self.state.set_tag(IMAGE, "1.2.4", b'{"newer":true}')
        self.state.set_tag(IMAGE, "1.2", b'{"newer":true}')
        result = self.push()
        self.assertEqual(result.outputs["minor-tag"], "keep")
        self.assertEqual(self.tags()[f"{IMAGE}:1.2"], '{"newer":true}')

    def test_rehearsal_only_to_the_rehearsal_image(self):
        refused = self.push("1.2.3-rc.1", "rehearsal", IMAGE)
        self.assertEqual(refused.code, 1)
        self.assertIn("Probelauf veröffentlicht nur nach image.rehearsal", refused.stderr)
        result = self.push("1.2.3-rc.1", "rehearsal", REHEARSAL)
        self.assertEqual(result.code, 0, result)
        self.assertEqual(result.outputs, {"pushed": "push", "minor-tag": "none"})
        self.assertEqual(set(self.tags()), {f"{REHEARSAL}:1.2.3-rc.1"})

    def test_archive_must_be_the_tested_image(self):
        result = self.push(digest="sha256:" + "0" * 64)
        self.assertEqual(result.code, 1)
        self.assertIn("nicht das getestete Image", result.stderr)
        self.assertEqual(self.tags(), {})

    def test_unknown_target_refused(self):
        result = self.push(image="ghcr.io/example-org/other")
        self.assertEqual(result.code, 1)


class RealSkopeoTest(unittest.TestCase):
    """Echtes skopeo gegen eine Registry, die wie GHCR klein geschriebene Header schickt (www-authenticate, link)."""

    @classmethod
    def setUpClass(cls):
        require(shutil.which("skopeo") is not None, "skopeo")

    def setUp(self):
        self.registry = FakeRegistry().__enter__()
        self.host = self.registry.url.removeprefix("http://")
        self.env = mock.patch.dict(os.environ, {"FACTORY_RELEASE_RETRY_DELAY": "0"})
        self.env.start()
        os.environ.pop("FACTORY_RELEASE_SKOPEO", None)

    def tearDown(self):
        self.env.stop()
        self.registry.__exit__()

    def test_lower_case_headers(self):
        body = json.dumps({"schemaVersion": 2, "mediaType": "application/vnd.oci.image.index.v1+json", "manifests": []}).encode()
        digest = self.registry.add("org/app", "1.0.0", body)
        for tag in ("0.9.0", "1.0.1", "1.1.0"):
            self.registry.add("org/app", tag, body)
        skopeo = Skopeo("bot", "secret")
        self.assertEqual(skopeo.digest(f"{self.host}/org/app", "1.0.0"), digest)
        self.assertIsNone(skopeo.digest(f"{self.host}/org/app", "2.0.0"))
        self.assertEqual(sorted(skopeo.tags(f"{self.host}/org/app")), ["0.9.0", "1.0.0", "1.0.1", "1.1.0"], "link-Header klein geschrieben")
        self.assertEqual(skopeo.tags(f"{self.host}/org/none"), [])

    def test_denied_and_broken_are_errors(self):
        self.registry.denied.add("org/secret")
        self.registry.broken.add("org/broken")
        with self.assertRaises(RegistryError) as denied:
            Skopeo("bot", "secret").digest(f"{self.host}/org/secret", "1.0.0")
        self.assertTrue(denied.exception.denied, str(denied.exception))
        with self.assertRaises(RegistryError) as broken:
            Skopeo("bot", "secret").digest(f"{self.host}/org/broken", "1.0.0")
        self.assertFalse(broken.exception.denied, str(broken.exception))


if __name__ == "__main__":
    unittest.main()
