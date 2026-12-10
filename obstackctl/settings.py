"""Non-secret installer inputs. Providers hand credentials to the CLI by reference."""

import json
from pathlib import Path
import tomllib
from urllib.parse import urlparse


def load_config(path):
    if not path:
        return {}
    with Path(path).open("rb") as f:
        config = tomllib.load(f)
    allowed = {
        "mode",
        "issuer",
        "context",
        "cluster_uid",
        "domain",
        "port",
        "namespace",
        "email",
        "external",
    }
    unknown = set(config) - allowed
    if unknown:
        raise ValueError(f"Unknown settings: {sorted(unknown)}")
    ext = config.get("external", {})
    if set(ext) - {"postgresql"}:
        raise ValueError("Unknown external dependency")
    if "postgresql" in ext:
        ref = Path(ext["postgresql"]["credentials_file"]).expanduser()
        if not ref.is_absolute():
            ref = Path(path).resolve().parent / ref
        if not ref.is_file() or ref.stat().st_mode & 0o077:
            raise ValueError("PostgreSQL connection file must be private")
        urls = json.loads(ref.read_text())
        if set(urls) != {"auth", "eagle", "scripts", "sre"} or any(
            urlparse(v).scheme not in {"postgres", "postgresql"} for v in urls.values()
        ):
            raise ValueError("Expected auth, eagle, scripts and sre PostgreSQL URLs")
        config["external"] = {"postgresql": urls}
    return config
