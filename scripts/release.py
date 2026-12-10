#!/usr/bin/env python3
"""Build and publish Obstack from committed source on the operator's Docker host."""

import argparse
import fcntl
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# Helm key, Docker Hub repository, source checkout, Dockerfile, build context
IMAGES = [
    ("bee", "bee", "bee", "Dockerfile", "."),
    ("api", "eagle", "eagle", "backend/Dockerfile", "."),
    ("ui", "eagle-ui", "eagle", "deploy/serverless/frontend.Dockerfile", "."),
    ("auth", "auth", "auth", "Dockerfile", "."),
    (
        "triggers",
        "vector-triggers",
        "eagle",
        "deploy/vector-triggers/Dockerfile",
        "deploy/vector-triggers",
    ),
    ("piper", "piper", "piper", "deploy/Dockerfile", "."),
    ("sre", "eaglesre", "eagle", "eaglesre/Dockerfile", "."),
    ("runtime", "functions", "eagle", "functions/Dockerfile", "functions"),
    ("builder", "builder", "eagle", "functions/builder.Dockerfile", "."),
    (
        "gateway",
        "ingest-gateway",
        "eagle",
        str(ROOT / "release/gateway.Dockerfile"),
        ".",
    ),
    (
        "publisher",
        "pipeline-publisher",
        "eagle",
        "deploy/serverless/publisher.Dockerfile",
        "deploy/serverless",
    ),
]


def output(cmd):
    return subprocess.check_output(cmd, text=True).strip()


def save(path, data):
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as f:
        json.dump(data, f, sort_keys=True, indent=2)
        f.write("\n")
    os.replace(f.name, path)


def recipe_id():
    return hashlib.sha256(
        (ROOT / "release/gateway.Dockerfile").read_bytes() + b"obstack-release-v2"
    ).hexdigest()[:10]


def once(args):
    with tempfile.TemporaryDirectory(prefix="obstack-release-") as directory:
        tmp = Path(directory)
        auth = tmp / "anonymous.json"
        auth.write_text('{"auths":{}}')
        commits = {}
        for repo in sorted({i[2] for i in IMAGES}):
            src = args.sources / ("obstack-" + repo)
            if not src.exists():
                subprocess.run(
                    [
                        "git",
                        "clone",
                        "--branch",
                        "main",
                        f"ssh://git@codeberg.org/alexpacio/obstack-{repo}.git",
                        src,
                    ],
                    check=True,
                )
            if args.fetch:
                subprocess.run(
                    ["git", "-C", src, "fetch", "origin", "main"], check=True
                )
            commits[repo] = output(
                [
                    "git",
                    "-C",
                    src,
                    "rev-parse",
                    "FETCH_HEAD^{commit}" if args.fetch else "main^{commit}",
                ]
            )
            dest = tmp / repo
            subprocess.run(
                ["git", "clone", "-q", "--shared", "--no-checkout", src, dest],
                check=True,
            )
            subprocess.run(
                ["git", "-C", dest, "checkout", "-q", "--detach", commits[repo]],
                check=True,
            )
        installer_revision = (
            output(["git", "-C", ROOT, "rev-parse", "HEAD"])
            if (ROOT / ".git").exists()
            else "archive"
        )
        if args.watch and args.output.is_file():
            last = json.loads(args.output.read_text())
            if (
                last.get("mode") == args.mode
                and last.get("sources") == commits
                and last.get("installer_revision") == installer_revision
                and (args.mode == "local" or Path(str(args.output) + ".sig").exists())
                and last.get("recipe") == recipe_id()
            ):
                return
        cache = args.state / args.mode
        cache.mkdir(exist_ok=True)
        recipe = recipe_id()
        public = args.mode == "public"
        namespace = f"docker.io/{args.account}" if public else "localhost/obstack-dev"
        images = {}

        def build(item):
            key, name, repo, file, context = item
            rev = commits[repo]
            ref = f"{namespace}/{name}:{args.mode}-{rev[:12]}-{recipe}"
            memo = cache / f"{args.account}-{name}-{rev}-{recipe}.json"
            if memo.exists():
                known = json.loads(memo.read_text())
                inspect = subprocess.run(
                    ["docker", "image", "inspect", "--format", "{{.Id}}", ref],
                    text=True,
                    capture_output=True,
                    check=False,
                )
                if inspect.returncode == 0 and inspect.stdout.strip() == known["id"]:
                    return key, ref
            cmd = [
                "docker",
                "buildx",
                "build",
                "--platform",
                "linux/amd64",
                "--provenance=false",
                "--load",
                "--label",
                "org.opencontainers.image.revision=" + rev,
                "--tag",
                ref,
                "--file",
                str(tmp / repo / file),
            ]
            if key in ("bee", "api"):
                flag = (
                    "BEE_LICENSE_FEATURE" if key == "bee" else "EAGLE_LICENSE_FEATURE"
                )
                cmd += ["--build-arg", flag + "=" + ("licman" if public else "none")]
            if key == "bee":
                cmd += ["--target", "production"]
            if key == "publisher":
                # BuildKit's default Docker driver resolves this locally loaded tag.
                cmd += [
                    "--build-context",
                    "vector-base=docker-image://" + images["triggers"],
                ]
            print("Building", ref, flush=True)
            log = cache / (name + ".log")
            with log.open("w") as stream:
                subprocess.run(
                    [*cmd, str(tmp / repo / context)],
                    stdout=stream,
                    stderr=subprocess.STDOUT,
                    check=True,
                )
            if key in ("api", "bee"):
                info = json.loads(
                    output(
                        [
                            "docker",
                            "run",
                            "--rm",
                            "--network",
                            "none",
                            "--read-only",
                            ref,
                            "build-info",
                        ]
                    )
                )
                if info.get("licman") is not public:
                    raise ValueError(
                        f"{name} returned the wrong compile-time licensing mode"
                    )
                if public:
                    cmd = [
                        "docker",
                        "run",
                        "--rm",
                        "--network",
                        "none",
                        "--read-only",
                        ref,
                    ]
                    failure = subprocess.run(
                        cmd
                        + (["run", "--license", "/dev/null"] if key == "bee" else []),
                        capture_output=True,
                        timeout=30,
                        check=False,
                    )
                    if (
                        failure.returncode == 0
                        or b"licen" not in failure.stderr.lower()
                    ):
                        raise ValueError(
                            f"{name} must refuse startup without a license"
                        )
            save(
                memo,
                {
                    "id": output(
                        ["docker", "image", "inspect", "--format", "{{.Id}}", ref]
                    )
                },
            )
            return key, ref

        with ThreadPoolExecutor(max_workers=args.jobs) as pool:
            images.update(pool.map(build, IMAGES[:-1]))
        key, ref = build(IMAGES[-1])
        images[key] = ref
        if public:
            from signing import publish_signed

            images = publish_signed(images, args, auth)
        else:
            # Compare exact image identities before exporting a large archive.
            # Classic Docker reports a config digest, so a mismatch safely reimports.
            ids = output(
                ["docker", "image", "inspect", "--format", "{{.Id}}", *images.values()]
            ).splitlines()
            ctr = ["sudo", "-n", "k3s", "ctr", "-n", "k8s.io", "images"]
            imported = {
                columns[0]: columns[2]
                for line in output([*ctr, "ls"]).splitlines()[1:]
                if len(columns := line.split()) >= 3
            }
            pending = [
                ref
                for ref, digest in zip(images.values(), ids, strict=True)
                if imported.get(ref) != digest
            ]
            if pending:
                with tempfile.TemporaryFile(dir=args.state) as archive:
                    subprocess.run(
                        ["docker", "save", *pending], stdout=archive, check=True
                    )
                    archive.seek(0)
                    subprocess.run(
                        [*ctr, "import", "--platform", "linux/amd64", "-"],
                        stdin=archive,
                        check=True,
                    )
        release = {
            "mode": args.mode,
            "platform": "linux/amd64",
            "sources": commits,
            "recipe": recipe,
            "installer_revision": installer_revision,
            "images": images,
        }
        if public:
            from installer_image import publish_installer
            from signing import sign_release

            with tempfile.TemporaryDirectory(dir=args.output.parent) as stage:
                descriptor = Path(stage) / "public-release.json"
                save(descriptor, release)
                sign_release(descriptor, args.signing_dir)
                ref = publish_installer(args, descriptor)
                save(cache / "installer.json", {"image": ref})
                os.replace(str(descriptor) + ".sig", str(args.output) + ".sig")
                os.replace(descriptor, args.output)
        else:
            save(args.output, release)
        print("Release verified:", args.output, flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["local", "public"])
    parser.add_argument(
        "--signing-dir",
        type=Path,
        default=Path.home() / ".local/state/obstackctl-signing",
    )
    parser.add_argument("--sources", type=Path, default=ROOT.parent)
    parser.add_argument(
        "--state", type=Path, default=Path.home() / ".local/state/obstackctl-release"
    )
    parser.add_argument("--output", type=Path, default=None)
    parser.add_argument("--account", default="obstackit")
    parser.add_argument("--jobs", type=int, choices=range(1, 9), default=2)
    parser.add_argument(
        "--fetch",
        action="store_true",
        help="Fetch origin/main before selecting each source snapshot",
    )
    parser.add_argument(
        "--watch",
        type=int,
        metavar="SECONDS",
        help="Continuously check for new commits on this machine",
    )
    args = parser.parse_args()
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]+", args.account) or (
        args.watch is not None and args.watch < 10
    ):
        parser.error(
            "Choose a Docker Hub account and a watch interval of at least 10 seconds"
        )
    args.state.mkdir(parents=True, exist_ok=True, mode=0o700)
    if args.output is None:
        args.output = args.state / (args.mode + ".json")
    if args.mode == "public":
        from signing import check_key

        check_key(args.signing_dir)
        if (args.signing_dir / "cosign.pub").read_bytes() != (
            ROOT / "obstackctl/assets/publisher.pub"
        ).read_bytes():
            parser.error(
                "Publisher key differs from the trust anchor distributed in this installer"
            )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with (args.state / (args.mode + ".lock")).open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        while True:
            try:
                once(args)
            except (subprocess.CalledProcessError, ValueError, RuntimeError) as err:
                if not args.watch:
                    raise
                print(
                    f"Release incomplete: {err}. See {args.state} for component logs.",
                    file=sys.stderr,
                    flush=True,
                )
            if not args.watch:
                break
            time.sleep(args.watch)


if __name__ == "__main__":
    main()
