"""Finds cloudflared, or downloads the official release and verifies it."""
import hashlib
import io
import json
import os
import platform
import shutil
import stat
import subprocess
import tarfile
import time
import urllib.request
from typing import Callable, Optional

from . import LinkError

_RELEASE_API = "https://api.github.com/repos/cloudflare/cloudflared/releases/latest"
_DIRECT = "https://github.com/cloudflare/cloudflared/releases/latest/download/"
_REFRESH_AFTER = 120 * 24 * 3600
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def cloudflared_asset(system: Optional[str] = None, machine: Optional[str] = None) -> Optional[str]:
    system = system or platform.system()
    machine = (machine or platform.machine() or "").lower()
    if system == "Windows":
        return "cloudflared-windows-386.exe" if machine in ("x86", "i386", "i686") else "cloudflared-windows-amd64.exe"
    if system == "Darwin":
        return "cloudflared-darwin-arm64.tgz" if machine in ("arm64", "aarch64") else "cloudflared-darwin-amd64.tgz"
    if system == "Linux":
        return {
            "x86_64": "cloudflared-linux-amd64", "amd64": "cloudflared-linux-amd64",
            "aarch64": "cloudflared-linux-arm64", "arm64": "cloudflared-linux-arm64",
            "armv7l": "cloudflared-linux-armhf", "armv6l": "cloudflared-linux-arm",
            "i386": "cloudflared-linux-386", "i686": "cloudflared-linux-386",
        }.get(machine)
    return None


def _works(path: str) -> bool:
    try:
        out = subprocess.run([path, "--version"], capture_output=True, text=True, errors="replace", timeout=20,
                             stdin=subprocess.DEVNULL, creationflags=_NO_WINDOW)
        return out.returncode == 0 and "cloudflared" in (out.stdout + out.stderr).lower()
    except (OSError, subprocess.SubprocessError):
        return False


def _get(url: str, timeout: float = 30) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "Proxima-Agent", "Accept": "*/*"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        chunks = []
        while True:
            chunk = resp.read(1 << 20)
            if not chunk:
                break
            chunks.append(chunk)
        return b"".join(chunks)


def _release_info(asset: str) -> tuple[str, Optional[str]]:
    """Download URL and expected SHA-256 of `asset`; the SHA-256 is None when unknown."""
    try:
        release = json.loads(_get(_RELEASE_API, timeout=15))
        for item in release.get("assets", []):
            if item.get("name") == asset:
                digest = item.get("digest") or ""
                sha = digest.split(":", 1)[1] if digest.startswith("sha256:") else None
                return item["browser_download_url"], sha
    except (OSError, ValueError, KeyError):
        pass
    return _DIRECT + asset, None


def _extract(asset: str, data: bytes) -> bytes:
    if not asset.endswith(".tgz"):
        return data
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as tar:
        for member in tar.getmembers():
            if member.isfile() and os.path.basename(member.name) == "cloudflared":
                return tar.extractfile(member).read()
    raise LinkError("link_unavailable", "cloudflared missing from archive")


def _download(target: str, asset: str) -> None:
    url, sha = _release_info(asset)
    try:
        data = _get(url, timeout=120)
    except OSError as e:
        raise LinkError("no_internet", f"download failed: {e}") from e
    if sha and hashlib.sha256(data).hexdigest() != sha.lower():
        raise LinkError("link_unavailable", "downloaded file failed its checksum")
    data = _extract(asset, data)
    tmp = target + ".part"
    with open(tmp, "wb") as f:
        f.write(data)
    if os.name != "nt":
        os.chmod(tmp, os.stat(tmp).st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    if not _works(tmp):
        os.remove(tmp)
        raise LinkError("link_unavailable", "downloaded cloudflared does not run")
    os.replace(tmp, target)


def find_cloudflared(bin_dir: str, on_download: Optional[Callable[[], None]] = None) -> str:
    """Path to a working cloudflared, downloading or refreshing it when needed."""
    on_path = shutil.which("cloudflared")
    if on_path and _works(on_path):
        return on_path
    asset = cloudflared_asset()
    if not asset:
        raise LinkError("link_unavailable", f"no cloudflared build for {platform.system()} {platform.machine()}")
    os.makedirs(bin_dir, exist_ok=True)
    target = os.path.join(bin_dir, "cloudflared.exe" if os.name == "nt" else "cloudflared")
    have = os.path.isfile(target) and _works(target)
    if have and time.time() - os.path.getmtime(target) < _REFRESH_AFTER:
        return target
    if on_download and not have:
        on_download()
    try:
        _download(target, asset)
    except (LinkError, OSError):
        if have:
            os.utime(target)
            return target
        raise
    return target


def find_ssh() -> Optional[str]:
    found = shutil.which("ssh")
    if found:
        return found
    if os.name == "nt":
        builtin = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "OpenSSH", "ssh.exe")
        if os.path.isfile(builtin):
            return builtin
    return None
