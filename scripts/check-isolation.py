"""Check the signed gateway, independent Auth authorities and runtime network policy."""

import argparse
import json
import subprocess
from types import SimpleNamespace
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from obstackctl.catalog import public_api
from obstackctl.cluster import Cluster
from obstackctl.settings import load_config

parser = argparse.ArgumentParser()
parser.add_argument("first")
parser.add_argument("second")
args = parser.parse_args()
clusters = [
    Cluster(SimpleNamespace(**{"port": 8843, "cluster_uid": None, **load_config(file)}))
    for file in [args.first, args.second]
]
apis = [
    public_api(c, json.loads((c.state / "credentials.json").read_text()))
    for c in clusters
]
for c, own, other in zip(clusters, apis, reversed(apis)):
    endpoint = f"https://ingest.{c.domain}:{c.port}/v1/traces"
    for req in [
        Request(endpoint, data=b"", headers={"Content-Type": "application/x-protobuf"}),
        Request(own.url + "/api/me", headers=other.headers),
    ]:
        try:
            with urlopen(req, context=own.tls, timeout=10):
                pass
        except HTTPError as err:
            if err.code not in [401, 403]:
                raise
        else:
            raise RuntimeError("Unexpected authorization success")
    check = [*c.kn, "exec", "deploy/eagle-functions", "--", "bash", "-c"]
    subprocess.run(
        [*check, 'timeout 4 bash -c "</dev/tcp/eagle-broker/8081"'], check=True
    )
    for endpoint in ["valkey/6379", "vault/8200", "obstack-auth/8082"]:
        # Prove the destination is serving a permitted peer before testing denial.
        subprocess.run(
            [
                *c.kn,
                "exec",
                "deploy/eagle-server",
                "--",
                "bash",
                "-c",
                'timeout 4 bash -c "</dev/tcp/$1" _ "$1"',
                "_",
                endpoint,
            ],
            check=True,
        )
        result = subprocess.run(
            [*check, 'timeout 3 bash -c "</dev/tcp/$1" _ "$1"', "_", endpoint],
            capture_output=True,
            check=False,
        )
        if result.returncode != 124 and not (
            result.returncode == 1 and b"Connection refused" in result.stderr
        ):
            raise RuntimeError(
                f"NetworkPolicy check for {endpoint} exited {result.returncode}"
            )
    print(
        c.ns,
        "denied unsigned uploads, foreign credentials and runtime access to control services",
    )
