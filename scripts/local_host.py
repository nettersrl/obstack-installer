"""Connect a disposable guest to local ingress without copying workstation private keys."""

import hashlib
import json
import os
import shlex
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

from obstackctl.cluster import Cluster
from obstackctl.settings import load_config


def connect(config_path, ssh):
    c = Cluster(
        SimpleNamespace(
            **{"port": 8843, "cluster_uid": None, **load_config(config_path)}
        )
    )
    names = [c.domain, "ingest." + c.domain]
    # The UIDs and host key are already scoped to a dedicated local trial.
    with (c.state / "ca.crt").open("rb") as f:
        subprocess.run(
            [
                *ssh,
                "sudo install -d /etc/eagle-infra-agent && sudo tee /etc/eagle-infra-agent/server-ca.pem >/dev/null",
            ],
            stdin=f,
            check=True,
        )
    test = f"sudo curl -fsS --noproxy '*' --max-time 5 --cacert /etc/eagle-infra-agent/server-ca.pem https://{c.domain}:{c.port}/ready"
    if subprocess.run([*ssh, test], capture_output=True, check=False).returncode == 0:
        return
    remote_hosts = (
        "import socket,sys\n"
        "from pathlib import Path\n"
        "missing=[]\n"
        "for name in sys.argv[1:]:\n"
        " try: ip=socket.gethostbyname(name)\n"
        " except socket.gaierror: missing.append(name); continue\n"
        ' if ip!="127.0.0.1": raise SystemExit("Local trial hostname already resolves elsewhere: "+name)\n'
        "if missing:\n"
        ' with Path("/etc/hosts").open("a") as out: print("127.0.0.1",*missing,"# obstackctl",file=out)\n'
    )
    subprocess.run(
        [*ssh, shlex.join(["sudo", "python3", "-c", remote_hosts, *names])], check=True
    )
    ident = hashlib.sha256(json.dumps([c.uid, c.ns, ssh]).encode()).hexdigest()[:14]
    sock = Path(os.environ.get("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")) / (
        "obstack-" + ident + ".sock"
    )

    def start(unit, cmd):
        if subprocess.run(
            ["systemctl", "--user", "is-active", "--quiet", unit], check=False
        ).returncode:
            subprocess.run(
                [
                    "systemd-run",
                    "--user",
                    "--unit=" + unit,
                    "--collect",
                    "--property=UMask=0077",
                    "--property=Restart=on-failure",
                    *cmd,
                ],
                check=True,
            )

    start(
        "obstack-bridge-" + ident,
        [
            sys.executable,
            str(Path(__file__).with_name("vm-bridge.py")),
            str(c.state),
            str(sock),
        ],
    )
    start(
        "obstack-tunnel-" + ident,
        [
            *ssh[:-1],
            "-NT",
            "-o",
            "ExitOnForwardFailure=yes",
            "-o",
            "ServerAliveInterval=20",
            "-R",
            f"127.0.0.1:{c.port}:{sock}",
            ssh[-1],
        ],
    )
    subprocess.run(
        [
            *ssh,
            test.replace("--max-time 5", "--max-time 5 --retry 5 --retry-all-errors"),
        ],
        check=True,
    )
