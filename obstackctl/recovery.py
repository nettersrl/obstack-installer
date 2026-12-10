"""Cold backup and isolated restore for a single-node k3s local-path installation."""

import fcntl
import json
import secrets
import subprocess
import tarfile
import tempfile
from contextlib import contextmanager
from pathlib import Path

from .bootstrap import wait_for
from .cluster import run, save


def volumes(c):
    claims = json.loads(run([*c.kn, "get", "pvc", "-o", "json"]))["items"]
    result = {}
    for claim in claims:
        spec = claim["spec"]
        if (
            spec["storageClassName"] != "local-path"
            or claim["status"]["phase"] != "Bound"
        ):
            raise ValueError("Cold backup requires bound local-path PVCs")
        pv = json.loads(run([*c.k, "get", "pv", spec["volumeName"], "-o", "json"]))[
            "spec"
        ]
        bind = pv["claimRef"]
        if bind["namespace"] != c.ns or bind["uid"] != claim["metadata"]["uid"]:
            raise ValueError("PVC binding changed")
        base = Path("/var/lib/rancher/k3s/storage")
        path = Path((pv.get("local") or pv.get("hostPath") or {})["path"])
        if path.parent != base or not path.name.startswith(spec["volumeName"] + "_"):
            raise ValueError("Volume is outside k3s local storage")
        result[bind["name"]] = {
            "path": str(path),
            "size": spec["resources"]["requests"]["storage"],
        }
    return result


@contextmanager
def paused(c):
    previous = []
    try:
        for kind in ("deployment", "statefulset"):
            items = json.loads(run([*c.kn, "get", kind, "-o", "json"]))["items"]
            for item in items:
                name = item["metadata"]["name"]
                replicas = item["spec"]["replicas"]
                if not replicas:
                    continue
                previous.append((kind + "/" + name, replicas))
                run([*c.kn, "scale", kind + "/" + name, "--replicas=0"])
            targets = {r.split("/")[1] for r, n in previous}

            def stopped(targets=targets):
                pods = json.loads(run([*c.kn, "get", "pods", "-o", "json"]))["items"]
                return not any(
                    p["metadata"]["labels"].get("app") in targets for p in pods
                )

            wait_for("workloads to terminate", stopped, 200)
        yield
    finally:
        for resource, n in reversed(previous):
            run([*c.kn, "scale", resource, f"--replicas={n}"])


def crypt(key, source, target, encrypt):
    args = [
        "gpg",
        "--batch",
        "--quiet",
        "--no-symkey-cache",
        "--pinentry-mode",
        "loopback",
        "--passphrase-file",
        str(key),
        "--output",
        str(target),
    ]
    args += ["--cipher-algo", "AES256", "--symmetric"] if encrypt else ["--decrypt"]
    subprocess.run([*args, str(source)], check=True)


def pack(path, dest, key, privileged):
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        plain = Path(tmp) / "volume.tar.gz"
        with plain.open("xb") as out:
            subprocess.run(
                [
                    *(["sudo", "-n"] if privileged else []),
                    "tar",
                    "--one-file-system",
                    "--numeric-owner",
                    "-C",
                    str(path),
                    "-czf",
                    "-",
                    ".",
                ],
                stdout=out,
                check=True,
            )
        crypt(key, plain, dest, True)


def require_local_node(c):
    uid = run(
        [
            "sudo",
            "-n",
            "k3s",
            "kubectl",
            "get",
            "ns",
            "kube-system",
            "-o",
            "jsonpath={.metadata.uid}",
        ]
    )
    nodes = json.loads(run([*c.k, "get", "nodes", "-o", "json"]))["items"]
    if uid != c.uid or len(nodes) != 1:
        raise ValueError(
            "Physical volume recovery requires this host's single-node k3s context"
        )


def digest(path):
    import hashlib

    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def backup(c, dest):
    require_local_node(c)
    if c.external or (c.get("ns", c.ns) and not c.get("statefulset", "postgres")):
        raise ValueError(
            "Use the provider's coordinated backup for external dependencies"
        )
    if not c.get("namespace", c.ns):
        raise ValueError("Backup namespace does not exist")
    c.initialize()
    dest = Path(dest).resolve()
    dest.mkdir(parents=True, mode=0o700, exist_ok=False)
    recovery = Path.home() / ".local/state/obstackctl-recovery" / c.uid / c.ns
    recovery.mkdir(parents=True, mode=0o700, exist_ok=True)
    key = recovery / (dest.name + ".key")
    with key.open("x") as f:
        f.write(secrets.token_urlsafe(48))
    claims = volumes(c)
    with (c.state / "installer.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            with paused(c):
                for name, spec in claims.items():
                    pack(spec["path"], dest / (name + ".gpg"), key, True)
                pack(c.state, dest / "operator.gpg", key, False)
        finally:
            # Vault starts sealed after a deliberate cold stop.
            unseal(c)
    manifest = {
        "format": 2,
        "origin": [c.domain, c.port],
        "source": c.ns,
        "claims": {k: v["size"] for k, v in claims.items()},
        "sha256": {file.name: digest(file) for file in dest.glob("*.gpg")},
    }
    save(dest / "backup.json", manifest)
    crypt(key, dest / "backup.json", dest / "manifest.gpg", True)
    print("Encrypted backup:", dest, "Recovery key:", key, flush=True)


def unseal(c):
    import ssl

    from .bootstrap import API

    wait_for(
        "Vault pod",
        lambda: (
            c.get("pod", "vault-0")
            and c.get("pod", "vault-0")["status"]["phase"] == "Running"
        ),
        180,
    )

    def listener():
        r = subprocess.run(
            [*c.kn, "exec", "vault-0", "--", "bao", "status", "-format=json"],
            capture_output=True,
            timeout=15,
            check=False,
        )
        return r.returncode in (0, 2) and b'"sealed"' in r.stdout

    wait_for("Vault listener", listener, 120)
    with c.forward("pod/vault-0", 8200) as address:
        v = API(
            "https://" + address, ssl.create_default_context(cafile=c.state / "ca.crt")
        )
        if v.call("/v1/sys/seal-status")["sealed"]:
            keys = json.loads((c.state / "openbao-recovery.json").read_text())[
                "keys_base64"
            ]
            for share in keys:
                if not v.call("/v1/sys/unseal", {"key": share}, "PUT")["sealed"]:
                    break


def unpack(src, target, key, privileged):
    with tempfile.TemporaryDirectory() as tmp:
        plain = Path(tmp) / "volume.tar.gz"
        crypt(key, src, plain, False)
        # Inspect authenticated content before restoring file ownership as root.
        with tarfile.open(plain) as archive:
            for m in archive:
                if (
                    m.isdev()
                    or Path(m.name).is_absolute()
                    or ".." in Path(m.name).parts
                ):
                    raise ValueError("Unexpected path or device in backup")
                if (m.issym() or m.islnk()) and (
                    Path(m.linkname).is_absolute() or ".." in Path(m.linkname).parts
                ):
                    raise ValueError("Backup includes an external link")
        with plain.open("rb") as f:
            subprocess.run(
                [
                    *(["sudo", "-n"] if privileged else []),
                    "tar",
                    "--numeric-owner",
                    "-C",
                    str(target),
                    "-xzf",
                    "-",
                ],
                stdin=f,
                check=True,
            )


def restore(c, src, key):
    src = Path(src).resolve()
    key = Path(key).resolve()
    require_local_node(c)
    with tempfile.TemporaryDirectory() as work:
        manifest = Path(work) / "backup.json"
        crypt(key, src / "manifest.gpg", manifest, False)
        data = json.loads(manifest.read_text())
    if data["format"] != 2 or data["origin"] != [c.domain, c.port]:
        raise ValueError("Restore requires the original application origin")
    if c.get("namespace", c.ns) or c.state.exists():
        raise ValueError(
            "Restore target must be a new namespace with fresh operator state"
        )
    claims = data["claims"]
    import re

    if not claims or not all(
        re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", name) for name in claims
    ):
        raise ValueError("Invalid backup claim names")
    if {p.stem for p in src.glob("*.gpg")} != set(claims) | {"operator", "manifest"}:
        raise ValueError("Incomplete backup")
    if set(data["sha256"]) != {name + ".gpg" for name in set(claims) | {"operator"}}:
        raise ValueError("Incomplete volume checksums")
    for filename, checksum in data["sha256"].items():
        if digest(src / filename) != checksum:
            raise ValueError("Backup file checksum mismatch: " + filename)
    c.initialize()
    original = (c.state / "installation.json").read_bytes()
    unpack(src / "operator.gpg", c.state, key, False)
    (c.state / "installation.json").write_bytes(original)
    # Keep the new cluster/namespace's ingress private until a deliberate cutover.
    save(c.state / "restore.json", {"source": data["source"], "ingress": False})
    volume_specs = []
    mounts = []
    for i, (name, size) in enumerate(claims.items()):
        doc = {
            "apiVersion": "v1",
            "kind": "PersistentVolumeClaim",
            "metadata": {"name": name},
            "spec": {
                "accessModes": ["ReadWriteOnce"],
                "storageClassName": "local-path",
                "resources": {"requests": {"storage": size}},
            },
        }
        if name == "eagle-git":
            doc["metadata"].update(
                labels={"app.kubernetes.io/managed-by": "Helm"},
                annotations={
                    "meta.helm.sh/release-name": "obstack",
                    "meta.helm.sh/release-namespace": c.ns,
                },
            )
        run([*c.kn, "create", "-f", "-"], json.dumps(doc))
        volume_specs.append(
            {"name": f"v{i}", "persistentVolumeClaim": {"claimName": name}}
        )
        mounts.append({"name": f"v{i}", "mountPath": f"/vol/{i}", "readOnly": True})
    binder = {
        "apiVersion": "v1",
        "kind": "Pod",
        "metadata": {"name": "restore-bind"},
        "spec": {
            "automountServiceAccountToken": False,
            "containers": [
                {
                    "name": "bind",
                    "image": "python:3.13-slim",
                    "command": ["sleep", "600"],
                    "volumeMounts": mounts,
                }
            ],
            "volumes": volume_specs,
        },
    }
    run([*c.kn, "create", "-f", "-"], json.dumps(binder))
    run([*c.kn, "wait", "--for=condition=Ready", "pod/restore-bind", "--timeout=180s"])
    run([*c.kn, "delete", "pod/restore-bind", "--wait=true", "--grace-period=1"])
    for name, spec in volumes(c).items():
        if run(
            [
                "sudo",
                "-n",
                "find",
                spec["path"],
                "-mindepth",
                "1",
                "-maxdepth",
                "1",
                "-print",
                "-quit",
            ]
        ).strip():
            raise ValueError("Refusing to overwrite populated volume " + name)
        unpack(src / (name + ".gpg"), spec["path"], key, True)
    print("Fresh volumes restored. Starting the recovered services.", flush=True)
