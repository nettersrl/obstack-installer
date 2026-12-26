"""Enroll a fresh Eagle Infra Agent using its locally reported key fingerprint over SSH."""

import argparse
import hashlib
import json
import re
import shlex
import subprocess
from types import SimpleNamespace

from obstackctl.bootstrap import wait_for
from obstackctl.catalog import public_api
from obstackctl.cluster import Cluster, save
from obstackctl.settings import load_config

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("config")
parser.add_argument("target", help="SSH destination, with host key already trusted")
parser.add_argument("--ssh-config")
parser.add_argument("--environment", default="production")
args = parser.parse_args()
if not re.fullmatch(r"[a-zA-Z0-9._@:-]+", args.target) or args.target.startswith("-"):
    parser.error("Invalid SSH target")
config = load_config(args.config)
c = Cluster(SimpleNamespace(**{"port": 443, "cluster_uid": None, **config}))
ssh = ["ssh", "-o", "StrictHostKeyChecking=yes", "-o", "BatchMode=yes"]
if args.ssh_config:
    ssh += ["-F", args.ssh_config]
ssh += [args.target]


def remote(cmd, check=True, data=None):
    return subprocess.run(
        [*ssh, cmd], check=check, input=data, capture_output=True, text=True
    )


def write(path, content):
    quoted = shlex.quote(path)
    remote(
        f"sudo sh -ec 'umask 077; cat > {quoted}.obstack-new; mv {quoted}.obstack-new {quoted}'",
        data=content,
    )


def status():
    response = remote("sudo eagle-infra-agent status", False)
    return json.loads(response.stdout) if response.returncode == 0 else {}


admin = public_api(c, json.loads((c.state / "credentials.json").read_text()))
record = c.state / (
    "host-" + hashlib.sha256(args.target.encode()).hexdigest()[:16] + ".json"
)
if record.exists():
    old = json.loads(record.read_text())
    actual = status()
    if old["id"] != actual.get("host_id") or old["fingerprint"] != actual.get(
        "fingerprint"
    ):
        raise ValueError("Host identity differs from its enrollment receipt")
else:
    if status().get("host_id"):
        raise ValueError("Host is already enrolled. Inspect its existing owner.")
    remote("command -v eagle-infra-agent >/dev/null")
    token = admin.call(
        "/api/hosts/enrollment-tokens",
        {
            "collector_id": "main",
            "environment": args.environment,
            "producers": [
                {"name": "infra", "signals": ["logs", "metrics"]},
                {"name": "bee", "signals": ["traces", "metrics"]},
            ],
            "scope": {"namespaces": [], "stacks": [], "allow_nodes": False},
        },
    )["token"]
    origin = f"https://{c.domain}:{c.port}"
    tls = (
        'ca_file = "/etc/eagle-infra-agent/server-ca.pem"\n'
        if not config.get("issuer")
        else ""
    )
    if tls:
        write("/etc/eagle-infra-agent/server-ca.pem", (c.state / "ca.crt").read_text())
    # The agent collects what runs on the host, and tells Eagle of what needs an account.
    write(
        "/etc/eagle-infra-agent/agent.toml", f"eagle_url = {json.dumps(origin)}\n" + tls
    )
    write("/etc/eagle-infra-agent/enrollment.token", token)
    remote("sudo systemctl restart eagle-infra-agent")
    actual = wait_for(
        "host enrollment", lambda: v if (v := status()).get("host_id") else None, 120
    )
    old = {"id": actual["host_id"], "fingerprint": actual["fingerprint"]}
    save(record, old)
if not old.get("approved"):
    admin.call(
        "/api/hosts/" + old["id"] + "/decision",
        {"action": "approve", "fingerprint": old["fingerprint"]},
    )
    old["approved"] = True
    save(record, old)
wait_for(
    "approved Bee producer",
    lambda: (
        remote(
            "sudo test -s /var/lib/eagle-infra-agent/producers/bee.token", False
        ).returncode
        == 0
    ),
    180,
)
print("Approved managed host", old["id"])
