"""File tools: read, search, create, edit, move and delete."""
import os
import shutil
from typing import Annotated, Optional

from mcp.server.mcpserver import Image
from pydantic import Field

from ...tools.coding import file_ops, search_ops
from ..policy import make_risks
from ._common import (IMAGE_EXTS, checked, compact_diff, edit_pairs, fail, is_binary, quick_check,
                      read_text, resolve_path, short)
from ._trash import move_to_trash

_MAX_IMAGE_BYTES = 8 * 1024 * 1024


def _edits_details(edits) -> str:
    try:
        pairs = edit_pairs(edits)
    except Exception:
        return str(edits)
    return "\n\n".join(f"Change {i}:\n- {e['old']}\n+ {e['new']}" for i, e in enumerate(pairs, 1))


def _replace_preview(p: dict) -> str:
    if not p.get("apply"):
        return ""
    try:
        preview = search_ops.find_replace(p["query"], p["replacement"], path=resolve_path(p.get("path") or "."),
                                          include=p.get("include"), regex=p.get("regex", False), dry_run=True)
    except Exception:
        preview = ""
    head = f"Replace:\n{p['query']}\n\nWith:\n{p['replacement']}"
    return head + ("\n\n" + preview.replace("DRY RUN — pass dry_run=False to apply. ", "") if preview else "")


def _edit_report(path: str, before: str, message: str) -> str:
    after = read_text(path) or ""
    parts = [message, compact_diff(before, after, path)]
    check = quick_check(path)
    if check:
        parts.append(check)
    return "\n".join(parts)


def register(kit) -> None:
    @kit.tool("read_files", title="Read file", read_only=True,
              summary=lambda p: f"Read {p['path']}")
    def read_file(
        path: Annotated[str, Field(description="File path. Relative paths use the working folder.")],
        start_line: Annotated[Optional[int], Field(description="First line to read (1-based).")] = None,
        end_line: Annotated[Optional[int], Field(description="Last line to read (inclusive).")] = None,
        line_numbers: Annotated[bool, Field(description="Prefix each line with its number.")] = True,
    ):
        """Read a text file, optionally only a line range. Images (png, jpg, gif, webp)
        are returned as images you can see. Use read_files to read several files at once."""
        full = resolve_path(path)
        if not os.path.exists(full):
            fail(f"Not found: {full}")
        if os.path.isdir(full):
            fail(f"{full} is a folder. Use list_folder instead.")
        ext = os.path.splitext(full)[1].lower()
        if ext in IMAGE_EXTS:
            if os.path.getsize(full) > _MAX_IMAGE_BYTES:
                fail(f"Image is too large to send ({os.path.getsize(full):,} bytes): {full}")
            return [f"Image: {full}", Image(path=full)]
        if is_binary(full):
            fail(f"Binary file ({os.path.getsize(full):,} bytes), not shown as text: {full}")
        return checked(file_ops.read_file(full, start=start_line, end=end_line, raw=not line_numbers))

    @kit.tool("read_files", title="Read several files", read_only=True,
              summary=lambda p: f"Read {len(p['paths'])} files")
    def read_files(
        paths: Annotated[list[str], Field(description="File paths to read in one go.")],
        max_chars_each: Annotated[int, Field(description="Cut each file after this many characters.")] = 20000,
    ) -> str:
        """Read many text files in one call. Faster than calling read_file again and again."""
        out = []
        for p in paths[:50]:
            full = resolve_path(p)
            if not os.path.isfile(full):
                out.append(f"===== {full}\nNot found")
                continue
            if is_binary(full):
                out.append(f"===== {full}\nBinary file, skipped")
                continue
            text = file_ops.read_file(full)
            if len(text) > max_chars_each:
                text = text[:max_chars_each] + "\n... (cut, file has more; use read_file with a line range)"
            out.append(f"===== {full}\n{text}")
        return "\n\n".join(out)

    @kit.tool("read_files", title="List folder", read_only=True,
              summary=lambda p: f"List {p.get('path') or 'working folder'}")
    def list_folder(
        path: Annotated[str, Field(description="Folder to list.")] = ".",
        depth: Annotated[int, Field(description="1 lists direct children; higher shows a tree.")] = 1,
        show_files: Annotated[bool, Field(description="Include files, not only folders.")] = True,
    ) -> str:
        """List a folder's contents with sizes. Set depth above 1 to see a tree
        (skips node_modules, .git, venv and build folders)."""
        full = resolve_path(path)
        if not os.path.isdir(full):
            fail(f"Not a folder: {full}")
        if depth <= 1 and show_files:
            return search_ops.list_dir(full)
        return search_ops.dir_tree(full, depth=max(1, depth), show_files=show_files)

    @kit.tool("read_files", title="File info", read_only=True,
              summary=lambda p: f"Info for {p['path']}")
    def file_info(path: Annotated[str, Field(description="File or folder path.")]) -> str:
        """Size, line count and dates of a file, or totals for a folder."""
        full = resolve_path(path)
        if not os.path.exists(full):
            fail(f"Not found: {full}")
        return search_ops.file_stats(full)

    @kit.tool("read_files", title="Search in files", read_only=True,
              summary=lambda p: f"Search '{short(p['query'], 40)}' in {p.get('path') or '.'}")
    def search_in_files(
        query: Annotated[str, Field(description="Text to find (case-insensitive), or a regex if regex=true.")],
        path: Annotated[str, Field(description="Folder or file to search.")] = ".",
        regex: bool = False,
        include: Annotated[Optional[list[str]], Field(description="Only these file patterns, e.g. ['*.py'].")] = None,
        context_lines: int = 2,
        max_results: int = 50,
    ) -> str:
        """Search text across files (like grep) with surrounding lines. Skips
        node_modules, .git, venv, dist and build."""
        return checked(search_ops.search_text(query, path=resolve_path(path), regex=regex, context=context_lines,
                                              max_results=max_results, include=include))

    @kit.tool("read_files", title="Find files", read_only=True,
              summary=lambda p: f"Find {p['pattern']}")
    def find_files(
        pattern: Annotated[str, Field(description="Glob pattern, e.g. '**/*.ts' or 'src/*.py'.")],
        path: Annotated[str, Field(description="Folder to search from.")] = ".",
    ) -> str:
        """Find files by name pattern. Use '**/' to search sub-folders."""
        return checked(search_ops.glob_files(pattern, path=resolve_path(path)))

    @kit.tool("edit_files", title="Write file", summary=lambda p: f"Write {p['path']}",
              details=lambda p: p["content"])
    def write_file(
        path: Annotated[str, Field(description="File to create or overwrite.")],
        content: Annotated[str, Field(description="Full new file content.")],
    ) -> str:
        """Create a file or replace its whole content. Missing folders are created.
        For small changes to an existing file use edit_file instead."""
        full = resolve_path(path)
        if os.path.isdir(full):
            fail(f"{full} is a folder.")
        before = read_text(full) or ""
        msg = checked(file_ops.write_file(full, content))
        if before:
            return _edit_report(full, before, msg)
        check = quick_check(full)
        return f"{msg}\n{check}" if check else msg

    @kit.tool("edit_files", title="Edit file", summary=lambda p: f"Edit {p['path']}",
              details=lambda p: f"- {p['old_text']}\n+ {p['new_text']}")
    def edit_file(
        path: Annotated[str, Field(description="File to edit.")],
        old_text: Annotated[str, Field(description="Exact text to replace. Include a few lines of context so it is unique.")],
        new_text: Annotated[str, Field(description="Replacement text.")],
        replace_all: Annotated[bool, Field(description="Replace every match instead of the first.")] = False,
    ) -> str:
        """Replace text in a file. Small whitespace or indentation differences are
        tolerated. Returns a diff of the change and a quick syntax check."""
        full = resolve_path(path)
        before = read_text(full)
        if before is None:
            fail(f"Not found: {full}")
        if not old_text:
            fail("old_text is empty. Give the exact text to replace.")
        msg = checked(file_ops.edit_file(full, old_text, new_text, count=0 if replace_all else 1))
        return _edit_report(full, before, msg)

    @kit.tool("edit_files", title="Edit file in several places", summary=lambda p: f"Edit {p['path']} ({len(p['edits'])} changes)",
              details=lambda p: _edits_details(p["edits"]))
    def multi_edit(
        path: Annotated[str, Field(description="File to edit.")],
        edits: Annotated[list[dict], Field(description='List of {"old_text": exact text, "new_text": replacement}, applied in order.')],
    ) -> str:
        """Apply several replacements to one file in a single call. Either every change
        applies or none does. Returns the result of each change, a diff and a quick
        syntax check."""
        full = resolve_path(path)
        before = read_text(full)
        if before is None:
            fail(f"Not found: {full}")
        pairs = edit_pairs(edits)
        with open(full, "rb") as f:
            original = f.read()
        msg = file_ops.patch_file(full, pairs)
        if any(line.lstrip().startswith("✗") for line in msg.splitlines()):
            with open(full, "wb") as f:
                f.write(original)
            fail("No changes were made, because not every edit matched:\n" + msg)
        return _edit_report(full, before, msg)

    @kit.tool("edit_files", title="Insert lines", summary=lambda p: f"Insert into {p['path']} at line {p['line']}",
              details=lambda p: p["text"])
    def insert_lines(
        path: str,
        line: Annotated[int, Field(description="New text goes before this line (1-based).")],
        text: str,
    ) -> str:
        """Insert text at a line number."""
        full = resolve_path(path)
        before = read_text(full)
        if before is None:
            fail(f"Not found: {full}")
        return _edit_report(full, before, checked(file_ops.insert_lines(full, line, text)))

    @kit.tool("edit_files", title="Delete lines", summary=lambda p: f"Delete lines {p['start_line']}-{p['end_line']} in {p['path']}")
    def delete_lines(path: str, start_line: int, end_line: int) -> str:
        """Remove a range of lines (inclusive) from a file."""
        full = resolve_path(path)
        before = read_text(full)
        if before is None:
            fail(f"Not found: {full}")
        if start_line < 1 or end_line < start_line:
            fail(f"Give a valid line range (got {start_line}-{end_line}).")
        return _edit_report(full, before, checked(file_ops.delete_lines(full, start_line, end_line)))

    @kit.tool("edit_files", title="Append to file", summary=lambda p: f"Append to {p['path']}",
              details=lambda p: p["text"])
    def append_to_file(path: str, text: str) -> str:
        """Add text to the end of a file (creates it if missing)."""
        return checked(file_ops.append_file(resolve_path(path), text))

    @kit.tool("edit_files", title="Create folder", summary=lambda p: f"Create folder {p['path']}")
    def create_folder(path: str) -> str:
        """Create a folder, including missing parent folders."""
        full = resolve_path(path)
        os.makedirs(full, exist_ok=True)
        return f"✓ Folder ready: {full}"

    @kit.tool("edit_files", title="Copy", summary=lambda p: f"Copy {p['source']} → {p['destination']}"
              + (" (replace existing)" if p.get("overwrite") else ""))
    def copy_path(
        source: str,
        destination: str,
        overwrite: Annotated[bool, Field(description="Replace the destination if it already exists.")] = False,
    ) -> str:
        """Copy a file or a whole folder. An existing destination is left alone unless
        overwrite=true."""
        src = resolve_path(source)
        if not os.path.exists(src):
            fail(f"Not found: {src}")
        return checked(file_ops.copy_file(src, resolve_path(destination), overwrite=overwrite))

    @kit.tool("edit_files", title="Move or rename", summary=lambda p: f"Move {p['source']} → {p['destination']}")
    def move_path(source: str, destination: str) -> str:
        """Move or rename a file or folder. Will not overwrite an existing destination."""
        src, dst = resolve_path(source), resolve_path(destination)
        if not os.path.exists(src):
            fail(f"Not found: {src}")
        if os.path.exists(dst) and not os.path.isdir(dst):
            fail(f"Destination already exists: {dst}. Delete it first or pick another name.")
        return checked(file_ops.move_file(src, dst))

    @kit.tool("edit_files", title="Delete", destructive=True, summary=lambda p: f"Delete {p['path']}",
              risks=lambda p: make_risks("delete"))
    def delete_path(
        path: Annotated[str, Field(description="File or folder to delete.")],
        permanently: Annotated[bool, Field(description="Skip the Recycle Bin. Only when the user asked for it.")] = False,
    ) -> str:
        """Delete a file or folder. By default it goes to the Recycle Bin / Trash so
        the user can restore it."""
        full = resolve_path(path)
        if not os.path.exists(full):
            fail(f"Not found: {full}")
        if os.path.abspath(full) in (os.path.abspath(os.sep), os.path.expanduser("~")) or full == os.path.splitdrive(full)[0] + os.sep:
            fail("Refusing to delete a drive root or the home folder.")
        if not permanently:
            if move_to_trash(full):
                return f"✓ Moved to Recycle Bin: {full}"
            fail(f"Could not move {full} to the Recycle Bin, so nothing was deleted. "
                 "Ask the user before deleting it permanently (permanently=true).")
        if os.path.isdir(full) and not os.path.islink(full):
            shutil.rmtree(full)
        else:
            os.remove(full)
        return f"✓ Deleted permanently: {full}"

    @kit.tool("edit_files", title="Find and replace in many files",
              summary=lambda p: f"Replace '{short(p['query'], 30)}' in {p.get('path') or '.'}"
                                + ("" if p.get("apply") else " (preview)"),
              details=_replace_preview,
              category_for=lambda p: "edit_files" if p.get("apply") else "read_files")
    def find_replace(
        query: str,
        replacement: str,
        path: Annotated[str, Field(description="Folder to work in.")] = ".",
        include: Annotated[Optional[list[str]], Field(description="Only these file patterns, e.g. ['*.js'].")] = None,
        regex: bool = False,
        apply: Annotated[bool, Field(description="false = preview only; true = change the files.")] = False,
    ) -> str:
        """Replace text across many files. Shows a preview first; call again with
        apply=true to change the files."""
        result = checked(search_ops.find_replace(query, replacement, path=resolve_path(path), include=include,
                                                 regex=regex, dry_run=not apply))
        return result.replace("DRY RUN — pass dry_run=False to apply.", "Preview only, nothing changed yet. Call again with apply=true to change the files.")
