"""Code tools: project overview, symbols, impact analysis, lint and refactoring."""
import os
from typing import Annotated, Optional

from pydantic import Field

from ...tools.coding import code_intel, repo_intel
from ._common import fail, resolve_path

_ROOT = Annotated[str, Field(description="Project folder. Defaults to the working folder.")]
_NOT_FOUND_HINT = " If the code is not Python or JavaScript/TypeScript, use search_in_files instead."


def _answer(result, root: str):
    """Raises lookup errors as tool errors and appends the index coverage note."""
    if isinstance(result, str) and result.startswith("Error"):
        fail(result)
    note = repo_intel.index_note(root)
    if not note:
        return result
    if isinstance(result, str):
        return f"{result}\n\n{note}"
    if isinstance(result, dict):
        return {**result, "note": note}
    return {"results": result, "note": note}


def register(kit) -> None:
    @kit.tool("code", title="Project overview", read_only=True,
              summary=lambda p: f"Overview of {p.get('path') or 'working folder'}")
    def project_overview(path: _ROOT = ".") -> dict:
        """Language, framework, build tool, test runner and entry points of a project,
        plus the state of the code index. A good first call in a new project."""
        root = resolve_path(path)
        if not os.path.isdir(root):
            fail(f"Not a folder: {root}")
        try:
            repo_intel.ensure_index(root, wait=0)  # starts indexing in the background
        except ValueError as e:
            return {"project": repo_intel.analyze_project(root), "index": str(e)}
        return {
            "project": repo_intel.analyze_project(root),
            "index": repo_intel.repo_status(root),
        }

    @kit.tool("code", title="Code index health", read_only=True)
    def code_index_health(path: _ROOT = ".") -> dict:
        """Details about the code index: parse errors, last indexing time, broken files."""
        return repo_intel.repo_health(resolve_path(path))

    @kit.tool("code", title="Find definition", read_only=True,
              summary=lambda p: f"Find definition of {p['symbol']}")
    def find_definition(
        symbol: Annotated[str, Field(description="Name or fully qualified name, e.g. 'UserService' or 'auth.login'.")],
        path: _ROOT = ".",
    ) -> str:
        """Where a function, class or variable is defined (file, lines, signature)."""
        root = resolve_path(path)
        result = repo_intel.find_definition(symbol, root)
        if result.startswith("Symbol '") and "not found" in result:
            result += _NOT_FOUND_HINT
        return _answer(result, root)

    @kit.tool("code", title="Find references", read_only=True,
              summary=lambda p: f"Find references to {p['symbol']}")
    def find_references(symbol: str, path: _ROOT = ".") -> str:
        """Every place a symbol is used."""
        root = resolve_path(path)
        result = repo_intel.find_references(symbol, root)
        if result.startswith("No ") and "references found" in result:
            result += _NOT_FOUND_HINT
        return _answer(result, root)

    @kit.tool("code", title="Find callers", read_only=True,
              summary=lambda p: f"Find callers of {p['symbol']}")
    def find_callers(symbol: str, path: _ROOT = ".") -> list:
        """Functions that call the given function."""
        root = resolve_path(path)
        return _answer(repo_intel.find_callers(symbol, root), root)

    @kit.tool("code", title="Find implementations", read_only=True,
              summary=lambda p: f"Find implementations of {p['symbol']}")
    def find_implementations(symbol: str, path: _ROOT = ".") -> list:
        """Classes that implement or extend the given class or interface."""
        root = resolve_path(path)
        return _answer(repo_intel.find_implementations(symbol, root), root)

    @kit.tool("code", title="Impact of a change", read_only=True,
              summary=lambda p: f"Impact of changing {p['file']}")
    def change_impact(
        file: Annotated[str, Field(description="File you plan to change, relative to the project folder.")],
        path: _ROOT = ".",
    ) -> dict:
        """Files that import the given file and the tests that cover it, so you know
        what to re-check after editing it."""
        root = resolve_path(path)
        rel = os.path.relpath(resolve_path(os.path.join(root, file)), root).replace("\\", "/")
        return _answer({
            "affected_files": repo_intel.get_impacted_files(rel, root),
            "affected_tests": repo_intel.get_impacted_tests(rel, root),
        }, root)

    @kit.tool("code", title="Related code context", read_only=True,
              summary=lambda p: f"Context around {len(p['files'])} files")
    def code_context(
        files: Annotated[list[str], Field(description="Starting files, relative to the project folder.")],
        path: _ROOT = ".",
        max_tokens: Annotated[int, Field(description="Size budget for the answer.")] = 30000,
    ) -> str:
        """A compressed view of the given files and the code around them (imports,
        callers, module summaries). Use it to understand an area without reading
        every file."""
        root = resolve_path(path)
        return _answer(repo_intel.compress_context(files, root, max_tokens=max_tokens), root)

    @kit.tool("code", title="List functions and classes", read_only=True,
              summary=lambda p: f"Symbols in {p['path']}")
    def list_symbols(path: str, language: Optional[str] = None) -> str:
        """Functions and classes in a file with their line numbers."""
        return code_intel.find_functions(resolve_path(path), language=language)

    @kit.tool("code", title="List imports", read_only=True, summary=lambda p: f"Imports of {p['path']}")
    def list_imports(path: str) -> str:
        """Modules a file imports."""
        return code_intel.get_imports(resolve_path(path))

    @kit.tool("code", title="Check code", read_only=True,
              summary=lambda p: f"{'Fix' if p.get('fix') else 'Check'} {p['path']}",
              category_for=lambda p: "edit_files" if p.get("fix") else "code")
    def check_code(
        path: Annotated[str, Field(description="File or folder to check.")],
        fix: Annotated[bool, Field(description="Let the linter fix simple issues itself.")] = False,
    ) -> str:
        """Syntax check plus linting (ruff/pyflakes, eslint, tsc, node, JSON, HTML, CSS,
        whichever are installed). For a folder, checks the whole project. With
        fix=true the linter also corrects simple issues in the file (an edit)."""
        full = resolve_path(path)
        if os.path.isdir(full):
            return code_intel.validate_project(full)
        if not os.path.isfile(full):
            fail(f"Not found: {full}")
        return code_intel.lint(full, fix=fix)

    @kit.tool("code", title="Compare two files", read_only=True,
              summary=lambda p: f"Diff {p['first']} vs {p['second']}")
    def compare_files(first: str, second: str) -> str:
        """Unified diff between two files."""
        kit.ensure_not_blocked("read_files")
        return code_intel.diff_files(resolve_path(first), resolve_path(second))

    @kit.tool("edit_files", title="Rename symbol everywhere",
              summary=lambda p: f"Rename {p['symbol']} → {p['new_name']}" + ("" if p.get("apply") else " (preview)"),
              category_for=lambda p: "edit_files" if p.get("apply") else "code")
    def rename_symbol(
        symbol: Annotated[str, Field(description="Name as find_definition shows it, e.g. 'UserService' or 'UserService.save'.")],
        new_name: str,
        path: _ROOT = ".",
        apply: Annotated[bool, Field(description="false = preview; true = change the files.")] = False,
        file: Annotated[Optional[str], Field(description="When several files define this name: the file whose symbol to rename.")] = None,
    ) -> dict:
        """Rename a function, class or method at its definition and at every usage
        that certainly refers to it. Places that only share the name are listed, not
        changed. Preview first, then call again with apply=true."""
        result = repo_intel.rename_symbol(symbol, new_name, resolve_path(path), dry_run=not apply, file=file)
        if isinstance(result, dict) and result.get("status") == "error":
            fail(result.get("message") or "Rename failed.")
        if isinstance(result, dict) and not apply:
            result["next_step"] = "Preview only, nothing changed yet. Call again with apply=true to rename."
        return result
