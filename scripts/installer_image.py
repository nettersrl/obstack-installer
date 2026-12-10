"""Publish a signed, self-extracting installer archive from an explicit file list."""

import gzip
import hashlib
import io
import json
import os
import subprocess
import tarfile
import tempfile
from pathlib import Path

from signing import publish_signed


def publish_installer(args, descriptor):
    root = Path(__file__).resolve().parents[1]
    revision = json.loads(descriptor.read_text())["installer_revision"]
    head = subprocess.check_output(
        ["git", "-C", root, "rev-parse", "HEAD"], text=True
    ).strip()
    if revision != head:
        raise RuntimeError(
            "Installer source advanced during publication. Rerun release to publish the complete snapshot."
        )
    allowed = [
        "README.md",
        "obstack",
        "pyproject.toml",
        "obstackctl",
        "scripts",
        "examples",
        "release",
        "docs",
    ]
    source = subprocess.check_output(
        ["git", "-C", root, "archive", revision, "--", *allowed]
    )
    with tempfile.TemporaryDirectory() as work:
        tmp = Path(work)
        bundle = tmp / "obstack-installer.tar.gz"
        with (
            bundle.open("wb") as file,
            gzip.GzipFile(fileobj=file, mode="wb", mtime=0, filename="") as zipped,
            tarfile.open(fileobj=zipped, mode="w|") as archive,
        ):
            with tarfile.open(fileobj=io.BytesIO(source)) as snapshot:
                for member in snapshot:
                    if not member.isfile() or member.name in (
                        "obstackctl/assets/public-release.json",
                        "obstackctl/assets/public-release.json.sig",
                    ):
                        continue
                    data = snapshot.extractfile(member)
                    member.name = "obstack-installer/" + member.name
                    archive.addfile(member, data)
            for ext in ("", ".sig"):
                add(
                    archive,
                    Path(str(descriptor) + ext),
                    Path("obstackctl/assets/public-release.json" + ext),
                )
        tag = (
            "docker.io/"
            + args.account
            + "/installer:release-"
            + hashlib.sha256(bundle.read_bytes()).hexdigest()[:16]
        )
        (tmp / "Dockerfile").write_text(
            'FROM python:3.13-slim@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7\nCOPY obstack-installer.tar.gz /obstack-installer.tar.gz\nENTRYPOINT ["/bin/cat","/obstack-installer.tar.gz"]\n'
        )
        subprocess.run(
            [
                "docker",
                "buildx",
                "build",
                "--load",
                "--platform",
                "linux/amd64",
                "--provenance=false",
                "-t",
                tag,
                tmp,
            ],
            check=True,
        )
        auth = tmp / "anonymous.json"
        auth.write_text('{"auths":{}}')
        ref = publish_signed({"installer": tag}, args, auth)["installer"]
        alias = "docker.io/" + args.account + "/installer:preview"
        subprocess.run(["docker", "tag", tag, alias], check=True)
        subprocess.run(["docker", "push", alias], check=True)
        raw = subprocess.check_output(
            ["skopeo", "inspect", "--raw", "--authfile", auth, "docker://" + alias]
        )
        if ref.split("@")[1] != "sha256:" + hashlib.sha256(raw).hexdigest():
            raise ValueError("Installer channel digest mismatch")
        print("Signed installer:", ref, flush=True)
        return ref


def add(archive, path, relative):
    info = archive.gettarinfo(
        str(path), arcname=str(Path("obstack-installer") / relative)
    )
    info.uid = info.gid = info.mtime = 0
    info.uname = info.gname = ""
    info.mode = 0o755 if os.access(path, os.X_OK) else 0o644
    with path.open("rb") as f:
        archive.addfile(info, f)
