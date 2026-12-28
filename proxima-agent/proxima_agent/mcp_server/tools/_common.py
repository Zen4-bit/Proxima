"""Path, file text, syntax-check and diff helpers shared by the tools."""
import difflib
import json
import os
import shutil
import subprocess
from typing import NoReturn, Optional

from mcp.server.mcpserver.exceptions import ToolError

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp"}


def fail(message: str) -> NoReturn:
    raise ToolError(message)


def checked(result) -> str:
    """Returns a helper's result, turning its '✗ ...' failure text into an error."""
    text = "" if result is None else str(result)
    head = text.lstrip()
    if head.startswith("✗") or head.startswith("[✗]"):
        fail(head.lstrip("[✗] ").strip() or "The action failed.")
    return text


_OLD_KEYS = ("old_text", "old", "old_string", "oldText", "oldString", "search", "find")
_NEW_KEYS = ("new_text", "new", "new_string", "newText", "newString", "replace", "replacement")


def edit_pairs(edits) -> list[dict]:
    """Normalizes edits to [{"old": ..., "new": ...}], accepting common alternative key names."""
    pairs = []
    for i, edit in enumerate(edits or [], 1):
        if not isinstance(edit, dict):
            fail(f'Edit {i} must be an object like {{"old_text": "...", "new_text": "..."}}.')
        old = next((edit[k] for k in _OLD_KEYS if k in edit), None)
        new = next((edit[k] for k in _NEW_KEYS if k in edit), None)
        if old is None or str(old) == "":
            fail(f"Edit {i} has no old_text (the exact text to replace).")
        if new is None:
            fail(f"Edit {i} has no new_text (use an empty string to delete).")
        pairs.append({"old": str(old), "new": str(new)})
    if not pairs:
        fail("Give at least one edit.")
    return pairs


def resolve_path(path: str) -> str:
    """Expands ~ and environment variables, then makes the path absolute."""
    if not path:
        return os.getcwd()
    expanded = os.path.expandvars(os.path.expanduser(str(path).strip().strip('"')))
    return os.path.abspath(expanded)


def read_text(path: str) -> Optional[str]:
    """A text file's content in its own encoding (UTF-8, UTF-16, Windows code page)."""
    try:
        with open(path, "rb") as f:
            raw = f.read()
    except OSError:
        return None
    from ...tools.coding.file_ops import decode_bytes
    return decode_bytes(raw)[0]


def is_binary(path: str) -> bool:
    try:
        with open(path, "rb") as f:
            head = f.read(8192)
    except OSError:
        return False
    if head.startswith((b"\xff\xfe", b"\xfe\xff")):
        return False  # UTF-16 / UTF-32 text has zero bytes but is text
    return b"\x00" in head


def compact_diff(before: str, after: str, path: str, max_lines: int = 80) -> str:
    """Unified diff of an edit, capped at `max_lines`."""
    lines = list(difflib.unified_diff(
        before.replace("\r\n", "\n").splitlines(),
        after.replace("\r\n", "\n").splitlines(),
        fromfile=os.path.basename(path), tofile=os.path.basename(path),
        lineterm="", n=2,
    ))
    if not lines:
        return "(no change)"
    if len(lines) > max_lines:
        hidden = len(lines) - max_lines
        lines = lines[:max_lines] + [f"... {hidden} more diff lines"]
    return "\n".join(lines)


def quick_check(path: str) -> str:
    ext = os.path.splitext(path)[1].lower()
    try:
        if ext == ".py":
            source = read_text(path)
            if source is None:
                return ""
            try:
                compile(source, path, "exec")
                return "Syntax check: OK"
            except SyntaxError as e:
                return f"Syntax check: ERROR line {e.lineno}: {e.msg}"
        if ext == ".json":
            source = read_text(path)
            if source is None:
                return ""
            try:
                json.loads(source)
                return "JSON check: OK"
            except ValueError as e:
                return f"JSON check: ERROR {e}"
        if ext in (".js", ".cjs", ".mjs") and shutil.which("node"):
            from ...tools.system import proc_tree
            r = proc_tree.run(["node", "--check", path], timeout=20, encoding="utf-8")
            if r.timed_out:
                return ""
            if r.returncode == 0:
                return "Syntax check: OK"
            return "Syntax check: ERROR\n" + (r.stderr or r.stdout).strip()[:1500]
    except (OSError, subprocess.SubprocessError):
        return ""
    return ""


def short(text: str, limit: int = 80) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[: limit - 1] + "…"
