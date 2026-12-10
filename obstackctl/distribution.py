"""Resolve a complete local or publisher-signed release before touching Kubernetes."""

import hashlib
import json
import re
import ssl
import subprocess
from pathlib import Path
from urllib.request import HTTPRedirectHandler, HTTPSHandler, Request, build_opener

from .cluster import ASSETS, save

COMPONENTS = {
    "bee",
    "api",
    "ui",
    "auth",
    "piper",
    "sre",
    "builder",
    "runtime",
    "gateway",
    "publisher",
    "triggers",
}


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *_args):
        return None


def read_release(path, mode):
    path = Path(path or ASSETS / "public-release.json")
    if mode == "public":
        subprocess.run(
            [
                "cosign",
                "verify-blob",
                "--key",
                ASSETS / "publisher.pub",
                "--insecure-ignore-tlog=true",
                "--signature",
                str(path) + ".sig",
                path,
            ],
            check=True,
        )
    data = json.loads(path.read_text())
    if (
        data["mode"] != mode
        or data["platform"] != "linux/amd64"
        or set(data["images"]) != COMPONENTS
    ):
        raise ValueError("Incomplete release or wrong platform or deployment mode")
    pattern = (
        r"docker\.io/[a-z0-9][a-z0-9_-]+/[a-z0-9-]+@sha256:[a-f0-9]{64}"
        if mode == "public"
        else r"localhost/obstack-dev/[a-z0-9-]+:local-[a-f0-9]{12}-[a-f0-9]{10}"
    )
    for image in data["images"].values():
        if not re.fullmatch(pattern, image):
            raise ValueError(f"Unexpected {mode} image reference: {image}")
        if mode == "public":
            subprocess.run(
                [
                    "cosign",
                    "verify",
                    "--key",
                    ASSETS / "publisher.pub",
                    "--insecure-ignore-tlog=true",
                    image,
                ],
                check=True,
                stdout=subprocess.DEVNULL,
            )
    return data["images"]


def license_setup(c, key_path):
    uid = c.get("namespace", c.ns)["metadata"]["uid"]
    installation = hashlib.sha256(f"obstack-eagle:{c.uid}:{uid}".encode()).hexdigest()
    c.values["licenseInstallation"] = installation
    token_file = c.state / "eagle-license.json"
    if token_file.exists():
        session = json.loads(token_file.read_text())
        if session["installation_id"] != installation:
            raise ValueError("Activate a new Eagle license for this namespace")
    else:
        if (
            not key_path
            or not Path(key_path).is_file()
            or Path(key_path).stat().st_mode & 0o077
        ):
            raise ValueError(
                "Public mode requires a private --license-key-file for first activation"
            )
        req = Request(
            "https://licman-saas.netter.io/api/v1/installations/activate",
            data=json.dumps(
                {
                    "product": "obstack-eagle",
                    "installation_id": installation,
                    "name": c.ns,
                }
            ).encode(),
            headers={
                "Authorization": "Bearer " + Path(key_path).read_text().strip(),
                "Content-Type": "application/json",
            },
        )
        tls = ssl.create_default_context(cafile="/etc/ssl/certs/ca-certificates.crt")
        with build_opener(NoRedirect(), HTTPSHandler(context=tls)).open(
            req, timeout=20
        ) as res:
            token = json.loads(res.read(16385))["installation_token"]
        if not isinstance(token, str) or not token or len(token) > 8192:
            raise ValueError("Malformed activation response")
        session = {"installation_id": installation, "token": token}
        save(token_file, session)
    c.secret("eagle-license", {"installation-token": session["token"]})
