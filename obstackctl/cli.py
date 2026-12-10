import argparse
import json
import os
import re
from .cluster import Cluster, run
from .foundation import provision, app_secret


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("command",choices=["plan","install","status","verify"])
    parser.add_argument("--config")
    parser.add_argument("--context")
    parser.add_argument("--namespace",default="obstack-test")
    parser.add_argument("--domain",default="obstack.test")
    parser.add_argument("--port",default=8843,type=int)
    parser.add_argument("--cluster-uid")
    parser.add_argument("--email",default="admin@obstack.test")
    parser.add_argument("--through",choices=["foundation","identity","apps","pipeline"], default="pipeline")
    from .settings import load_config
    partial,_=parser.parse_known_args()
    settings=load_config(partial.config)
    parser.set_defaults(**settings)
    args = parser.parse_args()
    if not args.context: parser.error("Choose --context or configure context in TOML")
    if not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]*[a-z0-9])?",args.namespace) or not re.fullmatch(r"(?:[a-z0-9]+(?:-[a-z0-9]+)*\.)+[a-z0-9]+",args.domain) or not 1<=args.port<=65535:
        parser.error("Invalid namespace, domain, or port")
    os.umask(0o077)
    c = Cluster(args)
    if args.command=="plan":
        print(f"Cluster {c.uid}, context {c.context}, namespace {c.ns}, https://{c.domain}:{c.port}")
        print(run([*c.k,"get","nodes,storageclass,ingressclass"]))
        return
    if args.command=="status":
        print(run([*c.kn,"get","deploy,sts,job,pvc"]))
        return
    if args.command=="verify":
        from .verify import verify
        return verify(c)
    c.initialize()
    import fcntl
    with (c.state/"installer.lock").open("a") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX | fcntl.LOCK_NB)
        p = provision(c)
        extra_path = c.state/"bindings.json"
        extra = json.loads(extra_path.read_text()) if extra_path.exists() else {}
        app_secret(c,p,extra)
        c.apply_phase(0)
        if args.through=="foundation":
            return
        from .bootstrap import install
        install(c,p,extra,args)

if __name__=="__main__":
    main()
