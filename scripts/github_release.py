"""Publish the signed image manifest as one commit in Netter's public installer."""

import base64
import json
import subprocess
from pathlib import Path

REPOSITORY = "nettersrl/obstack-installer"
REMOTE = f"https://github.com/{REPOSITORY}.git"
DESCRIPTOR = "obstackctl/assets/public-release.json"
FILES = (DESCRIPTOR, DESCRIPTOR + ".sig")
SOURCE = [".", *[f":(exclude){path}" for path in FILES]]


def source_revision(root):
    # A release commit changes only the signed manifest. It must not trigger the watcher again.
    return subprocess.check_output(
        ["git", "-C", root, "log", "-1", "--format=%H", "--", *SOURCE], text=True
    ).strip()


def publish(root, descriptor, revision):
    git = ["git", "-C", root]
    tracking = "refs/obstackctl/github-main"
    subprocess.run(
        [
            *git,
            "fetch",
            "--quiet",
            "--no-tags",
            "--no-write-fetch-head",
            REMOTE,
            f"+refs/heads/main:{tracking}",
        ],
        check=True,
    )
    head = subprocess.check_output([*git, "rev-parse", tracking], text=True).strip()
    if (
        source_revision(root) != revision
        or subprocess.run(
            [*git, "diff", "--quiet", head, "--", *SOURCE], check=False
        ).returncode
    ):
        raise RuntimeError(
            "Publish the installer sources on GitHub main before releasing images"
        )

    signature = Path(str(descriptor) + ".sig")
    last = subprocess.run(
        [*git, "show", f"{head}:{DESCRIPTOR}"], check=False, capture_output=True
    )
    if last.returncode == 0 and last.stdout == descriptor.read_bytes():
        previous = subprocess.run(
            [*git, "show", f"{head}:{FILES[1]}"], check=False, capture_output=True
        )
        if previous.returncode == 0:
            previous_file = signature.with_suffix(".previous")
            previous_file.write_bytes(previous.stdout)
            verified = subprocess.run(
                [
                    "cosign",
                    "verify-blob",
                    "--insecure-ignore-tlog=true",
                    "--key",
                    root / "obstackctl/assets/publisher.pub",
                    "--signature",
                    previous_file,
                    descriptor,
                ],
                check=False,
            )
            if verified.returncode == 0:
                previous_file.replace(signature)
                return

    # GitHub compares expectedHeadOid at commit time, so concurrent pushes cannot be overwritten.
    additions = [
        {"path": path, "contents": base64.b64encode(file.read_bytes()).decode("ascii")}
        for path, file in zip(FILES, (descriptor, signature), strict=True)
    ]
    payload = {
        "query": "mutation($input:CreateCommitOnBranchInput!){createCommitOnBranch(input:$input){commit{oid url}}}",
        "variables": {
            "input": {
                "branch": {"repositoryNameWithOwner": REPOSITORY, "branchName": "main"},
                "expectedHeadOid": head,
                "message": {"headline": "Publish the signed Obstack image manifest"},
                "fileChanges": {"additions": additions},
            }
        },
    }
    result = subprocess.check_output(
        ["gh", "api", "--hostname", "github.com", "graphql", "--input", "-"],
        input=json.dumps(payload),
        text=True,
    )
    print(
        "Published manifest:",
        json.loads(result)["data"]["createCommitOnBranch"]["commit"]["url"],
        flush=True,
    )
