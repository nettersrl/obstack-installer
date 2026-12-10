import json
import secrets
import ssl
import subprocess
from pathlib import Path

from .cluster import save


def certificates(state, domain):
    ca = state / "ca"

    def openssl(*cmd):
        subprocess.run(
            ["openssl", *map(str, cmd)],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
        )

    if not ca.with_suffix(".key").exists():
        openssl(
            "genpkey",
            "-algorithm",
            "EC",
            "-pkeyopt",
            "ec_paramgen_curve:prime256v1",
            "-out",
            ca.with_suffix(".key"),
        )
    if not ca.with_suffix(".crt").exists():
        openssl(
            "req",
            "-new",
            "-x509",
            "-sha256",
            "-days",
            "3650",
            "-key",
            ca.with_suffix(".key"),
            "-subj",
            "/CN=Obstack installation CA",
            "-addext",
            "subjectKeyIdentifier=hash",
            "-addext",
            "basicConstraints=critical,CA:TRUE",
            "-addext",
            "keyUsage=critical,keyCertSign,cRLSign",
            "-out",
            ca.with_suffix(".crt"),
        )
    for name, sans, usage in [
        ("vault", "DNS:vault,IP:127.0.0.1", "serverAuth"),
        ("forgejo", f"DNS:git.{domain},DNS:forgejo,IP:127.0.0.1", "serverAuth"),
        ("public", f"DNS:{domain},DNS:git.{domain},DNS:ingest.{domain}", "serverAuth"),
        ("gateway", f"DNS:ingest.{domain},DNS:eagle-ingest-gateway", "serverAuth"),
        ("receiver", "DNS:eagle-pipeline", "serverAuth"),
        ("gateway-client", "DNS:gateway-client", "clientAuth"),
        ("workstation", "DNS:workstation", "clientAuth"),
    ]:
        key, crt, csr = [state / (name + ext) for ext in (".key", ".crt", ".csr")]
        if crt.exists():
            continue
        if not key.exists():
            openssl(
                "genpkey",
                "-algorithm",
                "EC",
                "-pkeyopt",
                "ec_paramgen_curve:prime256v1",
                "-out",
                key,
            )
        openssl("req", "-new", "-key", key, "-subj", f"/CN={name}", "-out", csr)
        ext = state / (name + ".ext")
        ext.write_text(
            f"subjectKeyIdentifier=hash\nauthorityKeyIdentifier=keyid:always\nsubjectAltName={sans}\nextendedKeyUsage={usage}\nbasicConstraints=critical,CA:FALSE\nkeyUsage=critical,digitalSignature\n"
        )
        openssl(
            "x509",
            "-req",
            "-in",
            csr,
            "-CA",
            ca.with_suffix(".crt"),
            "-CAkey",
            ca.with_suffix(".key"),
            "-CAcreateserial",
            "-days",
            "365",
            "-sha256",
            "-extfile",
            ext,
            "-out",
            crt,
        )


def provision(c):
    state = c.state
    certificates(state, c.domain)
    ca = (state / "ca.crt").read_text()
    for name, secret in [
        ("vault", "eagle-vault-tls"),
        ("forgejo", "eagle-forgejo-tls"),
        ("public", "eagle-public-tls"),
    ]:
        c.secret(
            secret,
            {
                "tls.crt": (state / (name + ".crt")).read_text(),
                "tls.key": (state / (name + ".key")).read_text(),
                "ca.crt": ca,
            },
            "kubernetes.io/tls",
        )
    c.secret("client-ca", {"ca.crt": ca})
    roots = next(
        (
            path.read_text()
            for path in (
                Path("/etc/ssl/certs/ca-certificates.crt"),
                Path("/etc/pki/tls/certs/ca-bundle.crt"),
            )
            if path.is_file()
        ),
        "",
    )
    if not roots:
        roots = "".join(
            ssl.DER_cert_to_PEM_cert(der)
            for der in ssl.create_default_context().get_ca_certs(binary_form=True)
        )
    c.secret("eagle-trust", {"ca-bundle.pem": roots + "\n" + ca, "ca.crt": ca})
    path = state / "credentials.json"
    if not path.exists():
        names = [
            "eagle",
            "piper",
            "auth-history",
            "eaglesre",
            "eagle-builder",
            "eagle-runtime",
            "eagle-dispatcher",
            "eagle-publisher:main",
            "eagle-collector:main",
        ]
        creds = {
            k: secrets.token_hex(32)
            for k in [
                "auth-db",
                "eagle-db",
                "sre-db",
                "access",
                "s3",
                "valkey",
                "vector",
                "writer",
                "reader",
                "admin",
                "git-admin",
            ]
        }
        creds["services"] = {k: secrets.token_hex(32) for k in names}
        save(path, creds)
    p = json.loads(path.read_text())
    svc = p["services"]
    pg = c.external.get("postgresql", {})
    if not pg:
        c.secret("obstack-auth-postgres", {"postgres-password": p["auth-db"]})
    c.secret(
        "obstack-auth",
        {
            "database-url": pg.get("auth")
            or f"postgres://obstack_auth:{p['auth-db']}@obstack-auth-postgres/obstack_auth",
            "history-service-token": svc["auth-history"],
        },
    )
    if not pg:
        c.secret("eagle-postgres", {"postgres-password": p["eagle-db"]})
    c.secret(
        "eaglesre",
        {
            "postgres-password": p["sre-db"],
            "service-token": svc["eaglesre"],
            "database-url": pg.get("sre")
            or f"postgres://eaglesre:{p['sre-db']}@eaglesre-postgres/eaglesre",
        },
    )
    c.secret(
        "eagle-s3-auth",
        {
            "s3.json": json.dumps(
                {
                    "identities": [
                        {
                            "name": "eagle",
                            "credentials": [
                                {"accessKey": p["access"], "secretKey": p["s3"]}
                            ],
                            "actions": ["Admin", "Read", "Write", "List", "Tagging"],
                        }
                    ]
                }
            )
        },
    )
    c.secret(
        "eagle-valkey-acl",
        {
            "users.acl": f"user default off\nuser eagle on >{p['valkey']} ~eagle:* &eagle:* +@all\nuser vector on >{p['vector']} ~eagle:ingest:fires:* +rpush +multi +exec +discard +ping +hello +auth +select +client|setname +client|setinfo\n"
        },
    )
    c.secret(
        "greptime-users",
        {"users": f"reader:ro=plain:{p['reader']}\nwriter=plain:{p['writer']}\n"},
    )
    c.secret(
        "piper-config",
        {
            "piper.toml": f'[backend]\nkind="greptime"\n[backend.greptime]\nurl="http://greptime:4000"\nusername="reader"\npassword="{p["reader"]}"\n'
        },
    )
    return p


def app_secret(c, p, extras):
    svc = p["services"]
    pg = c.external.get("postgresql", {})
    data = {
        "database-url": pg.get("eagle")
        or f"postgres://eagle:{p['eagle-db']}@postgres/eagle",
        "scripts-database-url": pg.get("scripts")
        or f"postgres://eagle:{p['eagle-db']}@postgres/eagle",
        "valkey-url": f"redis://eagle:{p['valkey']}@valkey:6379/0",
        "vector-valkey-url": f"redis://vector:{p['vector']}@valkey:6379/0",
        "aws-access-key-id": p["access"],
        "aws-secret-access-key": p["s3"],
        "greptime-write-user": "writer",
        "greptime-write-password": p["writer"],
    }
    for key, name in {
        "eagle-auth-service-token": "eagle",
        "piper-auth-service-token": "piper",
        "dispatch-token": "eagle-dispatcher",
        "runtime-token": "eagle-runtime",
        "builder-token": "eagle-builder",
        "gate-token": "eagle-publisher:main",
    }.items():
        data[key] = svc[name]
    c.secret("eagle-serverless", {**data, **extras})
