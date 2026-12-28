"""HTTP request and download tools."""
import json
import socket
import urllib.error
import urllib.parse
import urllib.request
from typing import Annotated, Literal, Optional

from pydantic import Field

from ... import __version__
from ...tools.system import network_ops
from ._common import checked, fail, resolve_path

_MAX_BODY = 2 * 1024 * 1024
_UA = f"Proxima-Agent/{__version__}"


def _opener(allow_local: bool):
    # http/https only: file:// URLs must not read local files.
    return network_ops.make_opener(allow_local)


def _body_details(p: dict) -> str:
    parts = []
    if p.get("headers"):
        parts.append("Headers:\n" + "\n".join(f"  {k}: {v}" for k, v in p["headers"].items()))
    if p.get("json_body") is not None:
        parts.append("JSON body:\n" + json.dumps(p["json_body"], indent=2, ensure_ascii=False))
    elif p.get("text_body") is not None:
        parts.append("Body:\n" + str(p["text_body"]))
    return "\n\n".join(parts)


def _request_error(url: str, e: Exception, timeout: int) -> str:
    host = urllib.parse.urlparse(url).netloc or url
    reason = getattr(e, "reason", e)
    if isinstance(reason, socket.gaierror):
        return f"Could not find the server '{host}' (the name does not resolve). Check the address and the internet connection."
    if isinstance(reason, (socket.timeout, TimeoutError)) or "timed out" in str(reason).lower():
        return f"No answer from {host} within {timeout}s."
    if isinstance(reason, ConnectionRefusedError):
        return f"Nothing is answering at {host} (connection refused)."
    return f"Request to {host} failed: {reason}"


def register(kit) -> None:
    @kit.tool("internet", title="HTTP request", open_world=True,
              summary=lambda p: f"{p.get('method', 'GET')} {p['url']}", details=_body_details)
    def http_request(
        url: str,
        method: Literal["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD"] = "GET",
        headers: Optional[dict] = None,
        json_body: Annotated[Optional[dict | list], Field(description="Sent as JSON.")] = None,
        text_body: Annotated[Optional[str], Field(description="Sent as-is (form data, XML, ...).")] = None,
        allow_local: Annotated[bool, Field(description="Allow localhost / LAN addresses, e.g. to test a local dev server.")] = False,
        timeout: int = 30,
    ) -> str:
        """Send an HTTP request and return the status, key headers and body. Error
        responses (4xx/5xx) are returned too, so you can debug APIs."""
        bad_scheme = network_ops.check_scheme(url)
        if bad_scheme:
            fail(bad_scheme.lstrip("✗ ").strip() + " To read a file on this computer use read_file.")
        if not allow_local:
            err = network_ops._validate_url(url)
            if err:
                message = err.lstrip("✗ ").strip()
                if "non-public address" in message:
                    message += "\nIf this is the user's own local server, call again with allow_local=true."
                fail(message)
        hdrs = {"User-Agent": _UA, **(headers or {})}
        body = None
        if json_body is not None:
            body = json.dumps(json_body).encode("utf-8")
            hdrs.setdefault("Content-Type", "application/json")
        elif text_body is not None:
            body = text_body.encode("utf-8")
        req = urllib.request.Request(url, data=body, headers=hdrs, method=method)
        try:
            resp = _opener(allow_local).open(req, timeout=max(1, min(timeout, 300)))
        except urllib.error.HTTPError as e:
            resp = e
        except Exception as e:
            fail(_request_error(url, e, timeout))
        with resp:
            raw = resp.read(_MAX_BODY) if method != "HEAD" else b""
            status = getattr(resp, "status", None) or resp.getcode()
            keep = ("content-type", "content-length", "location", "set-cookie", "retry-after")
            header_lines = [f"{k}: {v}" for k, v in resp.headers.items() if k.lower() in keep]
        text = raw.decode("utf-8", errors="replace")
        return f"HTTP {status}\n" + "\n".join(header_lines) + ("\n\n" + text if text else "")

    @kit.tool("internet", title="Download file", open_world=True,
              summary=lambda p: f"Download {p['url']} → {p['save_to']}")
    def download_file(
        url: str,
        save_to: Annotated[str, Field(description="Where to save the file (a file name, or a folder to save it in).")],
        allow_local: Annotated[bool, Field(description="Allow localhost / LAN addresses, e.g. a local dev server.")] = False,
    ) -> str:
        """Download a file from the internet (up to 100 MB). An existing file at the same
        place is only replaced once the download is complete."""
        result = network_ops.download(url, resolve_path(save_to), allow_local=allow_local)
        if "non-public address" in result:
            result += "\nIf this is the user's own local server, call again with allow_local=true."
        return checked(result)
