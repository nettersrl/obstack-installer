"""Context-bound Kubernetes and operator-state operations."""

import base64
import contextlib
import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

ASSETS = Path(__file__).parent / "assets"


def run(args, data=None):
    return subprocess.run(
        args, input=data, text=True, check=True, stdout=subprocess.PIPE
    ).stdout


def save(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent, mode="w", delete=False) as file:
        json.dump(data, file)
        file.flush()
        os.fsync(file.fileno())
    os.replace(file.name, path)


class Cluster:
    def __init__(self, args):
        self.ns = args.namespace
        self.domain = args.domain
        self.port = args.port
        self.external = getattr(args, "external", {})
        self.context = args.context
        self.k = ["kubectl", "--context", self.context]
        self.kn = [*self.k, "-n", self.ns]
        self.uid = run(
            [
                *self.k,
                "get",
                "namespace",
                "kube-system",
                "-o",
                "jsonpath={.metadata.uid}",
            ]
        )
        if args.cluster_uid and self.uid != args.cluster_uid:
            raise ValueError("Selected cluster differs from --cluster-uid")
        self.state = Path.home() / ".local/state/obstackctl" / self.uid / self.ns
        self.values = {
            "domain": self.domain,
            "port": self.port,
            "externalPostgres": "postgresql" in self.external,
        }
        self.helm = shutil.which("helm") or str(
            Path.home() / ".local/share/obstackctl/tools/helm"
        )

    def get(self, resource, name):
        raw = run([*self.kn, "get", resource, name, "--ignore-not-found", "-o", "json"])
        return json.loads(raw) if raw else None

    def preflight(self):
        for kind in ("ingressroutes", "tlsoptions", "serverstransports"):
            run([*self.k, "get", "crd", kind + ".traefik.io", "-o", "name"])
        nodes = json.loads(run([*self.k, "get", "nodes", "-o", "json"]))["items"]
        if not any(
            n["status"]["nodeInfo"]["architecture"] == "amd64"
            and any(
                v["type"] == "Ready" and v["status"] == "True"
                for v in n["status"]["conditions"]
            )
            and not n["spec"].get("unschedulable")
            for n in nodes
        ):
            raise ValueError("No ready, schedulable amd64 node")
        classes = json.loads(run([*self.k, "get", "storageclass", "-o", "json"]))[
            "items"
        ]
        if not any(
            s["metadata"]
            .get("annotations", {})
            .get("storageclass.kubernetes.io/is-default-class")
            == "true"
            for s in classes
        ):
            raise ValueError(
                "Configure a default storage class for the bundled volumes"
            )
        run([*self.k, "auth", "can-i", "create", "namespaces"])
        run(
            [
                *self.k,
                "auth",
                "can-i",
                "create",
                "clusterrolebindings.rbac.authorization.k8s.io",
            ]
        )
        run([self.helm, "version", "--short"])

    def initialize(self):
        self.state.mkdir(mode=0o700, parents=True, exist_ok=True)
        if self.state.stat().st_mode & 0o077:
            raise ValueError("Operator directory must be private")
        ns = self.get("namespace", self.ns)
        path = self.state / "installation.json"
        if ns:
            if (
                ns["metadata"].get("labels", {}).get("app.kubernetes.io/managed-by")
                != "obstackctl"
                or not path.exists()
            ):
                raise ValueError("Namespace already exists outside this installation")
            saved = json.loads(path.read_text())
            if saved != [ns["metadata"]["uid"], self.domain, self.port]:
                raise ValueError(
                    "Installation identity or origin differs from saved state"
                )
        else:
            if path.exists():
                raise ValueError(
                    "Installation namespace disappeared; use a fresh name or restore"
                )
            ns = json.loads(
                run(
                    [*self.k, "create", "-f", "-", "-o", "json"],
                    json.dumps(
                        {
                            "apiVersion": "v1",
                            "kind": "Namespace",
                            "metadata": {
                                "name": self.ns,
                                "labels": {
                                    "app.kubernetes.io/managed-by": "obstackctl"
                                },
                            },
                        }
                    ),
                )
            )
            save(path, [ns["metadata"]["uid"], self.domain, self.port])

    def secret(self, name, entries, kind="Opaque"):
        encoded = {
            k: base64.b64encode(v.encode() if isinstance(v, str) else v).decode()
            for k, v in entries.items()
        }
        current = self.get("secret", name)
        if current:
            if current.get("data") == encoded:
                return
            if (
                current["metadata"]
                .get("labels", {})
                .get("app.kubernetes.io/managed-by")
                != "obstackctl"
            ):
                raise ValueError(f"Existing Secret {name} has a different owner")
        body = {
            "apiVersion": "v1",
            "kind": "Secret",
            "type": kind,
            "metadata": {
                "name": name,
                "labels": {"app.kubernetes.io/managed-by": "obstackctl"},
            },
            "data": encoded,
        }
        if current:
            body["metadata"]["resourceVersion"] = current["metadata"]["resourceVersion"]
        run([*self.kn, "replace" if current else "create", "-f", "-"], json.dumps(body))

    def apply_phase(self, phase):
        # A resumed installation must never roll back an already-applied phase.
        versions = json.loads(
            run(
                [
                    self.helm,
                    "list",
                    "--kube-context",
                    self.context,
                    "-n",
                    self.ns,
                    "-o",
                    "json",
                    "--all",
                ]
            )
        )
        if any(v["name"] == "obstack" for v in versions):
            previous = json.loads(
                run(
                    [
                        self.helm,
                        "get",
                        "values",
                        "obstack",
                        "--kube-context",
                        self.context,
                        "-n",
                        self.ns,
                        "-o",
                        "json",
                    ]
                )
            )
            if int(previous.get("phase", 0)) > phase:
                return
        print(f"Applying chart phase {phase}", flush=True)
        run(
            [
                self.helm,
                "upgrade",
                "--install",
                "obstack",
                str(ASSETS / "chart"),
                "--kube-context",
                self.context,
                "-n",
                self.ns,
                "--history-max",
                "5",
                "--timeout",
                "5m",
                "-f",
                "-",
            ],
            json.dumps({**self.values, "phase": phase}),
        )

    @contextlib.contextmanager
    def forward(self, resource, port):
        from collections import deque
        from threading import Thread

        with tempfile.TemporaryFile(mode="w+") as diagnostic:
            proc = subprocess.Popen(
                [*self.kn, "port-forward", "--address=127.0.0.1", resource, f":{port}"],
                stdout=subprocess.PIPE,
                stderr=diagnostic,
                text=True,
            )
            try:
                line = proc.stdout.readline()
                match = re.search(r"127\.0\.0\.1:(\d+)", line)
                if not match:
                    diagnostic.seek(0)
                    raise RuntimeError(
                        f"Cannot forward {resource}: {diagnostic.read(400).strip()}"
                    )
                drain = Thread(target=deque, args=(proc.stdout, 0), daemon=True)
                drain.start()
                yield f"127.0.0.1:{match.group(1)}"
            finally:
                proc.terminate()
                proc.wait(timeout=10)
                proc.stdout.close()

    def wait(self, name):
        run([*self.kn, "rollout", "status", name, "--timeout=300s"])
