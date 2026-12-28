"""Proxima — AI Agent.
"""
import os as _os

__version__ = "6.0.0"

if _os.name == "nt" and _os.environ.get("PROXIMA_USER_CODE") != "1":
    # Bare program names must not resolve to executables planted in the current folder.
    _os.environ["NoDefaultCurrentDirectoryInExePath"] = "1"
