"""Finds the local Proxima app: the port its REST API listens on and its saved API key."""

import json
import os
import sys
from typing import List, Optional

DEFAULT_PORT = 3210


def _data_dirs() -> List[str]:
    if os.environ.get("PROXIMA_DATA_DIR"):
        return [os.environ["PROXIMA_DATA_DIR"]]
    home = os.environ.get("HOME") or os.path.expanduser("~")
    if sys.platform == "win32":
        base = os.environ.get("APPDATA") or os.path.join(os.environ.get("USERPROFILE", home), "AppData", "Roaming")
    elif sys.platform == "darwin":
        base = os.path.join(home, "Library", "Application Support")
    else:
        base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(home, ".config")
    # Installed builds use "Proxima", development runs use "proxima".
    return [os.path.join(base, "Proxima"), os.path.join(base, "proxima")]


def _read_app_files(filename: str) -> List[dict]:
    """Parsed copies of a file the app writes, newest first."""
    found = []
    for folder in _data_dirs():
        path = os.path.join(folder, filename)
        try:
            found.append((os.path.getmtime(path), path))
        except OSError:
            continue
    found.sort(reverse=True)
    out = []
    for _, path in found:
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            continue
        if isinstance(data, dict):
            out.append(data)
    return out


def discover_rest_port() -> int:
    env_port = os.environ.get("PROXIMA_REST_PORT") or os.environ.get("PROXIMA_PORT")
    if env_port:
        try:
            port = int(env_port)
            if 0 < port <= 65535:
                return port
        except ValueError:
            pass
    for data in _read_app_files("rest-port.json"):
        try:
            port = int(data.get("port", 0))
        except (TypeError, ValueError):
            continue
        if 0 < port <= 65535:
            return port
    return DEFAULT_PORT


def discover_api_key() -> Optional[str]:
    """PROXIMA_API_KEY, else the key the app saved on this computer, else None."""
    key = (os.environ.get("PROXIMA_API_KEY") or "").strip()
    if key:
        return key
    for data in _read_app_files("api-key.json"):
        saved = data.get("key")
        if isinstance(saved, str) and saved.strip():
            return saved.strip()
    return None
