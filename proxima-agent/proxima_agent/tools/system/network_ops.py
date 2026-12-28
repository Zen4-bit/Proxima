"""Proxima — Network Operations.
Handles HTTP requests and file downloads safely with SSRF protection.
"""
import os
import json
import socket
import ipaddress
import http.client
import urllib.request
import urllib.error
from urllib.parse import urlparse
from pathlib import Path


_ALLOWED_SCHEMES = {"http", "https"}
_MAX_DOWNLOAD_BYTES = 100 * 1024 * 1024
_MAX_RESPONSE_BYTES = 8 * 1024 * 1024
_MAX_RESPONSE_CHARS = 50000


def _is_non_public(ip) -> bool:
    """True for loopback, private, CGNAT, link-local, metadata and other non-public addresses."""
    mapped = getattr(ip, "ipv4_mapped", None)
    if mapped is not None:
        ip = mapped
    return (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_reserved
        or ip.is_multicast
        or ip.is_unspecified
        or not ip.is_global
    )


def _proxy_endpoints() -> set:
    """(host, port) pairs of the configured system proxies."""
    found = set()
    try:
        proxies = urllib.request.getproxies()
    except Exception:
        return found
    for scheme, value in proxies.items():
        if scheme == "no" or not value:
            continue
        try:
            p = urlparse(value if "://" in value else "http://" + value)
            if p.hostname:
                found.add((p.hostname.lower(), p.port or (443 if p.scheme == "https" else 80)))
        except ValueError:
            continue
    return found


def _validate_url(url):
    try:
        parsed = urlparse(url)
    except Exception as e:
        return f"✗ Blocked: invalid URL ({e})"

    scheme = (parsed.scheme or "").lower()
    if scheme not in _ALLOWED_SCHEMES:
        return f"✗ Blocked: scheme '{scheme or '(none)'}' not allowed (only http/https)"

    host = parsed.hostname
    if not host:
        return "✗ Blocked: URL has no host"

    try:
        infos = socket.getaddrinfo(host, parsed.port, proto=socket.IPPROTO_TCP)
    except Exception:
        return (f"✗ Could not find the server '{host}' (the name does not resolve). "
                "Check the address and the internet connection.")

    seen = set()
    for info in infos:
        addr = info[4][0]
        if addr in seen:
            continue
        seen.add(addr)
        try:
            ip = ipaddress.ip_address(addr)
        except ValueError:
            return f"✗ Blocked: unparseable address '{addr}' for host '{host}'"

        if _is_non_public(ip):
            return (
                f"✗ Blocked: host '{host}' resolves to non-public address "
                f"{addr} (SSRF protection)"
            )

    return None


class _ValidatingRedirectHandler(urllib.request.HTTPRedirectHandler):

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        err = _validate_url(newurl)
        if err is not None:
            raise urllib.error.HTTPError(newurl, code, err, headers, fp)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _resolve_safe_ip(host: str) -> str:
    try:
        infos = socket.getaddrinfo(host, None, proto=socket.IPPROTO_TCP)
    except Exception as e:
        raise urllib.error.URLError(f"cannot resolve host '{host}' ({e})")

    safe_ip = None
    for info in infos:
        addr = info[4][0]
        try:
            ip = ipaddress.ip_address(addr)
        except ValueError:
            raise urllib.error.URLError(f"unparseable address '{addr}' for host '{host}'")
        if _is_non_public(ip):
            raise urllib.error.URLError(
                f"host '{host}' resolves to non-public address {addr} (SSRF protection)"
            )
        if safe_ip is None:
            safe_ip = addr

    if safe_ip is None:
        raise urllib.error.URLError(f"no addresses for host '{host}'")
    return safe_ip


def _connect_address(conn) -> str:
    """A configured proxy is used as is (it may be local); any other host must be public."""
    if (str(conn.host).lower(), conn.port) in _proxy_endpoints():
        return conn.host
    return _resolve_safe_ip(conn.host)


class _SafeHTTPConnection(http.client.HTTPConnection):

    def connect(self):
        self.sock = socket.create_connection(
            (_connect_address(self), self.port), self.timeout, self.source_address
        )
        if getattr(self, "_tunnel_host", None):
            self._tunnel()


class _SafeHTTPSConnection(http.client.HTTPSConnection):

    def connect(self):
        sock = socket.create_connection(
            (_connect_address(self), self.port), self.timeout, self.source_address
        )
        tunnel_host = getattr(self, "_tunnel_host", None)
        if tunnel_host:
            self.sock = sock
            self._tunnel()
            sock = self.sock
        # Through a proxy the certificate belongs to the real site, not the proxy.
        self.sock = self._context.wrap_socket(sock, server_hostname=tunnel_host or self.host)


class _SafeHTTPHandler(urllib.request.HTTPHandler):
    def http_open(self, req):
        return self.do_open(_SafeHTTPConnection, req)


class _SafeHTTPSHandler(urllib.request.HTTPSHandler):
    def https_open(self, req):
        kwargs = {"context": getattr(self, "_context", None)}
        ch = getattr(self, "_check_hostname", None)
        if ch is not None:
            kwargs["check_hostname"] = ch
        return self.do_open(_SafeHTTPSConnection, req, **kwargs)


def make_opener(allow_local: bool = False):
    """http/https-only opener; without allow_local every address, redirects included, must be public."""
    od = urllib.request.OpenerDirector()
    handlers = [urllib.request.ProxyHandler(), urllib.request.UnknownHandler(),
                urllib.request.HTTPDefaultErrorHandler(), urllib.request.HTTPErrorProcessor()]
    if allow_local:
        handlers += [urllib.request.HTTPHandler(), urllib.request.HTTPSHandler(),
                     urllib.request.HTTPRedirectHandler()]
    else:
        handlers += [_SafeHTTPHandler(), _SafeHTTPSHandler(), _ValidatingRedirectHandler()]
    for h in handlers:
        od.add_handler(h)
    return od


def _build_opener():
    return make_opener(False)


def check_scheme(url) -> str | None:
    """Error text unless the URL is http or https."""
    try:
        scheme = (urlparse(url).scheme or "").lower()
    except Exception as e:
        return f"✗ Blocked: invalid URL ({e})"
    if scheme not in _ALLOWED_SCHEMES:
        return f"✗ Only http and https addresses can be used here (got '{scheme or 'no scheme'}')."
    return None


def _read_capped(resp) -> str:
    raw = resp.read(_MAX_RESPONSE_BYTES)
    return raw.decode("utf-8", errors="replace")


def http_get(url, headers=None):
    err = _validate_url(url)
    if err is not None:
        return err
    req = urllib.request.Request(url, headers=headers or {"User-Agent": "Proxima-Agent/2.0"})
    try:
        opener = _build_opener()
        with opener.open(req, timeout=30) as resp:
            return _read_capped(resp)[:_MAX_RESPONSE_CHARS]
    except Exception as e:
        return f"✗ HTTP Error: {e}"


def http_post(url, data=None, json_data=None, headers=None):
    err = _validate_url(url)
    if err is not None:
        return err
    hdrs = headers or {}
    hdrs["User-Agent"] = "Proxima-Agent/2.0"

    if json_data:
        body = json.dumps(json_data).encode("utf-8")
        hdrs["Content-Type"] = "application/json"
    elif data:
        body = data.encode("utf-8") if isinstance(data, str) else data
    else:
        body = None

    req = urllib.request.Request(url, data=body, headers=hdrs, method="POST")
    try:
        opener = _build_opener()
        with opener.open(req, timeout=30) as resp:
            return _read_capped(resp)[:_MAX_RESPONSE_CHARS]
    except Exception as e:
        return f"✗ HTTP Error: {e}"


def _name_from_url(url: str) -> str:
    name = os.path.basename(urlparse(url).path.rstrip("/"))
    return name or "download"


def download(url, path, chunk_size=65536, timeout=30, max_bytes=_MAX_DOWNLOAD_BYTES, allow_local=False):
    """Downloads to `path` (or into it, if a folder) via a .part file, replacing only when complete."""
    err = check_scheme(url) or (None if allow_local else _validate_url(url))
    if err is not None:
        return err

    path = Path(path).resolve()
    if path.is_dir():
        path = path / _name_from_url(url)
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_name(path.name + ".part")

    def _drop_part():
        try:
            os.remove(str(part))
        except OSError:
            pass

    req = urllib.request.Request(url, headers={"User-Agent": "Proxima-Agent/2.0"})
    try:
        opener = make_opener(allow_local)
        with opener.open(req, timeout=timeout) as resp:
            expected = resp.headers.get("Content-Length")
            try:
                expected = int(expected) if expected is not None else None
            except ValueError:
                expected = None
            if expected is not None and expected > max_bytes:
                return f"✗ Download failed: the file is {expected:,} bytes, more than the {max_bytes:,} byte limit"
            total = 0
            with open(str(part), "wb") as out:
                while True:
                    chunk = resp.read(chunk_size)
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > max_bytes:
                        out.close()
                        _drop_part()
                        return (
                            f"✗ Download failed: exceeded max size "
                            f"({max_bytes:,} bytes)"
                        )
                    out.write(chunk)
        if expected is not None and total < expected:
            _drop_part()
            return (f"✗ Download failed: the connection ended after {total:,} of {expected:,} bytes. "
                    "Nothing was saved; try again.")
        os.replace(str(part), str(path))
        return f"✓ Downloaded: {path} ({total:,} bytes)"
    except Exception as e:
        _drop_part()
        return f"✗ Download failed: {e}"
