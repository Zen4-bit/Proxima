"""Responders for ACME http-01 and tls-alpn-01 challenges."""
import http.server
import socket
import ssl
import tempfile
import threading
import os
from typing import Optional

from cryptography.hazmat.primitives import serialization

from .acme import challenge_certificate

_PREFIX = "/.well-known/acme-challenge/"


class _Handler(http.server.BaseHTTPRequestHandler):
    tokens: dict = {}

    def do_GET(self):
        token = self.path[len(_PREFIX):] if self.path.startswith(_PREFIX) else None
        answer = self.tokens.get(token) if token else None
        if answer is None:
            self.send_response(404)
            self.end_headers()
            return
        body = answer.encode("ascii")
        self.send_response(200)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


class _V6Server(http.server.ThreadingHTTPServer):
    address_family = socket.AF_INET6

    def server_bind(self):
        try:
            self.socket.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
        except (OSError, AttributeError):
            pass
        super().server_bind()


class HttpResponder:
    """Serves http-01 answers on one local port (IPv4 and, when asked, IPv6)."""

    def __init__(self, port: int, ipv6: bool = False):
        handler = type("Handler", (_Handler,), {"tokens": {}})
        self.tokens = handler.tokens
        self._servers = [http.server.ThreadingHTTPServer(("0.0.0.0", port), handler)]
        if ipv6:
            self._servers.append(_V6Server(("::", port), handler))
        for srv in self._servers:
            threading.Thread(target=srv.serve_forever, daemon=True, name="proxima-acme-http").start()

    @property
    def port(self) -> int:
        return self._servers[0].server_address[1]

    def close(self) -> None:
        for srv in self._servers:
            try:
                srv.shutdown()
                srv.server_close()
            except Exception:
                pass


class TlsAlpnSwitch:
    """Lets the agent's HTTPS server also answer tls-alpn-01 checks on the same port."""

    def __init__(self):
        self._lock = threading.Lock()
        self._ctx: Optional[ssl.SSLContext] = None

    def set(self, ip: str, key_authorization: str) -> None:
        cert, key = challenge_certificate(ip, key_authorization)
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.set_alpn_protocols(["acme-tls/1"])
        with tempfile.TemporaryDirectory() as tmp:
            cert_file = os.path.join(tmp, "c.pem")
            key_file = os.path.join(tmp, "k.pem")
            with open(cert_file, "wb") as f:
                f.write(cert.public_bytes(serialization.Encoding.PEM))
            with open(key_file, "wb") as f:
                f.write(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                          serialization.NoEncryption()))
            ctx.load_cert_chain(cert_file, key_file)
        with self._lock:
            self._ctx = ctx

    def clear(self) -> None:
        with self._lock:
            self._ctx = None

    def sni_callback(self, sslobj, server_name, _ctx):
        # The certificate authority sends the reverse-DNS name of the IP as SNI (RFC 8738).
        if server_name and server_name.endswith((".in-addr.arpa", ".ip6.arpa")):
            with self._lock:
                ctx = self._ctx
            if ctx is not None:
                sslobj.context = ctx
        return None
