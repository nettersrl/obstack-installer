"""Resolve a complete local or publisher-signed release before touching Kubernetes."""

import json
import re
import subprocess
from pathlib import Path

from .cluster import ASSETS

COMPONENTS = {
    "bee",
    "api",
    "ui",
    "auth",
    "piper",
    "sre",
    "builder",
    "runtime",
    "gateway",
    "publisher",
    "triggers",
}


def read_release(path, mode):
    path = Path(path or ASSETS / "public-release.json")
    if mode == "public":
        subprocess.run(
            [
                "cosign",
                "verify-blob",
                "--key",
                ASSETS / "publisher.pub",
                "--insecure-ignore-tlog=true",
                "--signature",
                str(path) + ".sig",
                path,
            ],
            check=True,
        )
    data = json.loads(path.read_text())
    if (
        data["mode"] != mode
        or data["platform"] != "linux/amd64"
        or set(data["images"]) != COMPONENTS
    ):
        raise ValueError("Incomplete release or wrong platform or deployment mode")
    pattern = (
        r"docker\.io/[a-z0-9][a-z0-9_-]+/[a-z0-9-]+@sha256:[a-f0-9]{64}"
        if mode == "public"
        else r"localhost/obstack-dev/[a-z0-9-]+:local-[a-f0-9]{12}-[a-f0-9]{10}"
    )
    for image in data["images"].values():
        if not re.fullmatch(pattern, image):
            raise ValueError(f"Unexpected {mode} image reference: {image}")
        if mode == "public":
            subprocess.run(
                [
                    "cosign",
                    "verify",
                    "--key",
                    ASSETS / "publisher.pub",
                    "--insecure-ignore-tlog=true",
                    image,
                ],
                check=True,
                stdout=subprocess.DEVNULL,
            )
    return data["images"]


def license_setup(c, key_path):
    if key_path is None:
        secret = c.get("secret", "eagle-license") or {}
        if secret.get("data", {}).get("license-key"):
            return
        raise ValueError("Supply the private --license-key-file for this installation")
    path = Path(key_path)
    if not path.is_file() or path.stat().st_mode & 0o077:
        raise ValueError(
            "The Eagle license key file must be accessible only to its owner"
        )
    key = path.read_text().strip()
    if not key or len(key) > 4096:
        raise ValueError("Invalid Eagle license key file")
    c.secret("eagle-license", {"license-key": key})
