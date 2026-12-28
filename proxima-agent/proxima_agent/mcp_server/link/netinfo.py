"""Local and public IP addresses and the default gateway."""
import ipaddress
import platform
import re
import socket
import subprocess
import urllib.request
from typing import Optional

_IPV4_SERVICES = (
    "https://api.ipify.org",
    "https://ipv4.icanhazip.com",
    "https://checkip.amazonaws.com",
)
_CGNAT = ipaddress.ip_network("100.64.0.0/10")


def local_ipv4(target: str = "8.8.8.8") -> Optional[str]:
    """Address of the network card used to reach `target` (no packet is sent)."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect((target, 53))
            return s.getsockname()[0]
    except OSError:
        return None


def is_public_ipv4(value: str) -> bool:
    try:
        ip = ipaddress.IPv4Address(value)
    except ValueError:
        return False
    return ip.is_global and ip not in _CGNAT


def public_ipv4(timeout: float = 6.0) -> Optional[str]:
    for url in _IPV4_SERVICES:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Proxima-Agent"})
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                value = resp.read(64).decode("ascii", errors="ignore").strip()
            ipaddress.IPv4Address(value)
            return value
        except (OSError, ValueError):
            continue
    return None


_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

# IsDnsEligible is false for temporary (privacy) IPv6 addresses on Windows.
_PS_STABLE_V6 = (
    "$ErrorActionPreference='SilentlyContinue';"
    "[System.Net.NetworkInformation.NetworkInterface]::GetAllNetworkInterfaces() |"
    " Where-Object { $_.OperationalStatus -eq 'Up' } |"
    " ForEach-Object { $_.GetIPProperties().UnicastAddresses } |"
    " Where-Object { $_.Address.AddressFamily -eq 'InterNetworkV6' -and $_.IsDnsEligible } |"
    " ForEach-Object { $_.Address.IPAddressToString }"
)


def _run(args: list[str], timeout: float = 10) -> str:
    try:
        return subprocess.run(args, capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL,
                              encoding="utf-8", errors="replace", creationflags=_NO_WINDOW).stdout or ""
    except (OSError, subprocess.SubprocessError):
        return ""


def _stable_ipv6_candidates() -> list[str]:
    system = platform.system()
    try:
        if system == "Windows":
            found = [line.strip() for line in _run(["powershell", "-NoProfile", "-NonInteractive", "-Command",
                                                    _PS_STABLE_V6]).splitlines() if line.strip()]
            if found:
                return found
            out = _run(["netsh", "interface", "ipv6", "show", "addresses"])
            return [line.split()[-1] for line in out.splitlines()
                    if len(line.split()) >= 5 and line.split()[0].lower() in ("public", "manual", "dhcp")]
        if system == "Darwin":
            out = subprocess.run(["ifconfig"], capture_output=True, text=True, errors="replace", timeout=10).stdout
            return [m.group(1) for line in out.splitlines()
                    if "inet6" in line and "temporary" not in line and "deprecated" not in line
                    for m in [re.search(r"inet6\s+([0-9a-fA-F:]+)", line)] if m]
        out = subprocess.run(["ip", "-6", "addr", "show", "scope", "global"], capture_output=True,
                             text=True, errors="replace", timeout=10).stdout
        return [m.group(1) for line in out.splitlines()
                if "inet6" in line and "temporary" not in line and "deprecated" not in line
                for m in [re.search(r"inet6\s+([0-9a-fA-F:]+)", line)] if m]
    except (OSError, subprocess.SubprocessError):
        return []


def stable_public_ipv6() -> Optional[str]:
    """A global IPv6 address of this computer that does not rotate daily."""
    for value in _stable_ipv6_candidates():
        try:
            ip = ipaddress.IPv6Address(value.split("%")[0])
        except ValueError:
            continue
        if ip.is_global and not ip.teredo and not ip.sixtofour:
            return str(ip)
    return None


def default_gateway() -> Optional[str]:
    system = platform.system()
    candidates: list[str] = []
    if system == "Windows":
        out = _run(["powershell", "-NoProfile", "-NonInteractive", "-Command",
                    "(Get-NetRoute -DestinationPrefix '0.0.0.0/0' -ErrorAction SilentlyContinue |"
                    " Sort-Object RouteMetric | Select-Object -ExpandProperty NextHop)"])
        candidates += out.split()
        if not candidates:
            candidates += re.findall(r"^\s*0\.0\.0\.0\s+0\.0\.0\.0\s+(\d+\.\d+\.\d+\.\d+)", _run(["route", "print", "-4"]),
                                     re.MULTILINE)
    elif system == "Darwin":
        candidates += re.findall(r"gateway:\s*(\d+\.\d+\.\d+\.\d+)", _run(["route", "-n", "get", "default"]))
    else:
        candidates += re.findall(r"default via (\d+\.\d+\.\d+\.\d+)", _run(["ip", "-4", "route", "show", "default"]))
    for value in candidates:
        try:
            ip = ipaddress.IPv4Address(value)
        except ValueError:
            continue
        if ip.is_private and not ip.is_unspecified:
            return value
    local = local_ipv4()
    if local and ipaddress.IPv4Address(local).is_private:
        return ".".join(local.split(".")[:3] + ["1"])
    return None


def host_for_url(ip: str) -> str:
    return f"[{ip}]" if ":" in ip else ip
