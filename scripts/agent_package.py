"""Publish the free Ubuntu Infra Agent package and resolve it for a fresh host."""

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from signing import check_key, publish_signed, verify

from obstackctl.cluster import ASSETS

PIN = ASSETS / "host" / "agent-package.json"


def fetch(destination):
    package = json.loads(PIN.read_text())
    verify(package["image"], ASSETS / "publisher.pub")
    with destination.open("wb") as target:
        subprocess.run(
            [
                "docker",
                "run",
                "--rm",
                "--network",
                "none",
                "--read-only",
                package["image"],
            ],
            stdout=target,
            check=True,
        )
    with destination.open("rb") as file:
        digest = hashlib.file_digest(file, "sha256").hexdigest()
    if digest != package["sha256"]:
        raise ValueError("Downloaded Infra Agent package differs from the release")


def publish():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--package", type=Path, help="Prebuilt official Ubuntu amd64 package"
    )
    parser.add_argument(
        "--sources",
        type=Path,
        default=Path(__file__).resolve().parents[2] / "obstack-eagle",
    )
    parser.add_argument(
        "--signing-dir",
        type=Path,
        default=Path.home() / ".local/state/obstackctl-signing",
    )
    args = parser.parse_args()
    check_key(args.signing_dir)
    if (args.signing_dir / "cosign.pub").read_bytes() != (
        ASSETS / "publisher.pub"
    ).read_bytes():
        raise ValueError("Publisher key differs from the installer trust anchor")
    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
        deb = args.package
        if not deb:
            src = root / "source"
            subprocess.run(
                [
                    "git",
                    "clone",
                    "--branch",
                    "main",
                    "--single-branch",
                    "--local",
                    args.sources,
                    src,
                ],
                check=True,
            )
            subprocess.run([src / "deploy/agent/build.sh"], cwd=src, check=True)
            (deb,) = (src / "dist/agent").glob("eagle-infra-agent_*_amd64.deb")
        # Validate Debian control metadata independently of the filename.
        control_name = next(
            n
            for n in subprocess.check_output(["ar", "t", deb], text=True).splitlines()
            if n.startswith("control.tar.")
        )
        control = root / control_name
        with control.open("wb") as file:
            subprocess.run(["ar", "p", deb, control_name], stdout=file, check=True)
        metadata = subprocess.check_output(
            ["tar", "-xOf", control, "./control"], text=True
        )
        fields = dict(
            line.split(": ", 1)
            for line in metadata.splitlines()
            if ": " in line and not line.startswith(" ")
        )
        if (
            fields.get("Package") != "eagle-infra-agent"
            or fields.get("Architecture") != "amd64"
        ):
            raise ValueError("Expected the Eagle Infra Agent Ubuntu amd64 package")
        with deb.open("rb") as file:
            digest = hashlib.file_digest(file, "sha256").hexdigest()
        context = root / "image"
        context.mkdir()
        shutil.copyfile(deb, context / "agent.deb")
        (context / "Dockerfile").write_text(
            'FROM python:3.13-slim@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7\nCOPY agent.deb /agent.deb\nENTRYPOINT ["/bin/cat","/agent.deb"]\n'
        )
        tag = "docker.io/obstackit/infra-agent:deb-" + digest[:20]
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
                context,
            ],
            check=True,
        )
        auth = root / "anonymous.json"
        auth.write_text('{"auths":{}}')
        ref = publish_signed({"agent": tag}, args, auth)["agent"]
        with tempfile.NamedTemporaryFile(
            mode="w", dir=PIN.parent, delete=False
        ) as file:
            json.dump(
                {"version": fields["Version"], "sha256": digest, "image": ref},
                file,
                indent=2,
            )
            file.write("\n")
        os.replace(file.name, PIN)


if __name__ == "__main__":
    publish()
