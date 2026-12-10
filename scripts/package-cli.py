"""Build and sign the wheel, standalone Linux CLI and Helm chart on the publisher host."""

import argparse
import hashlib
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from signing import check_key, sign_release

ROOT = Path(__file__).resolve().parents[1]
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument(
    "--output",
    type=Path,
    default=Path.home() / ".local/share/obstackctl/release/current",
)
args = parser.parse_args()
out = args.output.resolve()
out.mkdir(parents=True, exist_ok=True)
signer = Path.home() / ".local/state/obstackctl-signing"
check_key(signer)
assets = ROOT / "obstackctl/assets"
if (signer / "cosign.pub").read_bytes() != (assets / "publisher.pub").read_bytes():
    parser.error("Publisher key differs from the installer trust anchor")
subprocess.run(
    [
        "cosign",
        "verify-blob",
        "--key",
        assets / "publisher.pub",
        "--insecure-ignore-tlog=true",
        "--signature",
        assets / "public-release.json.sig",
        assets / "public-release.json",
    ],
    check=True,
)
venv = Path.home() / ".local/share/obstackctl/packaging-env"
if not (venv / "bin/python").exists():
    subprocess.run([sys.executable, "-m", "venv", venv], check=True)
python = venv / "bin/python"
subprocess.run(
    [
        python,
        "-m",
        "pip",
        "install",
        "--disable-pip-version-check",
        "pyinstaller>=6.16,<7",
        "cryptography>=44",
        "setuptools>=69",
        "wheel",
    ],
    check=True,
)
with tempfile.TemporaryDirectory() as work:
    temp = Path(work)
    build = temp / "source"
    build.mkdir()
    # Export version-controlled inputs only. The newly signed descriptor can postdate HEAD.
    with tempfile.TemporaryFile() as archive:
        subprocess.run(
            [
                "git",
                "-C",
                ROOT,
                "archive",
                "HEAD",
                "--",
                "pyproject.toml",
                "obstackctl",
            ],
            stdout=archive,
            check=True,
        )
        archive.seek(0)
        subprocess.run(["tar", "-xf", "-", "-C", build], stdin=archive, check=True)
    for name in ("public-release.json", "public-release.json.sig"):
        shutil.copyfile(assets / name, build / "obstackctl/assets" / name)
    bundle = temp / "bundle"
    bundle.mkdir()
    subprocess.run(
        [
            python,
            "-m",
            "pip",
            "wheel",
            "--no-deps",
            "--no-build-isolation",
            "--wheel-dir",
            bundle,
            ".",
        ],
        cwd=build,
        check=True,
    )
    subprocess.run(
        [
            python,
            "-m",
            "pip",
            "install",
            "--force-reinstall",
            "--no-deps",
            *bundle.glob("*.whl"),
        ],
        check=True,
    )
    entry = temp / "entry.py"
    entry.write_text("from obstackctl.cli import main\nmain()\n")
    subprocess.run(
        [
            python,
            "-m",
            "PyInstaller",
            "--onefile",
            "--name",
            "obstackctl",
            "--collect-data",
            "obstackctl",
            "--distpath",
            bundle,
            entry,
        ],
        cwd=temp,
        check=True,
    )
    subprocess.run(
        ["helm", "package", build / "obstackctl/assets/chart", "-d", bundle], check=True
    )
    hashes = []
    for artifact in sorted(bundle.iterdir()):
        with artifact.open("rb") as file:
            hashes.append(
                f"{hashlib.file_digest(file, 'sha256').hexdigest()}  {artifact.name}\n"
            )
    (bundle / "SHA256SUMS").write_text("".join(hashes))
    sign_release(bundle / "SHA256SUMS", signer)
    for artifact in bundle.iterdir():
        shutil.move(str(artifact), out / artifact.name)
print(out)
