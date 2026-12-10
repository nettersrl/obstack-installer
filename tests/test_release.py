"""Release boundaries that must hold even when invoked outside the shell launcher."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from obstackctl.distribution import COMPONENTS, read_release


class ImagePolicy(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.file = Path(tmp.name) / "release.json"

    def put(self, mode, ref):
        self.file.write_text(
            json.dumps(
                {
                    "mode": mode,
                    "platform": "linux/amd64",
                    "images": dict.fromkeys(COMPONENTS, ref),
                }
            )
        )

    def test_local_rejects_registry_images(self):
        self.put("local", "docker.io/obstackit/bee:latest")
        with self.assertRaises(ValueError):
            read_release(self.file, "local")

    def test_public_rejects_unlicensed_local_builds(self):
        self.put("local", "localhost/obstack-dev/bee:local-aaaaaaaaaaaa-bbbbbbbbbb")
        with patch("obstackctl.distribution.subprocess.run") as verify:
            with self.assertRaises(ValueError):
                read_release(self.file, "public")
            self.assertEqual(verify.call_args.args[0][1], "verify-blob")

    def test_public_checks_descriptor_then_every_digest(self):
        self.put("public", "docker.io/obstackit/eagle@sha256:" + "a" * 64)
        with patch("obstackctl.distribution.subprocess.run") as verify:
            read_release(self.file, "public")
            self.assertEqual(
                [x.args[0][1] for x in verify.call_args_list],
                ["verify-blob"] + ["verify"] * len(COMPONENTS),
            )

    def test_missing_component_rejected(self):
        self.put("local", "localhost/obstack-dev/bee:local-aaaaaaaaaaaa-bbbbbbbbbb")
        data = json.loads(self.file.read_text())
        del data["images"]["auth"]
        self.file.write_text(json.dumps(data))
        with self.assertRaises(ValueError):
            read_release(self.file, "local")
