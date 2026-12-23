"""The generated host profile must match what the Bee launcher mounts."""

import json
import os
import re
import tempfile
import unittest
from pathlib import Path

HOST = Path(__file__).resolve().parents[1] / "obstackctl/assets/host"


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


if __name__ == "__main__":
    unittest.main()
