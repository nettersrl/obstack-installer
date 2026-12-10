"""Private TLS bridge for a disposable VM reaching a workstation-only trial."""

import getpass
import http.client
import json
import os
import socketserver
import ssl
import sys
from http.server import BaseHTTPRequestHandler
from pathlib import Path

state = Path(sys.argv[1])
socket_path = Path(sys.argv[2])
_, domain, port = json.loads((state / "installation.json").read_text())
server_tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
server_tls.load_cert_chain(state / "public.crt", state / "public.key")
client_tls = ssl.create_default_context(cafile=state / "ca.crt")
client_tls.load_cert_chain(state / "workstation.crt", state / "workstation.key")


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def relay(self):
        host = self.headers.get("Host", "").split(":")[0]
        if host not in (domain, "ingest." + domain) or not self.path.startswith(
            ("/agent/v1/", "/v1/", "/ready")
        ):
            return self.send_error(403)
        if self.headers.get("Transfer-Encoding"):
            return self.send_error(411)
        length = int(self.headers.get("Content-Length", 0))
        if not 0 <= length <= 20 * 1024 * 1024:
            return self.send_error(413)
        upstream = http.client.HTTPSConnection(
            host, port, context=client_tls, timeout=30
        )
        try:
            upstream.request(
                self.command,
                self.path,
                body=self.rfile.read(length),
                headers={
                    k: v
                    for k, v in self.headers.items()
                    if k.lower() not in ("connection", "transfer-encoding")
                },
            )
            response = upstream.getresponse()
            body = response.read()
            self.send_response(response.status)
            self.send_header("Content-Length", str(len(body)))
            self.send_header(
                "Content-Type",
                response.getheader("Content-Type", "application/octet-stream"),
            )
            self.end_headers()
            self.wfile.write(body)
        finally:
            upstream.close()

    do_GET = do_POST = do_PUT = relay


class Server(socketserver.ThreadingUnixStreamServer):
    daemon_threads = True


os.umask(0o077)
if socket_path.is_socket() and socket_path.owner() == getpass.getuser():
    socket_path.unlink()
with Server(str(socket_path), Handler) as server:
    server.socket = server_tls.wrap_socket(server.socket, server_side=True)
    server.serve_forever()
