"""NAT-PMP port mapping (RFC 6886), the fallback for routers without UPnP."""
import ipaddress
import socket
import struct
from typing import Optional

from . import PortMapError

_PORT = 5351
_TRIES = (0.25, 0.5, 1.0, 2.0)


class NatPmpError(PortMapError):
    pass


class NatPmpGateway:
    kind = "natpmp"

    def __init__(self, gateway_ip: str, local_ip: str):
        self.gateway_ip = gateway_ip
        self.local_ip = local_ip
        self._mapped: dict[int, int] = {}

    def _ask(self, payload: bytes, expect_op: int, size: int) -> bytes:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            for wait in _TRIES:
                sock.settimeout(wait)
                try:
                    sock.sendto(payload, (self.gateway_ip, _PORT))
                    data, addr = sock.recvfrom(64)
                except socket.timeout:
                    continue
                except OSError as e:
                    raise NatPmpError(f"NAT-PMP failed: {e}") from e
                if addr[0] != self.gateway_ip or len(data) < size or data[1] != expect_op:
                    continue
                result = struct.unpack("!H", data[2:4])[0]
                if result != 0:
                    raise NatPmpError(f"NAT-PMP result code {result}")
                return data
        raise NatPmpError("NAT-PMP: no answer from router")

    def external_ip(self) -> Optional[str]:
        try:
            data = self._ask(b"\x00\x00", 128, 12)
        except NatPmpError:
            return None
        return str(ipaddress.IPv4Address(data[8:12]))

    def add(self, external_port: int, internal_port: int, description: str = "",
            lease_seconds: int = 3600, protocol: str = "TCP") -> int:
        """Maps a port; returns the outside port the router actually gave."""
        op = 2 if protocol == "TCP" else 1
        payload = struct.pack("!BBHHHI", 0, op, 0, internal_port, external_port, max(60, lease_seconds or 3600))
        data = self._ask(payload, 128 + op, 16)
        _, _, _, _, got_internal, got_external, _lifetime = struct.unpack("!BBHIHHI", data[:16])
        if got_internal != internal_port:
            raise NatPmpError("NAT-PMP mapped a different internal port")
        self._mapped[got_external] = internal_port
        return got_external

    def remove(self, external_port: int, protocol: str = "TCP") -> None:
        internal = self._mapped.pop(external_port, None)
        if internal is None:
            return
        op = 2 if protocol == "TCP" else 1
        try:
            self._ask(struct.pack("!BBHHHI", 0, op, 0, internal, 0, 0), 128 + op, 16)
        except NatPmpError:
            pass


def discover(gateway_ip: Optional[str], local_ip: Optional[str]) -> Optional[NatPmpGateway]:
    if not gateway_ip or not local_ip:
        return None
    gw = NatPmpGateway(gateway_ip, local_ip)
    return gw if gw.external_ip() else None
