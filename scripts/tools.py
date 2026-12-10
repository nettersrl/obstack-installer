"""Fetch the pinned workstation tools when the requested binary is missing."""

import hashlib
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tarfile
import tempfile

TOOLS = {
    "helm": (
        "https://get.helm.sh/helm-v3.18.6-linux-amd64.tar.gz",
        "3f43c0aa57243852dd542493a0f54f1396c0bc8ec7296bbb2c01e802010819ce",
    ),
    "cosign": (
        "https://github.com/sigstore/cosign/releases/download/v2.6.1/cosign-linux-amd64",
        "064954c5d8c7e3b28188eee5b1727b31c411550bc5fefd41aa672d3c761d103a",
    ),
}
name = sys.argv[1]
url, checksum = TOOLS[name]
if shutil.which(name):
    sys.exit(0)
if platform.system() != "Linux" or platform.machine() != "x86_64":
    sys.exit("Install " + name + " for this workstation architecture")
dest = Path.home() / ".local/share/obstackctl/tools"
dest.mkdir(parents=True, exist_ok=True)
with tempfile.TemporaryDirectory(dir=dest) as folder:
    raw = Path(folder) / "download"
    subprocess.run(
        [
            "curl",
            "--fail",
            "--location",
            "--silent",
            "--show-error",
            "--retry",
            "3",
            "-o",
            raw,
            url,
        ],
        check=True,
    )
    with raw.open("rb") as f:
        if hashlib.file_digest(f, "sha256").hexdigest() != checksum:
            raise ValueError(f"{name} download checksum mismatch")
    binary = Path(folder) / name
    if name == "helm":
        with tarfile.open(raw) as tar, binary.open("wb") as out:
            shutil.copyfileobj(tar.extractfile("linux-amd64/helm"), out)
    else:
        raw.rename(binary)
    binary.chmod(0o755)
    os.replace(binary, dest / name)
