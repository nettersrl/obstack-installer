"""Fresh installation using the same Auth and Eagle HTTP surfaces as operators."""

import base64
import json
import ssl
import subprocess
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from .cluster import ASSETS, run, save
from .foundation import app_secret


# The chart maps this namespace to the obstack_security database.
SECURITY_NAMESPACE = "security"


class API:
    def __init__(self, url, tls=None):
        self.url = url
        self.tls = tls
        self.headers = {}

    def call(self, path, data=None, method=None):
        req = Request(
            self.url + path,
            data=None if data is None else json.dumps(data).encode(),
            method=method,
            headers={**self.headers, "Content-Type": "application/json"},
        )
        try:
            with urlopen(req, context=self.tls, timeout=20) as res:
                body = res.read()
        except HTTPError as exc:
            # URLs and status are sufficient for troubleshooting. Bodies can contain credentials.
            raise RuntimeError(
                f"{req.get_method()} {path} returned {exc.code}"
            ) from exc
        return json.loads(body) if body else None


def wait_for(label, fn, seconds=180):
    stop = time.monotonic() + seconds
    while time.monotonic() < stop:
        try:
            value = fn()
            if value:
                return value
        except (URLError, ConnectionError, TimeoutError):
            pass
        time.sleep(2)
    raise RuntimeError(f"Timed out waiting for {label}")


def vault_setup(c, p, extra, email):
    tls = ssl.create_default_context(cafile=c.state / "ca.crt")

    def vault_running():
        pod = c.get("pod", "vault-0")
        return pod and pod["status"]["phase"] == "Running"

    wait_for("OpenBao pod", vault_running, 300)

    def responding():
        test = subprocess.run(
            [*c.kn, "exec", "vault-0", "--", "bao", "status", "-format=json"],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        if test.returncode in (0, 2):
            try:
                return isinstance(json.loads(test.stdout)["sealed"], bool)
            except (ValueError, KeyError):
                return False
        return False

    wait_for("OpenBao TLS listener", responding)
    with c.forward("pod/vault-0", 8200) as address:
        v = API("https://" + address, tls)
        wait_for("OpenBao API", lambda: v.call("/v1/sys/init"))
        recovery = c.state / "openbao-recovery.json"
        if not v.call("/v1/sys/init")["initialized"]:
            if recovery.exists():
                raise RuntimeError(
                    "Stored recovery material does not match an empty vault"
                )
            save(
                recovery,
                v.call(
                    "/v1/sys/init", {"secret_shares": 3, "secret_threshold": 2}, "PUT"
                ),
            )
        if not recovery.exists():
            raise RuntimeError(
                "Vault already initialized; restore its operator recovery material"
            )
        keys = json.loads(recovery.read_text())
        if v.call("/v1/sys/seal-status")["sealed"]:
            for share in keys["keys_base64"][:2]:
                v.call("/v1/sys/unseal", {"key": share}, "PUT")
        wait_for("OpenBao leadership", lambda: v.call("/v1/sys/leader")["is_self"])
        v.headers["X-Vault-Token"] = keys["root_token"]
        mounts = v.call("/v1/sys/mounts")
        for mount in ["obstack-auth", "eagle"]:
            if mount + "/" not in mounts:
                v.call(
                    "/v1/sys/mounts/" + mount,
                    {"type": "kv", "options": {"version": "2"}},
                )
        methods = v.call("/v1/sys/auth")
        for method in ["kubernetes", "approle"]:
            if method + "/" not in methods:
                v.call("/v1/sys/auth/" + method, {"type": method})
        v.call(
            "/v1/auth/kubernetes/config",
            {"kubernetes_host": "https://kubernetes.default.svc"},
        )
        for name, file in [
            ("obstack-auth", "auth-policy.hcl"),
            ("eagle-api", "eagle-policy.hcl"),
        ]:
            v.call(
                "/v1/sys/policies/acl/" + name,
                {"policy": (ASSETS / "policies" / file).read_text()},
                "PUT",
            )
        v.call(
            "/v1/auth/kubernetes/role/obstack-auth",
            {
                "bound_service_account_names": ["obstack-auth"],
                "bound_service_account_namespaces": [c.ns],
                "audience": "vault",
                "token_policies": ["obstack-auth"],
                "token_ttl": "1h",
                "token_max_ttl": "4h",
            },
        )
        v.call(
            "/v1/auth/approle/role/eagle-api",
            {"token_policies": ["eagle-api"], "token_ttl": "1h", "token_max_ttl": "4h"},
        )
        if "vault-secret-id" not in extra:
            extra.update(
                {
                    "vault-role-id": v.call("/v1/auth/approle/role/eagle-api/role-id")[
                        "data"
                    ]["role_id"],
                    "vault-secret-id": v.call(
                        "/v1/auth/approle/role/eagle-api/secret-id", {}
                    )["data"]["secret_id"],
                }
            )
            save(c.state / "bindings.json", extra)

        def seed(path, values):
            try:
                current = v.call(path)["data"]["data"]
            except RuntimeError as err:
                if getattr(err.__cause__, "code", None) != 404:
                    raise
                v.call(path, {"options": {"cas": 0}, "data": values})
            else:
                if any(current.get(k) != val for k, val in values.items()):
                    raise RuntimeError(f"Existing Vault binding differs at {path}")

        seed("/v1/obstack-auth/data/services", p["services"])
        if not (c.state / "tenant.json").exists():
            seed(
                "/v1/obstack-auth/data/bootstrap",
                {"email": email, "password": p["admin"], "namespaces": ["default"]},
            )
        app_secret(c, p, extra)
        c.apply_phase(1)
        c.wait("deployment/obstack-auth")
        with c.forward("svc/obstack-auth", 8082) as address:
            a = API("http://" + address)
            token = a.call("/api/auth/login", {"email": email, "password": p["admin"]})[
                "access_token"
            ]
            a.headers["Authorization"] = "Bearer " + token
            tenant = a.call("/api/me")["tenant_id"]
            security_namespace(a, tenant)
            for name, scopes in [
                (
                    "connection",
                    [
                        "metrics.read",
                        "logs.read",
                        "traces.read",
                        "sql.read",
                        "audit.read",
                        "telemetry.write",
                        "sre.monitoring.write",
                    ],
                ),
                ("pipeline", ["telemetry.write"]),
                (
                    "security",
                    ["security.read", "logs.read", "metrics.read", "telemetry.write"],
                ),
            ]:
                receipt = c.state / (name + "-key.json")
                if not receipt.exists():
                    title = "Installer " + name
                    roles = a.call("/api/admin/roles")
                    role = next((x for x in roles if x["name"] == title), None)
                    if role is None:
                        role = a.call(
                            "/api/admin/roles", {"name": title, "permissions": scopes}
                        )
                    accounts = a.call("/api/admin/service-accounts")
                    acct = next((x for x in accounts if x["name"] == title), None)
                    if acct is None:
                        acct = a.call(
                            "/api/admin/service-accounts",
                            {"name": title, "role_ids": [role["id"]]},
                        )
                    if any(
                        k.get("name") == title and k.get("owner_id") == acct["id"]
                        for k in a.call("/api/admin/api-keys")
                    ):
                        raise RuntimeError(
                            f"Inspect existing {title} key before reissuing"
                        )
                    key = a.call(
                        "/api/admin/api-keys",
                        {
                            "name": title,
                            "owner_id": acct["id"],
                            "scopes": scopes,
                            "audiences": ["piper"],
                            "expires_in_days": 90,
                        },
                    )
                    save(receipt, {"tenant": tenant, "credential": key["credential"]})
                binding = json.loads(receipt.read_text())
                if binding["tenant"] != tenant:
                    raise ValueError("Stored key belongs to a different tenant")
                if name in ("connection", "security"):
                    seed(
                        "/v1/eagle/data/telemetry/"
                        + tenant
                        + ("/piper" if name == "connection" else "/piper-security"),
                        {"credential": binding["credential"]},
                    )
                else:
                    extra["piper-write-header"] = "Bearer " + binding["credential"]
            save(c.state / "bindings.json", extra)
            save(c.state / "tenant.json", {"id": tenant, "email": email})
            v.call("/v1/obstack-auth/data/bootstrap", method="DELETE")
    return tenant


def security_namespace(a, tenant):
    """Name the tenant's security partition. Auth lists it only with security.read."""
    current = next(t for t in a.call("/api/admin/tenants") if t["id"] == tenant)
    if current.get("security_namespace") == SECURITY_NAMESPACE:
        return
    if current.get("security_namespace"):
        raise RuntimeError("Tenant already has a different security namespace")
    a.call(
        "/api/admin/tenants/" + tenant,
        {
            "name": current["name"],
            "namespaces": current["namespaces"],
            "suspended": current["suspended_at"] is not None,
            "security_namespace": SECURITY_NAMESPACE,
        },
        "PUT",
    )


def schema(c, p):
    c.wait("statefulset/greptime")
    with c.forward("pod/greptime-0", 4000) as host:
        auth = base64.b64encode(("writer:" + p["writer"]).encode()).decode()
        for db, sql in [
            ("public", "CREATE DATABASE IF NOT EXISTS obstack_history"),
            (
                "public",
                # Thirteen months: a yearly review still finds the previous year.
                "CREATE DATABASE IF NOT EXISTS obstack_security WITH (ttl = '400d')",
            ),
            ("obstack_history", (ASSETS / "schema/audit_events.sql").read_text()),
            ("public", (ASSETS / "schema/slo_evaluations.sql").read_text()),
        ]:
            req = Request(
                "http://" + host + "/v1/sql",
                data=urlencode({"db": db, "sql": sql}).encode(),
                headers={"Authorization": "Basic " + auth},
            )
            with urlopen(req, timeout=30) as res:
                result = json.load(res)
                if result.get("code") not in [0, None] or "error" in result:
                    raise RuntimeError(
                        "Greptime schema initialization failed: "
                        + str(result.get("error", "unknown"))[:150]
                    )


def install(c, p, extra, args):
    c.values["gitServiceIP"] = c.get("svc", "forgejo")["spec"]["clusterIP"]
    tenant = vault_setup(c, p, extra, args.email)
    c.values["tenant"] = tenant
    if args.through == "identity":
        return
    from .gateway import configure

    configure(c, p)
    schema(c, p)
    app_secret(c, p, extra)
    c.apply_phase(2)
    for service in ["eagle-piper", "eagle-server", "eagle-frontend", "eaglesre"]:
        c.wait("deployment/" + service)
    if c.values.get("mode") == "public" and c.values.get("expose", True):
        run(
            [
                *c.kn,
                "wait",
                "--for=condition=Ready",
                "certificate/obstack-public",
                "--timeout=10m",
            ]
        )
    if args.through == "apps":
        return
    if (c.state / "restore.json").exists():
        # Verify through namespace-scoped port forwards. The public origin is
        # still routed to the original installation until an operator cuts over.
        c.apply_phase(4)
        for obj in [
            "sts/eagle-pipeline",
            "deploy/eagle-builder",
            "deploy/eagle-ingest-gateway",
        ]:
            c.wait(obj)
        from .verify import verify_restored

        verify_restored(c, p)
        return
    from .catalog import reconcile

    reconcile(c, p, extra, tenant)
