"""Provision workstation-only DNS and a separate Firefox trust profile for this install."""

import argparse
import os
import subprocess
from types import SimpleNamespace

from obstackctl.cluster import Cluster
from obstackctl.foundation import certificates
from obstackctl.settings import load_config

parser = argparse.ArgumentParser()
parser.add_argument("config")
args = parser.parse_args()
s = {"port": 8843, "cluster_uid": None, **load_config(args.config)}
c = Cluster(SimpleNamespace(**s))
os.umask(0o077)
c.initialize()
certificates(c.state, c.domain)
hosts = [c.domain, "git." + c.domain, "ingest." + c.domain]
import socket

missing = []
for host in hosts:
    try:
        address = socket.gethostbyname(host)
    except socket.gaierror:
        missing.append(host)
        continue
    if address != "127.0.0.1":
        raise ValueError(f"{host} already resolves to {address}")
if missing:
    subprocess.run(
        ["sudo", "tee", "-a", "/etc/hosts"],
        input="127.0.0.1 " + " ".join(missing) + " # " + c.ns + " local trial\n",
        text=True,
        stdout=subprocess.DEVNULL,
        check=True,
    )
d = c.state / "browser"
d.mkdir(exist_ok=True, mode=0o700)
if not (d / "cert9.db").exists():
    subprocess.run(["certutil", "-N", "-d", f"sql:{d}", "--empty-password"], check=True)
if subprocess.run(
    ["certutil", "-L", "-d", f"sql:{d}", "-n", "Obstack test CA"],
    stdout=subprocess.DEVNULL,
    stderr=subprocess.DEVNULL,
    check=False,
).returncode:
    subprocess.run(
        [
            "certutil",
            "-A",
            "-d",
            f"sql:{d}",
            "-n",
            "Obstack test CA",
            "-t",
            "CT,,",
            "-i",
            c.state / "ca.crt",
        ],
        check=True,
    )
subprocess.run(
    [
        "openssl",
        "pkcs12",
        "-export",
        "-in",
        c.state / "workstation.crt",
        "-inkey",
        c.state / "workstation.key",
        "-out",
        c.state / "workstation.p12",
        "-passout",
        "pass:",
    ],
    check=True,
)
subprocess.run(
    [
        "pk12util",
        "-i",
        c.state / "workstation.p12",
        "-d",
        f"sql:{d}",
        "-W",
        "",
        "-K",
        "",
    ],
    check=True,
)
(d / "user.js").write_text(
    'user_pref("security.default_personal_cert", "Select Automatically");\n'
)
print(f"Local Firefox profile: {d}")
