"""Moves files to the Recycle Bin / Trash."""
import datetime
import os
import platform
import shutil
import urllib.parse

_OS = platform.system()


def _unique(target: str) -> str:
    base, ext = os.path.splitext(target)
    n = 1
    while os.path.exists(target):
        target = f"{base} ({n}){ext}"
        n += 1
    return target


def _windows_trash(path: str) -> bool:
    import ctypes
    from ctypes import wintypes

    class SHFILEOPSTRUCTW(ctypes.Structure):
        _fields_ = [
            ("hwnd", wintypes.HWND), ("wFunc", wintypes.UINT),
            ("pFrom", wintypes.LPCWSTR), ("pTo", wintypes.LPCWSTR),
            ("fFlags", ctypes.c_uint16), ("fAnyOperationsAborted", wintypes.BOOL),
            ("hNameMappings", ctypes.c_void_p), ("lpszProgressTitle", wintypes.LPCWSTR),
        ]

    fo_delete = 3
    flags = 0x40 | 0x10 | 0x04 | 0x400  # FOF_ALLOWUNDO | FOF_NOCONFIRMATION | FOF_SILENT | FOF_NOERRORUI
    op = SHFILEOPSTRUCTW(None, fo_delete, path + "\0", None, flags, False, None, None)
    result = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))
    return result == 0 and not op.fAnyOperationsAborted and not os.path.exists(path)


def _mac_trash(path: str) -> bool:
    trash = os.path.expanduser("~/.Trash")
    os.makedirs(trash, exist_ok=True)
    shutil.move(path, _unique(os.path.join(trash, os.path.basename(path))))
    return True


def _linux_trash(path: str) -> bool:
    root = os.path.join(os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share"), "Trash")
    files_dir = os.path.join(root, "files")
    info_dir = os.path.join(root, "info")
    os.makedirs(files_dir, exist_ok=True)
    os.makedirs(info_dir, exist_ok=True)
    target = _unique(os.path.join(files_dir, os.path.basename(path)))
    name = os.path.basename(target)
    stamp = datetime.datetime.now().strftime("%Y-%m-%dT%H:%M:%S")
    with open(os.path.join(info_dir, name + ".trashinfo"), "w", encoding="utf-8") as f:
        f.write(f"[Trash Info]\nPath={urllib.parse.quote(path)}\nDeletionDate={stamp}\n")
    shutil.move(path, target)
    return True


def move_to_trash(path: str) -> bool:
    """Returns True when the item went to the Recycle Bin / Trash."""
    try:
        if _OS == "Windows":
            return _windows_trash(path)
        if _OS == "Darwin":
            return _mac_trash(path)
        return _linux_trash(path)
    except Exception:
        return False
