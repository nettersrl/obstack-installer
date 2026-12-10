"""Use an authorized synthetic producer and query all three signals through Eagle."""

import base64
import hashlib
import json
import os
import struct
import time
import uuid
from datetime import UTC, datetime, timedelta
from urllib.request import Request, urlopen

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import (
    Encoding,
    NoEncryption,
    PrivateFormat,
    PublicFormat,
)

from .bootstrap import API, wait_for
from .catalog import public_api
from .cluster import save


def b64(data):
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def compact(obj):
    return json.dumps(obj, separators=(",", ":"), sort_keys=True).encode()


def varint(n):
    buf = bytearray()
    while n > 127:
        buf.append((n & 127) | 128)
        n >>= 7
    buf.append(n)
    return bytes(buf)


def field(n, value):
    if isinstance(value, str):
        value = value.encode()
    return varint(n * 8 + 2) + varint(len(value)) + value


def fixed(n, value):
    return varint(n * 8 + 1) + struct.pack("<Q", value)


def attr(key, val):
    return field(1, key) + field(2, field(1, val))


def signal_body(signal, marker, trace):
    now = time.time_ns()
    if signal == "logs":
        rec = (
            fixed(1, now)
            + varint(16)
            + varint(9)
            + field(3, "INFO")
            + field(5, field(1, "eagle.trigger.probe"))
            + field(6, attr("marker", marker))
            + field(9, trace)
        )
    elif signal == "traces":
        rec = (
            field(1, trace)
            + field(2, os.urandom(8))
            + field(5, marker)
            + varint(48)
            + varint(2)
            + fixed(7, now - 5_000_000)
            + fixed(8, now)
        )
    else:
        point = (
            field(7, attr("marker", marker))
            + fixed(3, now)
            + varint(33)
            + struct.pack("<d", 1.0)
        )
        rec = field(1, "obstack_install_probe") + field(5, field(1, point))
    scope = field(1, field(1, "installer")) + field(2, rec)
    return field(
        1,
        field(1, field(1, attr("service.name", "obstack-install-canary")))
        + field(2, scope),
    )


class Host:
    def __init__(self, c, admin):
        self.api = API(admin.url, admin.tls)
        self.gateway = f"https://ingest.{c.domain}:{c.port}"
        path = c.state / "probe-host.json"
        if path.exists():
            record = json.loads(path.read_text())
            self.key = Ed25519PrivateKey.from_private_bytes(
                bytes.fromhex(record["key"])
            )
        else:
            self.key = Ed25519PrivateKey.generate()
            record = {
                "key": self.key.private_bytes(
                    Encoding.Raw, PrivateFormat.Raw, NoEncryption()
                ).hex(),
                "installation": str(uuid.uuid4()),
            }
            save(path, record)
        self.pub = {
            "kty": "OKP",
            "crv": "Ed25519",
            "x": b64(
                self.key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
            ),
        }
        self.thumb = b64(hashlib.sha256(compact(self.pub)).digest())
        if "id" not in record:
            token = admin.call(
                "/api/hosts/enrollment-tokens",
                {
                    "collector_id": "main",
                    "producers": [
                        {"name": "infra", "signals": ["logs", "metrics"]},
                        {"name": "bee", "signals": ["traces"]},
                    ],
                    "scope": {"namespaces": [], "stacks": [], "allow_nodes": False},
                },
            )["token"]
            enrolled = self.send(
                self.api.url + "/agent/v1/enroll",
                compact(
                    {
                        "token": token,
                        "installation_id": record["installation"],
                        "metadata": {
                            "hostname": "installation-probe",
                            "os": "Linux",
                            "version": "obstackctl",
                            "kernel": "synthetic",
                        },
                    }
                ),
            )
            self.id = json.loads(enrolled)["host_id"]
            record["id"] = self.id
            save(path, record)
        self.id = record["id"]
        if not record.get("approved"):
            admin.call(
                f"/api/hosts/{self.id}/decision",
                {"action": "approve", "fingerprint": self.thumb},
            )
            record["approved"] = True
            save(path, record)

    def send(self, url, body, token=None):
        nonce = self.api.call("/agent/v1/challenge", {"thumbprint": self.thumb})[
            "nonce"
        ]
        payload = {
            "htm": "POST",
            "htu": url,
            "iat": int(time.time()),
            "jti": b64(os.urandom(32)),
            "nonce": nonce,
            "bht": b64(hashlib.sha256(body).digest()),
        }
        headers = {"Content-Type": "application/json"}
        if token:
            payload["ath"] = b64(hashlib.sha256(token.encode()).digest())
            headers.update(
                {
                    "Content-Type": "application/x-protobuf",
                    "Authorization": "DPoP " + token,
                }
            )
        message = (
            b64(compact({"typ": "dpop+jwt", "alg": "EdDSA", "jwk": self.pub}))
            + "."
            + b64(compact(payload))
        )
        headers["DPoP"] = message + "." + b64(self.key.sign(message.encode()))
        with urlopen(
            Request(url, data=body, headers=headers), context=self.api.tls, timeout=40
        ) as res:
            return res.read()

    def upload(self, signal, body):
        session = json.loads(
            self.send(
                self.api.url + "/agent/v1/session",
                compact(
                    {
                        "host_id": self.id,
                        "producer": "bee" if signal == "traces" else "infra",
                    }
                ),
            )
        )
        self.send(self.gateway + "/v1/" + signal, body, session["token"])


def verify(c):
    p = json.loads((c.state / "credentials.json").read_text())
    api = public_api(c, p)
    tenant = api.call("/api/me")["tenant_id"]
    assert tenant == json.loads((c.state / "tenant.json").read_text())["id"]
    host = Host(c, api)
    marker = "obstack-" + uuid.uuid4().hex
    trace = os.urandom(16)
    receipt = {
        "marker": marker,
        "trace_id": trace.hex(),
        "created_at": datetime.now(UTC).isoformat(),
        "host_id": host.id,
        "tenant": tenant,
    }
    now = datetime.now(UTC)
    for signal in ["traces", "metrics", "logs"]:
        host.upload(signal, signal_body(signal, marker, trace))
        print("Signed upload acknowledged:", signal, flush=True)

    def query(signal, expr):
        op = api.call(
            "/api/query/" + signal,
            {
                "query": expr,
                "from": (now - timedelta(minutes=2)).isoformat(),
                "to": datetime.now(UTC).isoformat(),
                "step_secs": 1,
            },
        )

        def completed():
            s = api.call(op["status_url"])
            if s["status"] in ["queued", "running"]:
                return None
            if s["status"] != "succeeded":
                raise RuntimeError(f"{signal} query {s['status']}: {s.get('error')}")
            return api.call(s["result_url"])

        return wait_for(signal + " query", completed, 90)

    for signal, expr, value in [
        ("traces", '{ resource.service.name = "obstack-install-canary" }', trace.hex()),
        ("metrics", 'obstack_install_probe{marker="' + marker + '"}', marker),
        ("logs", '{service_name="obstack-install-canary"}', marker),
    ]:
        wait_for(
            signal + " readback",
            lambda value=value, signal=signal, expr=expr: (
                value in json.dumps(query(signal, expr))
            ),
            120,
        )
        print("Eagle readback verified:", signal, flush=True)
    scripts = api.call("/api/scripts")
    probe = next(x for x in scripts if x["slug"] == "ingest-acceptance")

    def successful():
        runs = api.call("/api/script-runs?script_id=" + probe["id"])
        matches = [r for r in runs if marker in json.dumps(r["trigger"])]
        if len(matches) > 1:
            raise RuntimeError("Probe produced duplicate runs")
        if matches and matches[0]["status"] in ("failed", "uncertain", "cancelled"):
            raise RuntimeError("Probe run failed: " + matches[0]["id"])
        return matches[0] if matches and matches[0]["status"] == "succeeded" else None

    run = wait_for("marked function run", successful, 120)
    receipt["run_id"] = run["id"]
    sre = API(api.url + "/sre-api", api.tls)
    sre.headers["Authorization"] = (
        "Bearer " + api.call("/api/sre/session", {})["access_token"]
    )

    def incident():
        rows = sre.call("/v1/incidents?limit=100")["items"]
        return next((row for row in rows if marker in row["title"]), None)

    receipt["incident_id"] = wait_for("marked SRE incident", incident, 210)["id"]
    save(c.state / "verification.json", receipt)
    print(json.dumps(receipt, indent=2))


def verify_restored(c, p):
    from datetime import datetime, timedelta

    old = json.loads((c.state / "verification.json").read_text())
    user = json.loads((c.state / "tenant.json").read_text())["email"]
    with c.forward("svc/eagle-server", 8080) as address:
        api = API("http://" + address)
        api.headers["Authorization"] = (
            "Bearer "
            + api.call("/api/auth/login", {"email": user, "password": p["admin"]})[
                "access_token"
            ]
        )
        assert api.call("/api/me")["tenant_id"] == old["tenant"]
        result = api.call("/api/script-runs/" + old["run_id"])
        assert result["status"] == "succeeded"
        now = (
            datetime.fromisoformat(old["created_at"])
            if "created_at" in old
            else datetime.fromtimestamp(
                (c.state / "verification.json").stat().st_mtime, UTC
            )
        )
        queued = api.call(
            "/api/query/traces",
            {
                "query": '{ resource.service.name = "obstack-install-canary" }',
                "from": (now - timedelta(hours=2)).isoformat(),
                "to": (now + timedelta(minutes=2)).isoformat(),
            },
        )

        def traces():
            status = api.call(queued["status_url"])
            if status["status"] in ["queued", "running"]:
                return None
            if status["status"] != "succeeded":
                raise ValueError("Restored trace query failed")
            return api.call(status["result_url"])

        result = wait_for("restored trace", traces)
        assert any(t["trace_id"] == old["trace_id"] for t in result["traces"])
        session = api.call("/api/sre/session", {})["access_token"]
    with c.forward("svc/eaglesre", 8090) as address:
        sre = API("http://" + address)
        sre.headers["Authorization"] = "Bearer " + session
        incident = sre.call("/v1/incidents/" + old["incident_id"])
        assert old["marker"] in json.dumps(incident)
    print("Restored tenant, function run, trace and incident verified:", old["marker"])
