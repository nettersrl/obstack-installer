"""Generate private loopback configurations on an enrolled node."""

import base64
import json
import os
import secrets
from pathlib import Path

os.umask(0o077)
folder = Path("/etc/obstackctl-host")
password = folder / "vector-password"
if not password.exists():
    with password.open("x") as f:
        f.write(secrets.token_urlsafe(32))
pwd = password.read_text()
# JSON is valid YAML. The local Vector process receives the agent-managed token by mount.
vector = {
    "secret": {
        "relay": {
            "type": "directory",
            "path": "/etc/relay",
            "remove_trailing_whitespace": True,
        }
    },
    "sources": {
        "bee": {
            "type": "http_server",
            "address": "127.0.0.1:14328",
            "path": "/v1/traces",
            "strict_path": True,
            "framing": {"method": "bytes"},
            "decoding": {"codec": "bytes"},
            "log_namespace": False,
            "auth": {"strategy": "basic", "username": "bee", "password": pwd},
        }
    },
    "sinks": {
        "gateway": {
            "type": "http",
            "inputs": ["bee"],
            "uri": "http://127.0.0.1:14318/v1/traces",
            "method": "post",
            "encoding": {"codec": "raw_message"},
            "framing": {"method": "bytes"},
            "batch": {"max_events": 1},
            "compression": "none",
            "request": {
                "headers": {
                    "Content-Type": "application/x-protobuf",
                    "Authorization": "Bearer SECRET[relay.token]",
                }
            },
            "healthcheck": {"enabled": False},
        }
    },
}
bee = {
    "operation_mode": "external_only",
    "runtime_channel": {"enabled": False, "inject": {"enabled": False}},
    "correlation": {"inject_carrier": False},
    # Bee posts its own metrics, capture state and call relationships to the
    # agent through this socket. run-docker.sh mounts exactly these two paths.
    "topology": {
        "use_local_docker": True,
        "eagle_socket": "/run/eagle-infra-agent/context.sock",
        "eagle_token_file": "/var/lib/eagle-infra-agent/producers/bee.token",
    },
    "export": {
        "endpoint": "http://127.0.0.1:14328",
        "headers": {
            "Authorization": "Basic "
            + base64.b64encode(("bee:" + pwd).encode()).decode()
        },
    },
    "pipeline": {
        "minimum_event_duration": "0s",
        "minimum_protocol_event_duration": "0ms",
    },
}
for name, doc in [("vector", vector), ("bee", bee)]:
    path = folder / (name + ".yaml")
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(doc))
    tmp.replace(path)
