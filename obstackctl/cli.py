import argparse
import json
import os
import re

from .cluster import Cluster, run
from .foundation import app_secret, provision


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "command", choices=["plan", "install", "status", "verify", "backup", "restore"]
    )
    parser.add_argument("--mode", choices=["local", "public"], default="public")
    parser.add_argument("--issuer")
    parser.add_argument("--release")
    parser.add_argument("--license-key-file")
    parser.add_argument("--config")
    parser.add_argument("--archive")
    parser.add_argument("--key-file")
    parser.add_argument("--context")
    parser.add_argument("--namespace", default="obstack-test")
    parser.add_argument("--domain", default="obstack.test")
    parser.add_argument("--port", default=8843, type=int)
    parser.add_argument("--cluster-uid")
    parser.add_argument("--email", default="admin@obstack.test")
    parser.add_argument(
        "--through",
        choices=["foundation", "identity", "apps", "pipeline"],
        default="pipeline",
    )
    from .settings import load_config

    partial, _ = parser.parse_known_args()
    settings = load_config(partial.config)
    parser.set_defaults(**settings)
    args = parser.parse_args()
    if not args.context:
        parser.error("Choose --context or configure context in TOML")
    if (
        not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]*[a-z0-9])?", args.namespace)
        or not re.fullmatch(r"(?:[a-z0-9]+(?:-[a-z0-9]+)*\.)+[a-z0-9]+", args.domain)
        or not 1 <= args.port <= 65535
    ):
        parser.error("Invalid namespace, domain, or port")
    os.umask(0o077)
    c = Cluster(args)
    if args.command in ("plan", "install", "restore"):
        c.preflight()
    if args.command == "plan":
        print(
            f"Cluster {c.uid}, context {c.context}, namespace {c.ns}, https://{c.domain}:{c.port}"
        )
        print(run([*c.k, "get", "nodes,storageclass,ingressclass"]))
        return
    if args.command == "status":
        print(run([*c.kn, "get", "deploy,sts,job,pvc"]))
        return
    if args.command == "verify":
        from .verify import verify

        if (c.state / "restore.json").exists():
            from .verify import verify_restored

            return verify_restored(
                c, json.loads((c.state / "credentials.json").read_text())
            )
        return verify(c)
    if args.command == "backup":
        from .recovery import backup

        if not args.archive:
            parser.error("backup requires --archive")
        return backup(c, args.archive)
    from .distribution import license_setup, read_release

    images = read_release(args.release, args.mode)
    c.values.update(images=images, mode=args.mode)
    if args.mode == "public":
        if not args.issuer or not c.get("clusterissuer", args.issuer):
            parser.error(
                "Public ingress requires a configured cert-manager ClusterIssuer (--issuer)"
            )
        c.values["issuer"] = args.issuer
    if args.command == "restore":
        from .recovery import restore

        if not args.archive or not args.key_file:
            parser.error("restore requires --archive and --key-file")
        restore(c, args.archive, args.key_file)
    c.initialize()
    if (c.state / "restore.json").exists():
        c.values["expose"] = False
    import fcntl

    with (c.state / "installer.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        mode_file = c.state / "mode.json"
        if mode_file.exists() and json.loads(mode_file.read_text()) != args.mode:
            raise ValueError("Use a fresh namespace when changing deployment mode")
        from .cluster import save

        save(mode_file, args.mode)
        if args.mode == "public":
            license_setup(c, args.license_key_file)
        p = provision(c)
        extra_path = c.state / "bindings.json"
        extra = json.loads(extra_path.read_text()) if extra_path.exists() else {}
        app_secret(c, p, extra)
        c.apply_phase(0)
        if args.through == "foundation":
            return
        from .bootstrap import install

        install(c, p, extra, args)


if __name__ == "__main__":
    main()
