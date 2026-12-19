"""Populate a fresh Forgejo and bind per-repository identities through Eagle."""

import base64
import hashlib
import io
import json
import os
import secrets
import shutil
import ssl
import subprocess
import tarfile
import tempfile
from pathlib import Path
from urllib.request import Request, urlopen

from .bootstrap import API, wait_for
from .cluster import ASSETS, run, save
from .foundation import app_secret


def basic(user, password):
    return "Basic " + base64.b64encode(f"{user}:{password}".encode()).decode()


def forge_access(c, p):
    rows = run(
        [
            *c.kn,
            "exec",
            "forgejo-0",
            "--",
            "su-exec",
            "git",
            "forgejo",
            "--config",
            "/data/gitea/conf/app.ini",
            "admin",
            "user",
            "list",
        ]
    )
    if not any(
        len(r.split()) > 1 and r.split()[1] == "obstack" for r in rows.splitlines()
    ):
        cmd = 'read -r pass; exec su-exec git forgejo --config /data/gitea/conf/app.ini admin user create --username obstack --email operator@localhost.test --password "$pass" --admin --must-change-password=false'
        run(
            [*c.kn, "exec", "-i", "forgejo-0", "--", "sh", "-c", cmd],
            p["git-admin"] + "\n",
        )


def forge_token(c, api, user, access):
    path = c.state / (user + "-git.json")
    if path.exists():
        return json.loads(path.read_text())
    body = {"name": "obstack-installer", "scopes": [access]}
    if any(t["name"] == body["name"] for t in api.call("/users/" + user + "/tokens")):
        raise RuntimeError(f"Inspect existing Forgejo token for {user}")
    token = api.call("/users/" + user + "/tokens", body)["sha1"]
    save(path, token)
    return token


def seed(c, api, base_url, p, name, src):
    description = "Obstack installation " + c.uid + "/" + c.ns
    repo = next((x for x in api.call("/user/repos") if x["name"] == name), None)
    if repo is None:
        repo = api.call(
            "/user/repos",
            {
                "name": name,
                "private": True,
                "description": description,
                "default_branch": "main",
                "auto_init": False,
            },
        )
    if repo["description"] != description or not repo["private"]:
        raise RuntimeError(f"Repository conflict: {name}")
    if not repo["empty"]:
        return
    with tempfile.TemporaryDirectory() as work:
        shutil.copytree(src, work, dirs_exist_ok=True)
        env = dict(
            os.environ,
            GIT_CONFIG_COUNT="1",
            GIT_CONFIG_KEY_0="http.extraHeader",
            GIT_CONFIG_VALUE_0="Authorization: " + basic("obstack", p["git-admin"]),
            GIT_SSL_CAINFO=str(c.state / "ca.crt"),
            GIT_TERMINAL_PROMPT="0",
        )

        def git(*args):
            subprocess.run(
                ["git", "-C", work, *args],
                env=env,
                stdout=subprocess.DEVNULL,
                check=True,
            )

        git("init", "-q", "-b", "main")
        git("add", ".")
        git(
            "-c",
            "user.name=Obstack installer",
            "-c",
            "user.email=installer@localhost.test",
            "commit",
            "-qm",
            "Seed installation blueprint",
        )
        git("push", "--quiet", base_url + "/obstack/" + name + ".git", "main")


def collaborator(c, admin, name, repo, mode):
    path = c.state / (name + "-password.json")
    if not path.exists():
        save(path, secrets.token_urlsafe(32))
    password = json.loads(path.read_text())
    try:
        admin.call("/users/" + name)
    except RuntimeError as err:
        if getattr(err.__cause__, "code", None) != 404:
            raise
        admin.call(
            "/admin/users",
            {
                "username": name,
                "password": password,
                "email": name + "@localhost.test",
                "must_change_password": False,
                "send_notify": False,
            },
        )
    admin.call(
        f"/repos/obstack/{repo}/collaborators/{name}", {"permission": mode}, "PUT"
    )
    own = API(admin.url, admin.tls)
    own.headers["Authorization"] = basic(name, password)
    return forge_token(c, own, name, mode + ":repository")


def public_api(c, p):
    tls = ssl.create_default_context(cafile="/etc/ssl/certs/ca-certificates.crt")
    tls.load_verify_locations(cafile=c.state / "ca.crt")
    tls.load_cert_chain(c.state / "workstation.crt", c.state / "workstation.key")
    api = API(f"https://{c.domain}:{c.port}", tls)
    email = json.loads((c.state / "tenant.json").read_text())["email"]

    def login():
        try:
            return api.call(
                "/api/auth/login", {"email": email, "password": p["admin"]}
            )["access_token"]
        except RuntimeError as err:
            # Traefik can accept a new route before all backend endpoints are ready.
            if getattr(err.__cause__, "code", None) in (404, 502, 503, 504):
                return None
            raise

    api.headers["Authorization"] = "Bearer " + wait_for(
        "console login through ingress", login, 180
    )
    return api


def provision_repos(c, p, extra):
    forge_access(c, p)
    tls = ssl.create_default_context(cafile=c.state / "ca.crt")
    with (
        c.forward("pod/forgejo-0", 3000) as address,
        tempfile.TemporaryDirectory() as tmp,
    ):
        base_url = "https://" + address
        admin = API(base_url + "/api/v1", tls)
        admin.headers["Authorization"] = basic("obstack", p["git-admin"])
        managed = forge_token(c, admin, "obstack", "all")
        with c.forward("pod/vault-0", 8200) as vault:
            v = API("https://" + vault, tls)
            v.headers["X-Vault-Token"] = json.loads(
                (c.state / "openbao-recovery.json").read_text()
            )["root_token"]
            path = "/v1/obstack-auth/data/managed-git/config"
            managed_doc = {
                "provider": "forgejo",
                "url": f"https://git.{c.domain}:{c.port}/",
                "token": managed,
            }
            try:
                current = v.call(path)["data"]["data"]
            except RuntimeError as e:
                if getattr(e.__cause__, "code", None) != 404:
                    raise
                v.call(path, {"options": {"cas": 0}, "data": managed_doc})
            else:
                if current != managed_doc:
                    raise ValueError("Managed Git configuration differs")
        sources = (ASSETS / "presets/sources.tar").read_bytes()
        with tarfile.open(fileobj=io.BytesIO(sources)) as archive:
            archive.extractall(tmp, filter="data")
        tokens = {}
        for name in ["pipeline", "functions", "presets"]:
            src = Path(tmp) if name == "presets" else ASSETS / "blueprints" / name
            seed(c, admin, base_url, p, name, src)
            user = "eagle-" + name
            tokens[name] = (user, collaborator(c, admin, user, name, "write"))
        user = "pipeline-reader"
        extra["pipeline-git-user"] = user
        extra["pipeline-git-password"] = collaborator(
            c, admin, user, "pipeline", "read"
        )
        save(c.state / "bindings.json", extra)
        app_secret(c, p, extra)
        return tokens


def reconcile(c, p, extra, tenant):
    api = public_api(c, p)
    tokens = provision_repos(c, p, extra)
    ids = {}
    for name, (user, token) in tokens.items():
        url = f"https://git.{c.domain}:{c.port}/obstack/{name}.git"
        repo = next((r for r in api.call("/api/script-repos") if r["url"] == url), None)
        path = "/api/script-repos"
        if repo is None:
            repo = api.call(
                path,
                {
                    "name": name,
                    "url": url,
                    "provider": "forgejo",
                    "edit_branch": "main",
                    "scope": "tenant",
                },
            )
        ids[name] = repo["id"]
        path += "/" + repo["id"]
        if not api.call(path + "/credential").get("configured"):
            api.call(path + "/credential", {"username": user, "token": token}, "PUT")
        api.call(path + "/sync", {})

        def synced(path=path, name=name):
            current = api.call(path)
            if current.get("sync_error") and not current.get("sync_requested_at"):
                raise RuntimeError(
                    "Repository sync failed for " + name + ": " + current["sync_error"]
                )
            return current.get("last_synced_at") and not current.get(
                "sync_requested_at"
            )

        wait_for(name + " sync", synced)
    if not any(x["name"] == "main" for x in api.call("/api/ingest-pipelines")):
        api.headers["Idempotency-Key"] = "obstack-register-main-" + tenant
        api.call(
            "/api/ingest-pipelines",
            {
                "name": "main",
                "repo_id": ids["pipeline"],
                "branch": "main",
                "path": "pipelines/main",
                "tenants": [
                    {
                        "tenant_id": tenant,
                        "condition": "true",
                        "replay_profile": "greptime_otlp",
                    }
                ],
            },
        )
        del api.headers["Idempotency-Key"]
    c.apply_phase(3)
    c.wait("statefulset/eagle-pipeline")
    presets = [s for s in api.call("/api/scripts") if s["repo_id"] == ids["presets"]]
    for script in presets:
        if not script["is_preset"]:
            api.call(
                "/api/scripts/" + script["id"],
                {
                    "name": script["name"],
                    "description": script["description"],
                    "scope": "tenant",
                    "is_preset": True,
                    "preset_name": script["slug"],
                },
            )
    builds = [
        api.call("/api/scripts/" + script["id"] + "/versions") for script in presets
    ]
    if len(builds) != len(
        json.loads((ASSETS / "presets/index.json").read_text())["presets"]
    ):
        raise ValueError("Incomplete preset source checkout")
    if all(v and v[0]["build_status"] == "succeeded" for v in builds):
        print("Existing immutable preset builds verified", flush=True)
    else:
        data = (ASSETS / "presets/prebuilt.tar.zst").read_bytes()
        req = Request(
            api.url + "/api/script-repos/" + ids["presets"] + "/prebuilt-packs",
            data=data,
            headers={
                **api.headers,
                "Content-Type": "application/octet-stream",
                "Idempotency-Key": "preset-" + hashlib.sha256(data).hexdigest(),
            },
        )
        with urlopen(req, context=api.tls, timeout=60) as response:
            op = json.load(response)

        def finished():
            opstate = api.call(op["status_url"])
            if opstate["status"] in ["failed", "uncertain"]:
                raise RuntimeError("Preset import " + opstate["status"])
            return opstate["status"] == "succeeded"

        wait_for("prebuilt import", finished)
    c.apply_phase(4)
    for resource in [
        "deployment/eagle-builder",
        "deployment/eagle-server",
        "deployment/obstack-auth",
        "deployment/eagle-piper",
        "deployment/eagle-frontend",
        "deployment/eagle-functions",
        "deployment/eaglesre",
        "deployment/eagle-ingest-gateway",
        "statefulset/eagle-pipeline",
    ]:
        c.wait(resource)
    from .detectors import publish

    publish(c, api, ids["functions"])
    from .security import publish as publish_security

    publish_security(api, tenant)
    from .dashboards import publish as publish_dashboards

    publish_dashboards(api)
