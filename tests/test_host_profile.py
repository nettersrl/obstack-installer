"""The generated host profile must match what the Bee launcher mounts."""

import json
import os
import re
import runpy
import shlex
import subprocess
import tempfile
import tomllib
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
HOST = ROOT / "obstackctl/assets/host"


class HostProfile(unittest.TestCase):
    def test_bee_reaches_the_agent_through_the_paths_the_launcher_mounts(self):
        # The launcher adds the mounts only for these exact paths. With any other
        # value Bee starts and traces, but its metrics never reach the agent.
        launcher = (HOST / "run-docker.sh").read_text()
        mounted = dict(
            re.findall(r't\.get\("(eagle_\w+)"\)!="([^"]+)"', launcher),
        )
        self.assertEqual(set(mounted), {"eagle_socket", "eagle_token_file"})
        # The script tightens the umask of the process it runs in.
        umask = os.umask(0o077)
        self.addCleanup(os.umask, umask)
        with tempfile.TemporaryDirectory() as folder:
            source = (HOST / "configure.py").read_text()
            exec(
                compile(
                    source.replace("/etc/obstackctl-host", folder),
                    "configure.py",
                    "exec",
                ),
                {},
            )
            topology = json.loads((Path(folder) / "bee.yaml").read_text())["topology"]
        self.assertEqual(
            {name: topology[name] for name in mounted},
            mounted,
        )

    def test_an_enrolled_host_is_in_an_environment_and_chooses_what_it_collects(self):
        written, calls = {}, []

        def ssh(command, check=True, input=None, **_):
            remote = command[-1]
            if remote.startswith("sudo sh -ec"):
                script = shlex.split(remote)[-1]
                written[script.split()[-1]] = input
            enrolled = "/etc/eagle-infra-agent/enrollment.token" in written
            status = {"host_id": "h", "fingerprint": "f"} if enrolled else {}
            return subprocess.CompletedProcess(command, 0, stdout=json.dumps(status))

        def call(path, body):
            calls.append((path, body))
            return {"token": "one-use"}

        with tempfile.TemporaryDirectory() as folder:
            state = Path(folder)
            (state / "credentials.json").write_text("{}")
            (state / "ca.crt").write_text("authority")
            cluster = SimpleNamespace(state=state, domain="eagle.test", port=443)
            with (
                mock.patch("sys.argv", ["enroll-host.py", "install.toml", "node", "--environment", "staging"]),
                mock.patch("subprocess.run", ssh),
                mock.patch("obstackctl.settings.load_config", lambda _: {}),
                mock.patch("obstackctl.cluster.Cluster", lambda _: cluster),
                mock.patch("obstackctl.catalog.public_api", lambda *_: SimpleNamespace(call=call)),
                mock.patch("obstackctl.bootstrap.wait_for", lambda _, probe, __: probe()),
                mock.patch("builtins.print"),
            ):
                runpy.run_path(str(ROOT / "scripts/enroll-host.py"), run_name="__main__")
        self.assertEqual(
            tomllib.loads(written["/etc/eagle-infra-agent/agent.toml"]),
            {
                "eagle_url": "https://eagle.test:443",
                "ca_file": "/etc/eagle-infra-agent/server-ca.pem",
            },
        )
        self.assertEqual(
            [path for path, _ in calls],
            ["/api/hosts/enrollment-tokens", "/api/hosts/h/decision"],
        )
        self.assertEqual(calls[0][1]["environment"], "staging")


if __name__ == "__main__":
    unittest.main()
