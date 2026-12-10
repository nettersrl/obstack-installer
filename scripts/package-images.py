"""Export the exact linux/amd64 image set used by a verified Helm render on k3s."""

import argparse
import json
import subprocess
from pathlib import Path

import yaml

parser = argparse.ArgumentParser()
parser.add_argument("output", type=Path)
parser.add_argument("--helm", required=True)
parser.add_argument("--release", type=Path, required=True)
args = parser.parse_args()
args.output.mkdir(parents=True, exist_ok=True)
chart = Path(__file__).resolve().parents[1] / "obstackctl/assets/chart"
yaml_docs = subprocess.check_output(
    [
        args.helm,
        "template",
        "obstack",
        str(chart),
        "-f",
        str(args.release),
        "--set",
        "phase=4,gitServiceIP=10.43.0.2,tenant=00000000-0000-4000-8000-000000000001",
    ]
)
release = json.loads(args.release.read_text())
if release["mode"] != "local":
    raise ValueError("This k3s export is for the local developer bundle")
images = {release["images"]["bee"]}
for doc in yaml.safe_load_all(yaml_docs):
    if not doc or doc["kind"] not in ["Deployment", "StatefulSet", "Job"]:
        continue
    pod = doc["spec"]["template"]["spec"]
    for item in pod.get("initContainers", []) + pod["containers"]:
        image = item["image"]
        if "/" not in image:
            image = "docker.io/library/" + image
        elif (
            image.split("/")[0] != "localhost"
            and "." not in image.split("/")[0]
            and ":" not in image.split("/")[0]
        ):
            image = "docker.io/" + image
        images.add(image)
ctr = ["sudo", "-n", "k3s", "ctr", "images"]
listing = subprocess.check_output([*ctr, "ls"], text=True)
table = {
    row.split()[0]: row.split()[2] for row in listing.splitlines()[1:] if row.strip()
}
lock = {}
refs = []
for image in sorted(images):
    tag = image.split("@")[0]
    name = tag.rsplit(":", 1)[0]
    digest = image.split("@")[-1] if "@" in image else table[tag]
    ref = name + "@" + digest
    if table.get(tag) != digest and table.get(ref) != digest:
        raise ValueError(f"Image digest unavailable: {image}")
    # containerd can keep originally digest-pulled images without their tag.
    refs.append(tag if table.get(tag) == digest else ref)
    lock[image] = digest
target = args.output / "obstack-images-linux-amd64.tar.zst"
with target.with_suffix(".partial").open("wb") as out:
    export = subprocess.Popen(
        [*ctr, "export", "--platform", "linux/amd64", "-", *refs],
        stdout=subprocess.PIPE,
    )
    try:
        subprocess.run(
            ["zstd", "-T2", "-1", "-q"], stdin=export.stdout, stdout=out, check=True
        )
    finally:
        export.stdout.close()
    if export.wait():
        raise SystemExit("containerd export failed")
target.with_suffix(".partial").replace(target)
(args.output / "images.lock.json").write_text(
    json.dumps(lock, indent=2, sort_keys=True) + "\n"
)
print("Packaged", len(lock), "images; archive bytes", target.stat().st_size)
