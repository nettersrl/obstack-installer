"""Install Bee and its node-local relay on a dedicated, SSH-accessible managed host."""

import argparse
import re
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path

from obstackctl.cluster import ASSETS
from obstackctl.distribution import read_release

p = argparse.ArgumentParser(description=__doc__)
p.add_argument("config")
p.add_argument("target")
p.add_argument("--mode", choices=["local", "public"], default="public")
p.add_argument("--release", type=Path)
p.add_argument("--ssh-config")
p.add_argument(
    "--environment",
    default="production",
    help="Environment that Eagle writes on everything the node sends",
)
p.add_argument(
    "--agent-package",
    type=Path,
    help="Install this Eagle Infra Agent deb when the agent is absent",
)
p.add_argument(
    "--node-license-key-file",
    help="Private license key path already on the remote Bee node",
)
a = p.parse_args()
if not re.fullmatch(r"[a-zA-Z0-9._@:-]+", a.target) or a.target.startswith("-"):
    p.error("Invalid SSH target")
if not re.fullmatch(r"[a-z][a-z0-9-]{0,31}", a.environment):
    p.error("Name the environment in lowercase, such as production or staging")
source = a.release or (
    Path.home() / ".local/state/obstackctl-release/local.json"
    if a.mode == "local"
    else ASSETS / "public-release.json"
)
image = read_release(source, a.mode)["bee"]
opts = ["-F", a.ssh_config] if a.ssh_config else []
ssh = ["ssh", "-o", "StrictHostKeyChecking=yes", "-o", "BatchMode=yes", *opts, a.target]


def remote(cmd, **kwargs):
    return subprocess.run([*ssh, cmd], check=True, **kwargs)


def install_file(src, target, mode="0600"):
    with Path(src).open("rb") as f:
        remote(
            "sudo sh -ec "
            + shlex.quote(
                f"umask 077; cat > {target}.new; chmod {mode} {target}.new; mv {target}.new {target}"
            ),
            stdin=f,
        )


folder = "/etc/obstackctl-host"
remote(f"sudo install -d -m 700 {folder}; command -v docker >/dev/null")
if subprocess.run(
    [*ssh, "command -v eagle-infra-agent >/dev/null"], check=False
).returncode:
    with tempfile.TemporaryDirectory() as temp:
        package = a.agent_package
        if not package:
            from agent_package import fetch

            package = Path(temp) / "agent.deb"
            fetch(package)
        install_file(package, folder + "/agent.deb")
    remote(f"sudo apt-get install -y {folder}/agent.deb")
if a.mode == "local":
    from local_host import connect

    connect(a.config, ssh)
subprocess.run(
    [
        sys.executable,
        str(Path(__file__).with_name("enroll-host.py")),
        a.config,
        a.target,
        "--environment",
        a.environment,
        *(["--ssh-config", a.ssh_config] if a.ssh_config else []),
    ],
    check=True,
)
if a.mode == "local":
    source_proc = subprocess.Popen(["docker", "save", image], stdout=subprocess.PIPE)
    try:
        remote("sudo docker load", stdin=source_proc.stdout)
    finally:
        source_proc.stdout.close()
    if source_proc.wait():
        raise ValueError("Local Bee image export failed")
else:
    remote("sudo docker pull " + shlex.quote(image))
for name in ["configure.py", "run-docker.sh", "preflight.sh"]:
    install_file(ASSETS / "host" / name, folder + "/" + name, "0700")
remote(f"sudo python3 {folder}/configure.py")
if (
    a.mode == "public"
    and subprocess.run(
        [*ssh, "sudo test -s /etc/obstack-bee/license.json"], check=False
    ).returncode
):
    key = a.node_license_key_file
    if not key or not re.fullmatch(r"/[A-Za-z0-9_./-]+", key):
        p.error(
            "Supply --node-license-key-file with the private remote path for initial activation"
        )
    remote(
        "sudo install -d -m 700 /etc/obstack-bee && sudo docker run --rm -v /etc/machine-id:/etc/machine-id:ro -v /etc/obstack-bee:/etc/obstack-bee -v "
        + shlex.quote(key + ":/run/activation:ro")
        + " --entrypoint obstack-bee-license "
        + shlex.quote(image)
        + ' activate --key-file /run/activation --name "$(hostname)"'
    )
vector = "docker.io/timberio/vector:0.63.0-debian@sha256:66a72f7c2ba5e0a8a188cf8d5ea50eb7f9802b24150190fed33e577eb60bba54"
remote(f"sudo docker pull {vector}")
remote(
    f"sudo docker run --rm --network host -v {folder}/vector.yaml:/etc/vector/vector.yaml:ro -v /var/lib/eagle-infra-agent/producers/bee.token:/etc/relay/token:ro {vector} validate --no-environment /etc/vector/vector.yaml"
)
status = subprocess.run(
    [
        *ssh,
        "sudo docker inspect --format '{{ index .Config.Labels \"obstackctl.role\" }}' obstack-node-vector",
    ],
    capture_output=True,
    text=True,
    check=False,
)
if status.returncode == 0:
    if status.stdout.strip() != "relay":
        raise ValueError("An existing container owns the Vector name")
    remote("sudo docker rm -f obstack-node-vector >/dev/null")
remote(
    f"sudo docker run -d --name obstack-node-vector --label obstackctl.role=relay --restart unless-stopped --network host -v {folder}/vector.yaml:/etc/vector/vector.yaml:ro -v /var/lib/eagle-infra-agent/producers/bee.token:/etc/relay/token:ro {vector} --config /etc/vector/vector.yaml"
)
# A name collision must never stop someone else's existing workload.
probe = subprocess.run(
    [
        *ssh,
        "sudo docker inspect --format '{{range .Mounts}}{{println .Source}}{{end}}' obstackctl-bee",
    ],
    capture_output=True,
    text=True,
    check=False,
)
if probe.returncode == 0 and folder + "/bee.yaml" not in probe.stdout.splitlines():
    raise ValueError("Existing obstackctl-bee container is outside this installation")
remote(
    f"sudo {folder}/run-docker.sh --image {shlex.quote(image)} --name obstackctl-bee --config {folder}/bee.yaml"
)
