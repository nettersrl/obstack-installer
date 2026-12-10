"""Configure the gateway's dedicated downstream mTLS identity."""

import subprocess


def configure(c, p):
    d = c.state
    ca = d / "receiver-client-ca"
    ca_key = ca.with_suffix(".key")
    ca_crt = ca.with_suffix(".crt")
    issued = d / "receiver-client.crt"
    if not ca_key.exists():
        subprocess.run(
            [
                "openssl",
                "genpkey",
                "-algorithm",
                "EC",
                "-pkeyopt",
                "ec_paramgen_curve:prime256v1",
                "-out",
                ca_key,
            ],
            check=True,
        )
    if not ca_crt.exists():
        subprocess.run(
            [
                "openssl",
                "req",
                "-new",
                "-x509",
                "-sha256",
                "-days",
                "3650",
                "-key",
                ca_key,
                "-subj",
                "/CN=Obstack receiver clients",
                "-addext",
                "basicConstraints=critical,CA:TRUE",
                "-addext",
                "keyUsage=critical,keyCertSign,cRLSign",
                "-addext",
                "subjectKeyIdentifier=hash",
                "-out",
                ca_crt,
            ],
            check=True,
        )
    if not issued.exists():
        subprocess.run(
            [
                "openssl",
                "x509",
                "-req",
                "-in",
                d / "gateway-client.csr",
                "-CA",
                ca_crt,
                "-CAkey",
                ca_key,
                "-CAcreateserial",
                "-days",
                "365",
                "-sha256",
                "-extfile",
                d / "gateway-client.ext",
                "-out",
                issued,
            ],
            check=True,
        )
    c.secret(
        "gateway-tls",
        {
            "server.pem": (d / "gateway.crt").read_text(),
            "server-key.pem": (d / "gateway.key").read_text(),
            "ca.pem": (d / "ca.crt").read_text(),
            "client.pem": issued.read_text() + (d / "gateway-client.key").read_text(),
        },
    )
    c.secret(
        "receiver-tls",
        {
            "tls.crt": (d / "receiver.crt").read_text(),
            "tls.key": (d / "receiver.key").read_text(),
            "ca.crt": ca_crt.read_text(),
        },
    )
    c.secret("gateway-service", {"token": p["services"]["eagle-collector:main"]})
