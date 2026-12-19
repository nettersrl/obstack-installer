"""Create the packaged host security monitors and route them to EagleSRE."""

import hashlib
import json

from .bootstrap import API, SECURITY_NAMESPACE, wait_for
from .cluster import ASSETS


def publish(api, tenant):
    """One monitor per security event kind, all sources of the Host security service.

    A monitor's state changes reach people only through EagleSRE: Eagle sends
    them there, and the service listing the monitor as a source opens the
    incident. The service starts without an escalation policy, so incidents
    appear and nobody is paged until an operator chooses who is.
    """
    blueprint = json.loads((ASSETS / "blueprints/security/monitors.json").read_text())
    binding = api.call("/api/telemetry-bindings/" + tenant)
    if binding.get("piper_security_namespace") != SECURITY_NAMESPACE:
        raise RuntimeError("Eagle did not bind the security namespace")
    operation = api.call("/api/hosts/security/drift", {"days": 1})

    def read():
        status = api.call(operation["status_url"])
        if status["status"] in ("queued", "running"):
            return None
        if status["status"] != "succeeded":
            raise RuntimeError("Security history read " + status["status"])
        return api.call(status["result_url"])

    if not wait_for("security history", read, 90)["connected"]:
        raise RuntimeError("Security history is not connected")

    existing = {m["name"]: m for m in api.call("/api/monitors")}
    ids = []
    for item in blueprint["monitors"]:
        monitor = {
            "name": blueprint["prefix"] + item["name"],
            "promql": blueprint["query"].replace("REASON", item["key"]),
            "comparator": "gt",
            "threshold": 0,
            "severity": item["severity"],
            "for_secs": 0,
            "enabled": True,
            "source": "security",
        }
        current = existing.get(monitor["name"])
        if current is None:
            current = api.call("/api/monitors", monitor)
        elif current["source"] != "security":
            raise RuntimeError("Monitor name conflict: " + monitor["name"])
        elif current["promql"] != monitor["promql"]:
            # Keep what an operator tuned; only the packaged query moves.
            current = api.call(
                "/api/monitors/" + current["id"],
                {**{k: current[k] for k in monitor}, "promql": monitor["promql"]},
            )
        ids.append(current["id"])

    sre = API(api.url + "/sre-api", api.tls)
    sre.headers["Authorization"] = (
        "Bearer " + api.call("/api/sre/session", {})["access_token"]
    )
    path = "/v1/resources/services"
    name = blueprint["service"]["name"]
    service = next(
        (s for s in sre.call(path)["items"] if s["data"].get("name") == name), None
    )
    data = {**blueprint["service"], **(service["data"] if service else {})}
    data["source_ids"] = sorted(set(data.get("source_ids", [])).union(ids))
    if not service or data != service["data"]:
        sre.headers["Idempotency-Key"] = hashlib.sha256(
            json.dumps(data, sort_keys=True).encode()
        ).hexdigest()
        sre.call(
            path,
            {
                "data": data,
                **(
                    {"id": service["id"], "version": service["version"]}
                    if service
                    else {}
                ),
            },
        )
