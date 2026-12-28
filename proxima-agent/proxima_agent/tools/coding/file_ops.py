"""File operations that keep each file's encoding, BOM and line endings."""
import codecs
import locale
import os
import shutil
import stat
import threading
from pathlib import Path

from .flex_edit import find_and_replace_flexible, suggest_similar_regions

_BOMS = (
    (codecs.BOM_UTF32_LE, "utf-32-le"),
    (codecs.BOM_UTF32_BE, "utf-32-be"),
    (codecs.BOM_UTF8, "utf-8"),
    (codecs.BOM_UTF16_LE, "utf-16-le"),
    (codecs.BOM_UTF16_BE, "utf-16-be"),
)
_CODEC_NAMES = {"cp1252": "Windows-1252", "latin-1": "Latin-1", "utf-16-le": "UTF-16", "utf-16-be": "UTF-16",
                "utf-32-le": "UTF-32", "utf-32-be": "UTF-32"}

# Per-file locks: concurrent edits of one file would lose each other's changes.
_locks_guard = threading.Lock()
_locks: dict = {}


def _file_lock(path) -> threading.RLock:
    key = os.path.normcase(os.path.abspath(str(path)))
    with _locks_guard:
        lock = _locks.get(key)
        if lock is None:
            lock = _locks[key] = threading.RLock()
        return lock


class FileTextError(ValueError):
    """A file's text could not be read or saved without damaging it."""


class _Text:
    __slots__ = ("text", "codec", "bom", "ending", "certain")

    def __init__(self, text, codec, bom, ending, certain):
        self.text = text          # content with LF line endings
        self.codec = codec
        self.bom = bom
        self.ending = ending      # "\n" or "\r\n"
        self.certain = certain    # False when the encoding was only a guess


def _detect_ending(raw: str) -> str:
    crlf = raw.count("\r\n")
    lf = raw.count("\n") - crlf
    return "\r\n" if crlf > lf else "\n"


def _legacy_codecs() -> list:
    """Windows code page of this computer, then the common Western one."""
    names = []
    try:
        enc = locale.getencoding() if hasattr(locale, "getencoding") else locale.getpreferredencoding(False)
    except Exception:
        enc = None
    for name in (enc, "cp1252"):
        if not name:
            continue
        try:
            norm = codecs.lookup(name).name
        except LookupError:
            continue
        if norm not in ("utf-8", "ascii") and norm not in names:
            names.append(norm)
    return names


def decode_bytes(raw: bytes):
    """(text, codec, bom, certain) for a file's bytes."""
    for bom, codec in _BOMS:
        if raw.startswith(bom):
            try:
                return raw[len(bom):].decode(codec), codec, bom, True
            except UnicodeDecodeError:
                break
    try:
        return raw.decode("utf-8"), "utf-8", b"", True
    except UnicodeDecodeError:
        pass
    for codec in _legacy_codecs():
        try:
            return raw.decode(codec), codec, b"", True
        except UnicodeDecodeError:
            continue
    # latin-1 maps every byte to one character, so untouched bytes round-trip.
    return raw.decode("latin-1"), "latin-1", b"", False


def _load(path) -> _Text:
    with open(path, "rb") as f:
        raw = f.read()
    text, codec, bom, certain = decode_bytes(raw)
    ending = _detect_ending(text)
    return _Text(text.replace("\r\n", "\n").replace("\r", "\n"), codec, bom, ending, certain)


def _encode(info: _Text, content: str):
    """Bytes to save and a note when the file had to change encoding."""
    out = content.replace("\n", "\r\n") if info.ending == "\r\n" else content
    try:
        return info.bom + out.encode(info.codec), ""
    except UnicodeEncodeError:
        pass
    name = _CODEC_NAMES.get(info.codec, info.codec)
    if info.certain:
        # The decoding was certain, so re-encoding all of it as UTF-8 is lossless.
        return out.encode("utf-8"), f" (the file was {name} text and is now saved as UTF-8, so the new characters fit)"
    bad = sorted({ch for ch in content if not _encodable(ch, info.codec)})[:8]
    raise FileTextError(
        f"This file uses an older text encoding that cannot hold {', '.join(repr(c) for c in bad)}, "
        "and converting it could damage its existing text. Use plain characters instead."
    )


def _encodable(ch: str, codec: str) -> bool:
    try:
        ch.encode(codec)
        return True
    except UnicodeEncodeError:
        return False


def _read_for_edit(path: str):
    """Returns content normalized to LF and original line ending style."""
    info = _load(path)
    return info.text, info.ending


def _drop_bytecode(target: str) -> None:
    """Removes the file's .pyc caches: pyc checks only the size and whole-second mtime."""
    folder, name = os.path.split(target)
    stem, ext = os.path.splitext(name)
    if ext.lower() not in (".py", ".pyw"):
        return
    cache = os.path.join(folder, "__pycache__")
    try:
        entries = os.listdir(cache)
    except OSError:
        return
    for entry in entries:
        if entry.startswith(stem + ".") and entry.endswith(".pyc"):
            try:
                os.unlink(os.path.join(cache, entry))
            except OSError:
                pass


def _atomic_write(path, content, encoding: str = "utf-8") -> None:
    """Atomic write via a same-folder temp file (keeps permissions); in place if replacing fails."""
    import tempfile as _tf
    target = os.path.realpath(str(path))
    data = content if isinstance(content, (bytes, bytearray)) else str(content).encode(encoding)
    directory = os.path.dirname(target) or "."
    try:
        mode = stat.S_IMODE(os.stat(target).st_mode)
    except OSError:
        mode = None
    fd, tmp = _tf.mkstemp(dir=directory, prefix=".proxima-", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        if mode is not None:
            try:
                os.chmod(tmp, mode)
            except OSError:
                pass
        try:
            os.replace(tmp, target)
        except PermissionError:
            # Windows: the file is open elsewhere and cannot be replaced, so write in place.
            with open(target, "r+b") as f:
                f.write(data)
                f.truncate()
            os.unlink(tmp)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    _drop_bytecode(target)


def _save(path, info: _Text, content: str) -> str:
    data, note = _encode(info, content)
    _atomic_write(path, data)
    return note


def _write_preserving(path: str, content: str, ending: str):
    """Writes content preserving line endings atomically."""
    if ending == "\r\n":
        content = content.replace("\n", "\r\n")
    _atomic_write(path, content)


def read_file(path, start=None, end=None, encoding="utf-8", raw=False):
    """Reads file contents, optionally returning a specific line range."""
    path = str(Path(path).resolve())
    try:
        if encoding and encoding.lower().replace("_", "-") not in ("utf-8", "utf8"):
            with open(path, "r", encoding=encoding, errors="replace") as f:
                text = f.read()
        else:
            text = _load(path).text
    except OSError as e:
        return f"✗ Cannot read {path}: {e}"
    lines = text.splitlines(keepends=True)

    total = len(lines)
    if start is not None or end is not None:
        s = max(1, start or 1) - 1
        e = min(total, end or total)
        selected = lines[s:e]
        if raw:
            return "".join(selected)
        result = ""
        for i, line in enumerate(selected, s + 1):
            result += f"{i:4d} | {line}"
        return result

    if raw:
        return text

    result = ""
    for i, line in enumerate(lines, 1):
        result += f"{i:4d} | {line}"
    return result


def read_file_raw(path, encoding="utf-8"):
    """Reads raw file content without line numbers."""
    return read_file(path, encoding=encoding, raw=True)


def write_file(path, content, encoding="utf-8"):
    """Creates or overwrites a file with target content."""
    path = Path(path).resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    normalized = content.replace("\r\n", "\n").replace("\r", "\n")
    with _file_lock(path):
        note = ""
        if path.exists():
            try:
                info = _load(path)
            except OSError:
                info = _Text("", "utf-8", b"", "\n", True)
            try:
                note = _save(path, info, normalized)
            except FileTextError as e:
                return f"✗ {e}"
        else:
            _atomic_write(path, normalized, encoding)
    return f"✓ Written: {path} ({len(content)} chars){note}"


def edit_file(path, old, new, count=1):
    """Replaces target text in a file using exact or flexible matching."""
    path = str(Path(path).resolve())
    with _file_lock(path):
        info = _load(path)
        content = info.text
        old = old.replace("\r\n", "\n").replace("\r", "\n")
        new = new.replace("\r\n", "\n").replace("\r", "\n")

        occurrences = content.count(old) if old else 0

        if occurrences > 0:
            if count == 0:
                new_content = content.replace(old, new)
                replaced = occurrences
            else:
                new_content = content.replace(old, new, count)
                replaced = min(count, occurrences)
            try:
                note = _save(path, info, new_content)
            except FileTextError as e:
                return f"✗ {e}"
            return f"✓ Replaced {replaced} occurrence(s) in {path}{note}"

        new_content, match_count, method, error = find_and_replace_flexible(
            content, old, new, all_occurrences=(count == 0)
        )

        if match_count == 0:
            hint = suggest_similar_regions(error, match_count, old, content)
            reason = error or "no match"
            return f"✗ Not found: '{old[:80]}' in {path} ({reason}){hint}"

        try:
            note = _save(path, info, new_content)
        except FileTextError as e:
            return f"✗ {e}"
        return (
            f"✓ Replaced {match_count} occurrence(s) in {path} "
            f"(flexible match: {method}){note}"
        )


def insert_lines(path, line_num, content):
    """Inserts content at a specific line number."""
    path = str(Path(path).resolve())
    with _file_lock(path):
        info = _load(path)
        lines = info.text.splitlines(keepends=True)

        idx = max(0, min(line_num - 1, len(lines)))
        if idx > 0 and not lines[idx - 1].endswith("\n"):
            lines[idx - 1] += "\n"
        new_lines = content.replace("\r\n", "\n").splitlines() if isinstance(content, str) else list(content)
        for i, line in enumerate(new_lines):
            if not line.endswith("\n"):
                line += "\n"
            lines.insert(idx + i, line)

        try:
            note = _save(path, info, "".join(lines))
        except FileTextError as e:
            return f"✗ {e}"
    return f"✓ Inserted {len(new_lines)} lines at line {line_num} in {path}{note}"


def delete_lines(path, start, end):
    """Deletes a line range from a file."""
    path = str(Path(path).resolve())
    with _file_lock(path):
        info = _load(path)
        lines = info.text.splitlines(keepends=True)

        s = max(0, start - 1)
        e = min(len(lines), end)
        deleted = lines[s:e]
        del lines[s:e]

        try:
            note = _save(path, info, "".join(lines))
        except FileTextError as e:
            return f"✗ {e}"
    return f"✓ Deleted lines {start}-{end} ({len(deleted)} lines) from {path}{note}"


def append_file(path, content):
    """Appends content to the end of a file."""
    path = Path(path).resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    normalized = content.replace("\r\n", "\n").replace("\r", "\n")
    with _file_lock(path):
        if not path.exists():
            _atomic_write(path, normalized)
            return f"✓ Appended to {path}"
        info = _load(path)
        try:
            note = _save(path, info, info.text + normalized)
        except FileTextError as e:
            return f"✗ {e}"
    return f"✓ Appended to {path}{note}"


def patch_file(path, edits):
    """Applies multiple edits to a file: all of them or none."""
    path = str(Path(path).resolve())
    with _file_lock(path):
        info = _load(path)
        content = info.text

        results = []
        failed = False
        for edit in edits:
            old = edit["old"].replace("\r\n", "\n").replace("\r", "\n")
            new = edit["new"].replace("\r\n", "\n").replace("\r", "\n")

            if old and old in content:
                content = content.replace(old, new, 1)
                results.append(f"✓ '{old[:40]}' → '{new[:40]}'")
                continue

            new_content, match_count, method, error = find_and_replace_flexible(
                content, old, new, all_occurrences=False
            )
            if match_count > 0:
                content = new_content
                results.append(f"✓ '{old[:40]}' → '{new[:40]}' (flexible: {method})")
            else:
                failed = True
                reason = error or "no match"
                hint = suggest_similar_regions(error, match_count, old, content)
                results.append(f"✗ Not found: '{old[:40]}' ({reason}){hint}")

        if not failed:
            try:
                note = _save(path, info, content)
            except FileTextError as e:
                return f"✗ {e}"
            if note:
                results.append(note.strip(" ()"))
    return "\n".join(results)


def copy_file(src, dst, overwrite=False):
    """Copies a file or directory; replaces an existing destination only if `overwrite`."""
    src, dst = str(Path(src).resolve()), str(Path(dst).resolve())
    try:
        if os.path.isdir(src):
            if os.path.exists(dst) and not overwrite:
                return (f"✗ Destination already exists: {dst}. Pick another name, or pass "
                        "overwrite=true to copy into it and replace files with the same names.")
            shutil.copytree(src, dst, dirs_exist_ok=True)
        else:
            target = os.path.join(dst, os.path.basename(src)) if os.path.isdir(dst) else dst
            if os.path.exists(target) and not overwrite:
                return (f"✗ Destination already exists: {target}. Pick another name, or pass "
                        "overwrite=true to replace it.")
            Path(target).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, target)
            dst = target
    except (OSError, shutil.Error) as e:
        return f"✗ Copy failed: {src} → {dst}: {e}"
    return f"✓ Copied: {src} → {dst}"


def move_file(src, dst):
    """Moves or renames a file or directory."""
    src, dst = str(Path(src).resolve()), str(Path(dst).resolve())
    try:
        Path(dst).parent.mkdir(parents=True, exist_ok=True)
        shutil.move(src, dst)
    except (OSError, shutil.Error) as e:
        return f"✗ Move failed: {src} → {dst}: {e}"
    return f"✓ Moved: {src} → {dst}"
