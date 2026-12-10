"""Provision an isolated PostgreSQL provider for the repeat-install acceptance test."""

import json
import os
import secrets
from pathlib import Path

from obstackctl.cluster import run, save

os.umask(0o077)
context = "default"
k = ["kubectl", "--context", context]
uid = run([*k, "get", "ns", "kube-system", "-o", "jsonpath={.metadata.uid}"])
ns = "obstack-test-provider"
trial = "obstack-repeat"
d = Path.home() / ".local/state/obstackctl" / uid / "repeat-provider"
d.mkdir(parents=True, exist_ok=True, mode=0o700)
kn = [*k, "-n", ns]


def apply(doc):
    run([*kn, "apply", "--server-side", "-f", "-"], json.dumps(doc))


if not (d / "roles.json").exists():
    if run([*k, "get", "ns", ns, "--ignore-not-found", "-o", "name"]):
        raise SystemExit("Provider namespace already exists")
    save(
        d / "roles.json",
        {
            name: secrets.token_hex(32)
            for name in ("postgres", "auth", "eagle", "sre", "scripts")
        },
    )
keys = json.loads((d / "roles.json").read_text())
if not run([*k, "get", "ns", ns, "--ignore-not-found", "-o", "name"]):
    run([*k, "create", "ns", ns])
apply(
    {
        "apiVersion": "v1",
        "kind": "Secret",
        "metadata": {"name": "pg"},
        "stringData": {"password": keys["postgres"]},
    }
)
apply(
    {
        "apiVersion": "v1",
        "kind": "Service",
        "metadata": {"name": "postgres"},
        "spec": {"selector": {"app": "pg"}, "ports": [{"port": 5432}]},
    }
)
apply(
    {
        "apiVersion": "networking.k8s.io/v1",
        "kind": "NetworkPolicy",
        "metadata": {"name": "postgres"},
        "spec": {
            "podSelector": {"matchLabels": {"app": "pg"}},
            "ingress": [
                {
                    "from": [
                        {
                            "namespaceSelector": {
                                "matchLabels": {"kubernetes.io/metadata.name": trial}
                            },
                            "podSelector": {
                                "matchExpressions": [
                                    {
                                        "key": "app",
                                        "operator": "In",
                                        "values": [
                                            "obstack-auth",
                                            "eagle-server",
                                            "eaglesre",
                                        ],
                                    }
                                ]
                            },
                        }
                    ],
                    "ports": [{"port": 5432}],
                }
            ],
        },
    }
)
db = {
    "name": "pg",
    "image": "postgres:17",
    "env": [
        {
            "name": "POSTGRES_PASSWORD",
            "valueFrom": {"secretKeyRef": {"name": "pg", "key": "password"}},
        },
        {"name": "PGDATA", "value": "/data/db"},
    ],
    "volumeMounts": [{"name": "data", "mountPath": "/data"}],
    "readinessProbe": {"exec": {"command": ["pg_isready", "-U", "postgres"]}},
}
apply(
    {
        "apiVersion": "apps/v1",
        "kind": "StatefulSet",
        "metadata": {"name": "pg"},
        "spec": {
            "serviceName": "postgres",
            "replicas": 1,
            "selector": {"matchLabels": {"app": "pg"}},
            "template": {
                "metadata": {"labels": {"app": "pg"}},
                "spec": {"automountServiceAccountToken": False, "containers": [db]},
            },
            "volumeClaimTemplates": [
                {
                    "metadata": {"name": "data"},
                    "spec": {
                        "accessModes": ["ReadWriteOnce"],
                        "resources": {"requests": {"storage": "5Gi"}},
                    },
                }
            ],
        },
    }
)
run([*kn, "rollout", "status", "sts/pg", "--timeout=180s"])
urls = {}
for name in ["auth", "eagle", "sre", "scripts"]:
    role = "obstack_" + name
    psql = [
        *kn,
        "exec",
        "-i",
        "pg-0",
        "--",
        "psql",
        "-X",
        "-v",
        "ON_ERROR_STOP=1",
        "-U",
        "postgres",
        "-At",
    ]
    if not run(psql, f"select 1 from pg_roles where rolname='{role}';").strip():
        rights = "CREATEDB CREATEROLE" if name == "scripts" else ""
        run(psql, f"create role {role} login {rights} password '{keys[name]}';")
    if not run(psql, f"select 1 from pg_database where datname='{role}';").strip():
        run(psql, f"create database {role} owner {role};")
    urls[name] = f"postgres://{role}:{keys[name]}@postgres.{ns}.svc:5432/{role}"
save(d / "urls.json", urls)
(d / "repeat.toml").write_text(
    f'context="default"\ncluster_uid="{uid}"\nnamespace="{trial}"\ndomain="repeat.obstack.test"\nport=8843\nemail="admin@repeat.obstack.test"\n[external.postgresql]\ncredentials_file="urls.json"\n'
)
print(d / "repeat.toml")
