"""Keeps the agent's HTTPS link working: Cloudflare, localhost.run or a direct router link."""
import datetime
import ipaddress
import json
import os
import secrets
import socket
import ssl
import threading
import time
import urllib.error
import urllib.request
from typing import Callable, Optional

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec

from . import LinkError, PortMapError, natpmp, netinfo, upnp
from .acme import PRODUCTION, AcmeClient, AcmeError
from .binaries import find_cloudflared, find_ssh
from .challenge import HttpResponder, TlsAlpnSwitch
from .forwarder import TlsForwarder
from .tunnels import CloudflareTunnel, LocalhostRunTunnel, stop_leftover

_RENEW_BEFORE = datetime.timedelta(hours=48)
_CHECK_EVERY = 20 * 60
_WATCH_EVERY = 30
_LEASE = 3600
_DESC = "Proxima Agent"
_PROBE_EVERY = 90
_PROBE_FAILS = 3
_SHORT_LIFE = 120

# Backoff delays in seconds per LinkError code.
_RETRY_STEPS = {
    "no_internet": (30, 60, 120, 300, 600),
    "link_unavailable": (30, 60, 120, 300, 600),
    "router_blocked": (120, 300, 600),
    "shared_connection": (600,),
    "not_reachable": (900, 1800),
    "too_many_attempts": (3600,),
    "certificate_failed": (300, 900, 1800),
    "unexpected": (60, 300, 900),
}


def retry_delay(code: str, streak: int) -> int:
    steps = _RETRY_STEPS.get(code, _RETRY_STEPS["unexpected"])
    return steps[min(streak, len(steps) - 1)]


def _now() -> datetime.datetime:
    return datetime.datetime.now(datetime.timezone.utc)


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("0.0.0.0", 0))
        return s.getsockname()[1]


def _self_signed(cert_path: str, key_path: str) -> None:
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([])
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(_now() - datetime.timedelta(minutes=5))
            .not_valid_after(_now() + datetime.timedelta(days=7))
            .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]),
                           critical=False)
            .sign(key, hashes.SHA256()))
    with open(cert_path, "wb") as f:
        f.write(cert.public_bytes(serialization.Encoding.PEM))
    with open(key_path, "wb") as f:
        f.write(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                  serialization.NoEncryption()))


def _acme_kind_to_code(kind: str) -> str:
    if kind == "rateLimited":
        return "too_many_attempts"
    if kind in ("connection", "unauthorized", "incorrectResponse", "tls", "dns", "timeout", "caa"):
        return "not_reachable"
    if kind == "network":
        return "no_internet"
    return "certificate_failed"


class _DirectLink:
    """Link through a router port mapping to the public IP."""

    name = "direct"
    probe = True

    def __init__(self, manager: "LinkManager"):
        self.manager = manager
        self.base = manager._direct_base()
        self.changed = threading.Event()
        self._next_check = time.monotonic() + _CHECK_EVERY

    def broken(self) -> Optional[str]:
        forwarder = self.manager._forwarder
        if forwarder is not None and not forwarder.alive():
            return "direct: the listener stopped"
        if time.monotonic() < self._next_check:
            return None
        self._next_check = time.monotonic() + _CHECK_EVERY
        try:
            self.manager._prepare_direct()
        except LinkError as e:
            return f"direct: {e.code} {e.detail}"
        self.base = self.manager._direct_base()
        return None

    def close(self) -> None:
        self.changed.set()


class LinkManager:
    def __init__(self, data_dir: str, emit: Callable[[dict], None], acme_directory: Optional[str] = None):
        self.data_dir = data_dir
        self.dir = os.path.join(data_dir, "remote")
        os.makedirs(self.dir, exist_ok=True)
        self.emit = emit
        self.acme_directory = acme_directory or os.environ.get("PROXIMA_ACME_DIRECTORY") or PRODUCTION
        self._state_path = os.path.join(self.dir, "link.json")
        self._cert = os.path.join(self.dir, "cert.pem")
        self._key = os.path.join(self.dir, "cert.key")
        self._pid_file = os.path.join(self.dir, "tunnel.pid")
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._wake = threading.Event()
        self.state = self._load()
        self.gateway = None
        self.mapped: list[int] = []
        self.alpn = TlsAlpnSwitch()
        self.ssl_context = self._build_context()
        self.http_port: Optional[int] = None
        self.probe_token = secrets.token_urlsafe(16)
        self.base: Optional[str] = None
        self.active = None
        self._forwarder: Optional[TlsForwarder] = None
        self._direct_after = 0.0
        self._direct_streak = 0
        self._deleted = False
        self._throwaway_secret = secrets.token_urlsafe(24)
        stop_leftover(self._pid_file)

    def _load(self) -> dict:
        try:
            with open(self._state_path, "r", encoding="utf-8") as f:
                state = json.load(f)
                return state if isinstance(state, dict) else {}
        except (OSError, ValueError):
            return {}

    def _save(self) -> None:
        tmp = self._state_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.state, f, indent=2)
        os.replace(tmp, self._state_path)

    def _log(self, message: str) -> None:
        try:
            self.emit({"type": "log", "message": f"link: {message}"[:600]})
        except Exception:
            pass

    @property
    def secret(self) -> str:
        with self._lock:
            if self._deleted:
                return self._throwaway_secret
            if not self.state.get("secret"):
                self.state["secret"] = secrets.token_urlsafe(24)
                self.state["created_at"] = time.time()
                self._save()
            return self.state["secret"]

    @property
    def local_port(self) -> int:
        with self._lock:
            if not self.state.get("local_port"):
                self.state["local_port"] = _free_port()
                self._save()
            return int(self.state["local_port"])

    def regenerate(self) -> None:
        with self._lock:
            self.state["secret"] = secrets.token_urlsafe(24)
            self.state["regenerated_at"] = time.time()
            self._save()
        if self.base:
            self._announce("ready", reason="regenerated")

    def delete(self) -> None:
        with self._lock:
            self._deleted = True
        self.close()
        with self._lock:
            for path in (self._state_path, self._cert, self._key):
                try:
                    os.remove(path)
                except OSError:
                    pass
            self.state = {}

    def close(self) -> None:
        self._stop.set()
        self._wake.set()
        active = self.active
        if active:
            active.close()
        if self._forwarder:
            try:
                self._forwarder.close()
            except Exception:
                pass
            self._forwarder = None
        self._unmap_all()

    def _unmap_all(self) -> None:
        if self.gateway:
            for port in list(self.mapped):
                try:
                    self.gateway.remove(port)
                except Exception as e:
                    self._log(f"could not remove port mapping {port}: {e}")
        self.mapped.clear()

    def url(self) -> Optional[str]:
        return f"{self.base}/mcp/{self.secret}" if self.base else None

    def _announce(self, state: str, **extra) -> None:
        event = {"type": "status", "state": state, "url": None}
        if state == "ready":
            url = self.url()
            event["url"] = url
            with self._lock:
                previous = self.state.get("last_url")
                if url and "reason" not in extra and previous and previous != url:
                    extra["reason"] = "address_changed"
                if url and previous != url:
                    self.state["last_url"] = url
                    self._save()
        event.update(extra)
        self.emit(event)

    def _build_context(self) -> ssl.SSLContext:
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.minimum_version = ssl.TLSVersion.TLSv1_2
        ctx.set_alpn_protocols(["http/1.1"])
        if not (os.path.isfile(self._cert) and os.path.isfile(self._key)):
            _self_signed(self._cert, self._key)
        try:
            ctx.load_cert_chain(self._cert, self._key)
        except (ssl.SSLError, OSError):
            _self_signed(self._cert, self._key)
            ctx.load_cert_chain(self._cert, self._key)
        ctx.sni_callback = self.alpn.sni_callback
        return ctx

    def listen_sockets(self) -> list[socket.socket]:
        """Direct-link listen sockets: IPv4, plus IPv6 when a stable public IPv6 exists."""
        port = self.local_port
        socks = []
        s4 = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s4.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s4.bind(("0.0.0.0", port))
        except OSError:
            s4.close()
            with self._lock:
                self.state["local_port"] = _free_port()
                self._save()
            return self.listen_sockets()
        socks.append(s4)
        if netinfo.stable_public_ipv6():
            try:
                s6 = socket.socket(socket.AF_INET6, socket.SOCK_STREAM)
                s6.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
                s6.bind(("::", port))
                socks.append(s6)
            except OSError:
                pass
        for s in socks:
            s.listen(128)
            s.setblocking(False)
        return socks

    def _direct_base(self) -> Optional[str]:
        ip = self.state.get("ip")
        if not ip or not self.state.get("cert_ip") == ip:
            return None
        port = int(self.state.get("external_port") or 443)
        return f"https://{netinfo.host_for_url(ip)}{'' if port == 443 else f':{port}'}"

    def _map(self, external: int, internal: int) -> int:
        got = self.gateway.add(external, internal, _DESC, _LEASE) or external
        if got not in self.mapped:
            self.mapped.append(got)
        return got

    def _find_gateway(self):
        local = netinfo.local_ipv4()
        return upnp.discover(local_ip=local) or natpmp.discover(netinfo.default_gateway(), local)

    def _setup_ipv4(self, public_ip: str) -> bool:
        local = netinfo.local_ipv4()
        if local == public_ip:
            self.state.update({"ip": public_ip, "family": "ipv4", "external_port": self.local_port})
            return True
        self.gateway = self._find_gateway()
        if not self.gateway:
            raise LinkError("router_blocked", "no UPnP or NAT-PMP gateway found")
        wan = self.gateway.external_ip()
        if wan and not netinfo.is_public_ipv4(wan):
            raise LinkError("shared_connection", f"router WAN address {wan}")
        if wan and wan != public_ip:
            raise LinkError("shared_connection", f"router {wan} vs public {public_ip}")
        preferred = [int(self.state.get("external_port") or 443)]
        alt = int(self.state.get("alt_port") or 0) or (20000 + secrets.randbelow(40000))
        for port in dict.fromkeys(preferred + [443, alt]):
            try:
                got = self._map(port, self.local_port)
                self.state.update({"ip": public_ip, "family": "ipv4", "external_port": got, "alt_port": alt})
                return True
            except PortMapError:
                continue
        raise LinkError("router_blocked", "router refused the port mapping")

    def _setup_ipv6(self) -> bool:
        ip6 = netinfo.stable_public_ipv6()
        if not ip6:
            return False
        self.state.update({"ip": ip6, "family": "ipv6", "external_port": self.local_port})
        return True

    def _choose_address(self) -> None:
        public_ip = netinfo.public_ipv4()
        first_error: Optional[LinkError] = None
        if public_ip:
            try:
                if self._setup_ipv4(public_ip):
                    return
            except LinkError as e:
                first_error = e
        if self._setup_ipv6():
            return
        if first_error:
            raise first_error
        raise LinkError("no_internet", "public address not found")

    def _cert_ok(self) -> bool:
        exp = self.state.get("cert_expires")
        if not exp or self.state.get("cert_ip") != self.state.get("ip"):
            return False
        try:
            return datetime.datetime.fromisoformat(exp) - _now() > _RENEW_BEFORE
        except ValueError:
            return False

    def _issue(self) -> None:
        ip = self.state["ip"]
        family = self.state["family"]
        client = AcmeClient(self.acme_directory, os.path.join(self.dir, "account.key"))
        responder: Optional[HttpResponder] = None
        challenge_port: Optional[int] = None
        methods = []
        try:
            if family == "ipv6":
                responder = HttpResponder(80, ipv6=True)
            elif not self.gateway:
                responder = HttpResponder(80)
            else:
                responder = HttpResponder(_free_port())
                challenge_port = self._map(80, responder.port)
            if challenge_port in (None, 80):
                methods.append("http-01")
        except (OSError, PortMapError):
            pass
        if family == "ipv4" and int(self.state.get("external_port") or 0) == 443:
            methods.append("tls-alpn-01")

        def release() -> None:
            if responder:
                responder.close()
            if self.gateway and challenge_port is not None:
                self.gateway.remove(challenge_port)
                if challenge_port in self.mapped:
                    self.mapped.remove(challenge_port)

        if not methods:
            release()
            raise LinkError("not_reachable", "no way to answer the certificate check")

        def prepare(ctype: str, token: str, key_auth: str) -> None:
            if ctype == "http-01" and responder:
                responder.tokens[token] = key_auth
            elif ctype == "tls-alpn-01":
                self.alpn.set(ip, key_auth)

        def cleanup() -> None:
            if responder:
                responder.tokens.clear()
            self.alpn.clear()

        cert_tmp = os.path.join(self.dir, "cert.pem.new")
        key_tmp = os.path.join(self.dir, "cert.key.new")
        try:
            expires = client.issue_ip_certificate(ip, methods, prepare, cleanup, key_tmp, cert_tmp)
        except AcmeError as e:
            raise LinkError(_acme_kind_to_code(e.kind), f"{e.kind}: {e.detail}") from e
        finally:
            release()
        os.replace(key_tmp, self._key)
        os.replace(cert_tmp, self._cert)
        self.ssl_context.load_cert_chain(self._cert, self._key)
        self.state.update({"cert_ip": ip, "cert_expires": expires.isoformat()})

    def _ensure_forwarder(self) -> None:
        if self._forwarder and not self._forwarder.alive():
            try:
                self._forwarder.close()
            except Exception:
                pass
            self._forwarder = None
        if self._forwarder or not self.http_port:
            return
        forwarder = TlsForwarder(self.listen_sockets(), self.ssl_context, self.http_port)
        if not forwarder.start():
            forwarder.close()
            raise LinkError("not_reachable", "could not listen on the public port")
        self._forwarder = forwarder

    def _prepare_direct(self) -> None:
        """Sets up the direct link or raises LinkError, undoing what this attempt opened."""
        with self._lock:
            opened_forwarder = self._forwarder is None
            mapped_before = list(self.mapped)
            try:
                self._ensure_forwarder()
                self._choose_address()
                self._save()
                if not self._cert_ok():
                    self._issue()
                    self._save()
            except BaseException:
                if opened_forwarder and self._forwarder:
                    try:
                        self._forwarder.close()
                    except Exception:
                        pass
                    self._forwarder = None
                if self.gateway:
                    for port in [p for p in self.mapped if p not in mapped_before]:
                        try:
                            self.gateway.remove(port)
                        except Exception:
                            pass
                        self.mapped.remove(port)
                raise

    def _open_cloudflare(self):
        if not self.http_port:
            return None
        binary = find_cloudflared(os.path.join(self.data_dir, "bin"),
                                  on_download=lambda: self._announce("preparing"))
        tunnel = CloudflareTunnel(binary, self.http_port, os.path.join(self.dir, "cloudflared.yml"), self._pid_file)
        return self._start_tunnel(tunnel, 60)

    def _start_tunnel(self, tunnel, timeout: float):
        if self._stop.is_set():
            return None
        self.active = tunnel
        try:
            tunnel.start(timeout=timeout)
        except BaseException:
            self.active = None
            raise
        return tunnel

    def _open_localhost_run(self):
        if not self.http_port:
            return None
        ssh = find_ssh()
        if not ssh:
            raise LinkError("link_unavailable", "ssh not found")
        tunnel = LocalhostRunTunnel(ssh, self.http_port, self.dir, self._pid_file)
        return self._start_tunnel(tunnel, 45)

    def _open_direct(self):
        if not self.http_port or time.monotonic() < self._direct_after:
            return None
        try:
            self._prepare_direct()
        except LinkError as e:
            self._direct_after = time.monotonic() + retry_delay(e.code, self._direct_streak)
            self._direct_streak += 1
            raise
        self._direct_streak = 0
        return _DirectLink(self)

    def _providers(self):
        return (("cloudflare", self._open_cloudflare), ("localhost_run", self._open_localhost_run),
                ("direct", self._open_direct))

    def _probe(self, base: str) -> bool:
        try:
            req = urllib.request.Request(f"{base}/_proxima/{self.probe_token}", headers={"User-Agent": "Proxima-Agent"})
            with urllib.request.urlopen(req, timeout=15) as resp:
                return resp.status == 200 and resp.read(16).strip() == b"ok"
        except (OSError, ValueError, urllib.error.URLError):
            return False

    def _hold(self, link) -> None:
        """Keeps `link` announced until it breaks or the manager stops."""
        self.base = link.base
        self._announce("ready", via=link.name)
        ever_ok, fails = False, 0
        next_probe = time.monotonic() + 15
        while not self._stop.is_set():
            if link.changed.wait(5):
                link.changed.clear()
            if self._stop.is_set():
                return
            why = link.broken()
            if why:
                self._log(why)
                return
            if link.base and link.base != self.base:
                self.base = link.base
                self._announce("ready", via=link.name)
            if link.probe and time.monotonic() >= next_probe:
                next_probe = time.monotonic() + _PROBE_EVERY
                if self._probe(self.base):
                    ever_ok, fails = True, 0
                elif ever_ok:
                    fails += 1
                    if fails >= _PROBE_FAILS and netinfo.public_ipv4():
                        self._log(f"{link.name} stopped answering")
                        return

    def _connect_and_hold(self) -> float:
        """Opens the first working link and holds it; returns how long it stayed up."""
        errors: list[LinkError] = []
        for name, open_link in self._providers():
            if self._stop.is_set():
                return 0.0
            try:
                link = open_link()
            except LinkError as e:
                self._log(f"{name}: {e.code} {e.detail}")
                errors.append(e)
                continue
            except Exception as e:
                self._log(f"{name}: {type(e).__name__}: {e}")
                errors.append(LinkError("unexpected", f"{name}: {type(e).__name__}: {e}"))
                continue
            if link is None:
                continue
            started = time.monotonic()
            self.active = link
            try:
                self._hold(link)
            finally:
                self.active = None
                self.base = None
                link.close()
            return time.monotonic() - started
        if not netinfo.public_ipv4():
            raise LinkError("no_internet", "public address not found")
        raise LinkError("link_unavailable", "; ".join(f"{e.code}: {e.detail}" for e in errors)[:800])

    def retry_now(self) -> None:
        self._direct_after = 0.0
        self._direct_streak = 0
        self._wake.set()

    def _wait(self, delay: float) -> None:
        """Sleeps up to `delay`; wakes early on retry_now(), a local IP change or resume from sleep."""
        deadline = time.monotonic() + delay
        last_ip = netinfo.local_ipv4()
        while not self._stop.is_set():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return
            step = min(_WATCH_EVERY, remaining)
            started = time.time()
            if self._wake.wait(step):
                self._wake.clear()
                return
            if time.time() - started > step + 60:
                return
            if netinfo.local_ipv4() != last_ip:
                return

    def run_forever(self) -> None:
        """Sets up the link, then keeps it working until close()."""
        delay = 0
        streak = 0
        drops = 0
        last_code = None
        while not self._stop.is_set():
            if delay:
                self._wait(delay)
                if self._stop.is_set():
                    break
            self._wake.clear()
            try:
                lived = self._connect_and_hold()
            except LinkError as e:
                code, detail = e.code, e.detail
            except Exception as e:
                code, detail = "unexpected", f"{type(e).__name__}: {e}"
            else:
                if self._stop.is_set():
                    break
                streak, last_code = 0, None
                drops = drops + 1 if lived < _SHORT_LIFE else 0
                delay = min(5 * (2 ** drops), 300) if drops else 2
                self._announce("preparing", reason="reconnecting")
                continue
            if self._stop.is_set():
                break
            streak = streak + 1 if code == last_code else 0
            last_code = code
            delay = retry_delay(code, streak)
            self._announce("error", error_code=code, detail=detail, retry_in=int(delay))
