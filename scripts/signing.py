"""Publisher signing keys stay on the workstation. Consumers trust the exported public key."""

import json
import os
import secrets
import subprocess
import sys
import tempfile
from pathlib import Path


def check_key(folder):
    for name in ("cosign.key", "password", "cosign.pub"):
        path = folder / name
        if not path.is_file() or (name != "cosign.pub" and path.stat().st_mode & 0o077):
            raise ValueError(
                f"Missing or unprotected {path}; initialize the publisher key first"
            )


def initialize(folder):
    os.umask(0o077)
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    if any((folder / n).exists() for n in ("password", "cosign.key", "cosign.pub")):
        check_key(folder)
        return
    with (folder / "password").open("x") as f:
        f.write(secrets.token_urlsafe(48))
    subprocess.run(
        ["cosign", "generate-key-pair", "--output-key-prefix", str(folder / "cosign")],
        env=signer_env(folder),
        check=True,
    )


def signer_env(folder):
    return {**os.environ, "COSIGN_PASSWORD": (folder / "password").read_text().strip()}


def sign(ref, folder):
    subprocess.run(
        [
            "cosign",
            "sign",
            "--yes",
            "--tlog-upload=false",
            "--key",
            folder / "cosign.key",
            ref,
        ],
        env=signer_env(folder),
        check=True,
    )
    verify(ref, folder / "cosign.pub")


def verify(ref, public_key):
    subprocess.run(
        ["cosign", "verify", "--key", public_key, "--insecure-ignore-tlog=true", ref],
        stdout=subprocess.DEVNULL,
        check=True,
    )


def publish_signed(images, args, auth):
    import hashlib

    result = {}
    for key, tag in images.items():
        subprocess.run(["docker", "push", tag], check=True)
        raw = subprocess.check_output(
            ["skopeo", "inspect", "--raw", "--authfile", auth, "docker://" + tag]
        )
        digest = "sha256:" + hashlib.sha256(raw).hexdigest()
        manifest = json.loads(raw)
        local = subprocess.check_output(
            ["docker", "image", "inspect", "--format", "{{.Id}}", tag], text=True
        ).strip()
        # Docker's containerd store reports the manifest ID; its classic store reports config ID.
        if local not in {digest, manifest.get("config", {}).get("digest")}:
            raise RuntimeError(
                f"Anonymous registry digest differs from the built image: {tag}"
            )
        ref = tag.split(":")[0] + "@" + digest
        sign(ref, args.signing_dir)
        result[key] = ref
    return result


if __name__ == "__main__":
    initialize(Path(sys.argv[1]))


def sign_release(path, folder):
    with tempfile.TemporaryDirectory(dir=path.parent) as temp:
        signature = Path(temp) / "release.sig"
        subprocess.run(
            [
                "cosign",
                "sign-blob",
                "--yes",
                "--tlog-upload=false",
                "--key",
                folder / "cosign.key",
                "--output-signature",
                signature,
                path,
            ],
            env=signer_env(folder),
            check=True,
        )
        subprocess.run(
            [
                "cosign",
                "verify-blob",
                "--insecure-ignore-tlog=true",
                "--key",
                folder / "cosign.pub",
                "--signature",
                signature,
                path,
            ],
            check=True,
        )
        os.replace(signature, str(path) + ".sig")
