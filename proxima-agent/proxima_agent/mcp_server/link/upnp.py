"""UPnP IGD port mapping on the local router."""
import re
import socket
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from typing import Optional

from . import PortMapError

_SSDP_ADDR = ("239.255.255.250", 1900)
_SEARCH_TARGETS = (
    "urn:schemas-upnp-org:device:InternetGatewayDevice:2",
    "urn:schemas-upnp-org:device:InternetGatewayDevice:1",
    "urn:schemas-upnp-org:service:WANIPConnection:2",
    "urn:schemas-upnp-org:service:WANIPConnection:1",
    "urn:schemas-upnp-org:service:WANPPPConnection:1",
)
_SERVICE_RX = re.compile(r"urn:schemas-upnp-org:service:WAN(IP|PPP)Connection:\d")


class UpnpError(PortMapError):
    pass


def _soap_value(xml_text: str, tag: str) -> Optional[str]:
    m = re.search(rf"<(?:\w+:)?{tag}>([^<]*)</(?:\w+:)?{tag}>", xml_text)
    return m.group(1).strip() if m else None


class Gateway:
    kind = "upnp"

    def __init__(self, control_url: str, service_type: str, local_ip: str):
        self.control_url = control_url
        self.service_type = service_type
        self.local_ip = local_ip

    def _call(self, action: str, args: dict, timeout: float = 6.0) -> str:
        body_args = "".join(f"<{k}>{v}</{k}>" for k, v in args.items())
        envelope = (
            '<?xml version="1.0"?>'
            '<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" '
            's:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/"><s:Body>'
            f'<u:{action} xmlns:u="{self.service_type}">{body_args}</u:{action}>'
            "</s:Body></s:Envelope>"
        ).encode("utf-8")
        req = urllib.request.Request(self.control_url, data=envelope, method="POST", headers={
            "Content-Type": 'text/xml; charset="utf-8"',
            "SOAPAction": f'"{self.service_type}#{action}"',
        })
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as e:
            detail = e.read().decode("utf-8", errors="replace")
            code = _soap_value(detail, "errorCode") or str(e.code)
            desc = _soap_value(detail, "errorDescription") or ""
            raise UpnpError(f"{action} failed: {code} {desc}".strip()) from e
        except OSError as e:
            raise UpnpError(f"{action} failed: {e}") from e

    def external_ip(self) -> Optional[str]:
        try:
            return _soap_value(self._call("GetExternalIPAddress", {}), "NewExternalIPAddress")
        except UpnpError:
            return None

    def mapping(self, external_port: int, protocol: str = "TCP") -> Optional[dict]:
        try:
            xml = self._call("GetSpecificPortMappingEntry", {
                "NewRemoteHost": "", "NewExternalPort": external_port, "NewProtocol": protocol,
            })
        except UpnpError:
            return None
        return {"client": _soap_value(xml, "NewInternalClient"),
                "port": int(_soap_value(xml, "NewInternalPort") or 0)}

    def add(self, external_port: int, internal_port: int, description: str,
            lease_seconds: int = 3600, protocol: str = "TCP") -> int:
        """Maps external_port to this computer; returns the outside port used."""
        existing = self.mapping(external_port, protocol)
        if existing and existing["client"] and existing["client"] != self.local_ip:
            raise UpnpError(f"port {external_port} already forwarded to {existing['client']}")
        args = {
            "NewRemoteHost": "", "NewExternalPort": external_port, "NewProtocol": protocol,
            "NewInternalPort": internal_port, "NewInternalClient": self.local_ip,
            "NewEnabled": 1, "NewPortMappingDescription": description,
        }
        try:
            self._call("AddPortMapping", {**args, "NewLeaseDuration": lease_seconds})
            return external_port
        except UpnpError as first:
            if lease_seconds == 0:
                raise
            # Some routers only accept permanent leases (error 725).
            try:
                self._call("AddPortMapping", {**args, "NewLeaseDuration": 0})
                return external_port
            except UpnpError:
                raise first

    def remove(self, external_port: int, protocol: str = "TCP") -> None:
        try:
            self._call("DeletePortMapping", {"NewRemoteHost": "", "NewExternalPort": external_port,
                                             "NewProtocol": protocol})
        except UpnpError:
            pass


def _ssdp_locations(timeout: float, local_ip: Optional[str]) -> list[str]:
    found: list[str] = []
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP) as sock:
        sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 2)
        if local_ip:
            # Send on the LAN adapter, not a VPN or virtual adapter.
            try:
                sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(local_ip))
                sock.bind((local_ip, 0))
            except OSError:
                pass
        sock.settimeout(0.5)
        for st in _SEARCH_TARGETS:
            msg = ("M-SEARCH * HTTP/1.1\r\nHOST: 239.255.255.250:1900\r\n"
                   f'MAN: "ssdp:discover"\r\nMX: 2\r\nST: {st}\r\n\r\n').encode()
            try:
                sock.sendto(msg, _SSDP_ADDR)
            except OSError:
                continue
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                data, _ = sock.recvfrom(4096)
            except socket.timeout:
                continue
            except OSError:
                break
            m = re.search(rb"(?im)^location:\s*(\S+)", data)
            if m:
                loc = m.group(1).decode("ascii", errors="ignore")
                if loc not in found:
                    found.append(loc)
    return found


def _service_from_description(location: str) -> Optional[tuple[str, str]]:
    try:
        with urllib.request.urlopen(location, timeout=5) as resp:
            xml = resp.read()
        root = ET.fromstring(xml)
    except (OSError, ET.ParseError):
        return None
    ns = {"d": root.tag.split("}")[0].strip("{")} if root.tag.startswith("{") else {}
    prefix = "d:" if ns else ""
    base = root.findtext(f"{prefix}URLBase", namespaces=ns) or location
    for service in root.iter(f"{{{ns['d']}}}service" if ns else "service"):
        stype = service.findtext(f"{prefix}serviceType", namespaces=ns) or ""
        if _SERVICE_RX.match(stype):
            control = service.findtext(f"{prefix}controlURL", namespaces=ns) or ""
            return urllib.parse.urljoin(base, control), stype
    return None


def discover(timeout: float = 3.0, local_ip: Optional[str] = None, attempts: int = 2) -> Optional[Gateway]:
    for _ in range(attempts):
        gateway = _discover_once(timeout, local_ip)
        if gateway:
            return gateway
    return None


def _discover_once(timeout: float, local_ip: Optional[str]) -> Optional[Gateway]:
    for location in _ssdp_locations(timeout, local_ip):
        svc = _service_from_description(location)
        if not svc:
            continue
        control_url, service_type = svc
        host = urllib.parse.urlparse(control_url).hostname
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                s.connect((host, 1900))
                local_ip = s.getsockname()[0]
        except OSError:
            continue
        gateway = Gateway(control_url, service_type, local_ip)
        if "WANIPConnection" in service_type or gateway.external_ip():
            return gateway
    return None
