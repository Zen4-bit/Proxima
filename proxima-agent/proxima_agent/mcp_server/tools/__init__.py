"""Proxima — Remote Agent Tool Groups."""
from . import ai, browser, code, desktop, files, git, internet, memory, python, screen, system, terminal

_GROUPS = (system, files, code, git, terminal, python, browser, desktop, screen, internet, memory, ai)


def register_all(kit) -> None:
    for group in _GROUPS:
        group.register(kit)
