"""ACME client (RFC 8555, RFC 8738) for short-lived IP address certificates."""
import base64
import datetime
import hashlib
import ipaddress
import json
import os
import time
import urllib.error
import urllib.request
from typing import Callable, Optional

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
from cryptography.x509.oid import ObjectIdentifier

PRODUCTION = "https://acme-v02.api.letsencrypt.org/directory"
STAGING = "https://acme-staging-v02.api.letsencrypt.org/directory"
_ACME_IDENTIFIER_OID = ObjectIdentifier("1.3.6.1.5.5.7.1.31")
_UA = "Proxima-Agent (+https://www.proximamcp.in)"


def b64u(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


class AcmeError(Exception):
    def __init__(self, kind: str, detail: str = "", status: int = 0):
        super().__init__(f"{kind}: {detail}" if detail else kind)
        self.kind = kind
        self.detail = detail
        self.status = status


def _write_private(path: str, data: bytes) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "wb") as f:
        f.write(data)
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    os.replace(tmp, path)


def load_or_create_key(path: str) -> ec.EllipticCurvePrivateKey:
    if os.path.isfile(path):
        with open(path, "rb") as f:
            return serialization.load_pem_private_key(f.read(), password=None)
    key = ec.generate_private_key(ec.SECP256R1())
    _write_private(path, key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                           serialization.NoEncryption()))
    return key


def challenge_certificate(ip: str, key_authorization: str):
    """Self-signed certificate that answers a tls-alpn-01 challenge."""
    key = ec.generate_private_key(ec.SECP256R1())
    digest = hashlib.sha256(key_authorization.encode("ascii")).digest()
    now = datetime.datetime.now(datetime.timezone.utc)
    name = x509.Name([])
    cert = (
        x509.CertificateBuilder()
        .subject_name(name).issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(minutes=5))
        .not_valid_after(now + datetime.timedelta(days=1))
        .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address(ip))]), critical=True)
        .add_extension(x509.UnrecognizedExtension(_ACME_IDENTIFIER_OID, b"\x04\x20" + digest), critical=True)
        .sign(key, hashes.SHA256())
    )
    return cert, key


class AcmeClient:
    def __init__(self, directory_url: str, account_key_path: str):
        self.directory_url = directory_url
        self.key = load_or_create_key(account_key_path)
        self.kid: Optional[str] = None
        self._nonce: Optional[str] = None
        self._dir: Optional[dict] = None

    def _http(self, method: str, url: str, body: Optional[bytes] = None, headers: Optional[dict] = None):
        req = urllib.request.Request(url, data=body, method=method, headers={"User-Agent": _UA, **(headers or {})})
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                return resp.status, resp.headers, resp.read()
        except urllib.error.HTTPError as e:
            return e.code, e.headers, e.read()
        except OSError as e:
            raise AcmeError("network", str(e)) from e

    def directory(self) -> dict:
        if self._dir is None:
            status, _, body = self._http("GET", self.directory_url)
            if status != 200:
                raise AcmeError("network", f"directory HTTP {status}")
            self._dir = json.loads(body)
        return self._dir

    def _new_nonce(self) -> str:
        if self._nonce:
            nonce, self._nonce = self._nonce, None
            return nonce
        _, headers, _ = self._http("HEAD", self.directory()["newNonce"])
        nonce = headers.get("Replay-Nonce")
        if not nonce:
            raise AcmeError("network", "no nonce")
        return nonce

    def jwk(self) -> dict:
        nums = self.key.public_key().public_numbers()
        return {"crv": "P-256", "kty": "EC", "x": b64u(nums.x.to_bytes(32, "big")), "y": b64u(nums.y.to_bytes(32, "big"))}

    def thumbprint(self) -> str:
        canonical = json.dumps(self.jwk(), sort_keys=True, separators=(",", ":")).encode()
        return b64u(hashlib.sha256(canonical).digest())

    def _post(self, url: str, payload, accept: Optional[str] = None, _retry: bool = True):
        protected = {"alg": "ES256", "nonce": self._new_nonce(), "url": url}
        if self.kid:
            protected["kid"] = self.kid
        else:
            protected["jwk"] = self.jwk()
        p64 = b64u(json.dumps(protected).encode())
        body64 = "" if payload is None else b64u(json.dumps(payload).encode())
        der = self.key.sign(f"{p64}.{body64}".encode("ascii"), ec.ECDSA(hashes.SHA256()))
        r, s = decode_dss_signature(der)
        jws = {"protected": p64, "payload": body64, "signature": b64u(r.to_bytes(32, "big") + s.to_bytes(32, "big"))}
        headers = {"Content-Type": "application/jose+json"}
        if accept:
            headers["Accept"] = accept
        status, resp_headers, raw = self._http("POST", url, json.dumps(jws).encode(), headers)
        self._nonce = resp_headers.get("Replay-Nonce")
        if status >= 400:
            try:
                problem = json.loads(raw)
            except ValueError:
                problem = {"type": "", "detail": raw[:300].decode("utf-8", "replace")}
            kind = (problem.get("type") or "").rsplit(":", 1)[-1] or "error"
            if kind == "badNonce" and _retry:
                return self._post(url, payload, accept, _retry=False)
            raise AcmeError(kind, problem.get("detail", ""), status)
        return status, resp_headers, raw

    def _json(self, url: str, payload=None) -> dict:
        _, _, raw = self._post(url, payload)
        return json.loads(raw) if raw else {}

    def register(self) -> None:
        if self.kid:
            return
        _, headers, _ = self._post(self.directory()["newAccount"], {"termsOfServiceAgreed": True})
        self.kid = headers.get("Location")
        if not self.kid:
            raise AcmeError("account", "no account URL")

    def _poll(self, url: str, done: tuple, timeout: float = 120.0) -> dict:
        deadline = time.monotonic() + timeout
        while True:
            obj = self._json(url)
            if obj.get("status") in done or obj.get("status") == "invalid":
                return obj
            if time.monotonic() > deadline:
                raise AcmeError("timeout", f"still {obj.get('status')}")
            time.sleep(2)

    def issue_ip_certificate(self, ip: str, preferred: list[str],
                             prepare: Callable[[str, str, str], None], cleanup: Callable[[], None],
                             key_path: str, cert_path: str) -> datetime.datetime:
        """Proves control of `ip` and saves the certificate. Returns its expiry time."""
        self.register()
        order_req = {"identifiers": [{"type": "ip", "value": ip}]}
        profiles = (self.directory().get("meta") or {}).get("profiles") or {}
        if "shortlived" in profiles:
            order_req["profile"] = "shortlived"
        _, headers, raw = self._post(self.directory()["newOrder"], order_req)
        order_url = headers.get("Location")
        order = json.loads(raw)

        for authz_url in order.get("authorizations", []):
            authz = self._json(authz_url)
            if authz.get("status") == "valid":
                continue
            by_type = {c["type"]: c for c in authz.get("challenges", [])}
            ctype = next((t for t in preferred if t in by_type), None)
            if not ctype:
                raise AcmeError("unsupportedChallenge", ", ".join(by_type))
            chal = by_type[ctype]
            key_auth = f"{chal['token']}.{self.thumbprint()}"
            prepare(ctype, chal["token"], key_auth)
            try:
                self._post(chal["url"], {})
                authz = self._poll(authz_url, ("valid",))
            finally:
                cleanup()
            if authz.get("status") != "valid":
                errors = [c.get("error") for c in authz.get("challenges", []) if c.get("error")]
                err = errors[0] if errors else {}
                kind = (err.get("type") or "").rsplit(":", 1)[-1] or "unauthorized"
                raise AcmeError(kind, err.get("detail", "validation failed"))

        cert_key = ec.generate_private_key(ec.SECP256R1())
        csr = (
            x509.CertificateSigningRequestBuilder()
            .subject_name(x509.Name([]))
            .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address(ip))]), critical=True)
            .sign(cert_key, hashes.SHA256())
        )
        self._post(order["finalize"], {"csr": b64u(csr.public_bytes(serialization.Encoding.DER))})
        order = self._poll(order_url, ("valid",))
        if order.get("status") != "valid" or not order.get("certificate"):
            raise AcmeError("finalize", order.get("error", {}).get("detail", "order not valid"))
        _, _, pem = self._post(order["certificate"], None, accept="application/pem-certificate-chain")

        leaf = x509.load_pem_x509_certificate(pem)
        _write_private(key_path, cert_key.private_bytes(serialization.Encoding.PEM,
                                                        serialization.PrivateFormat.PKCS8,
                                                        serialization.NoEncryption()))
        _write_private(cert_path, pem)
        return leaf.not_valid_after_utc
