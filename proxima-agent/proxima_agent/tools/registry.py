"""Catalog of the Python tool APIs available in run_python."""
from __future__ import annotations

TOOL_REGISTRY: dict[str, dict] = {
    "browser": {
        "module": "proxima_agent.tools.browser_cdp",
        "class": "ChromeBrowser",
        "functions": [],
        "key_methods": [
            "goto", "click_text", "write_text", "click", "elements",
            "screenshot", "read_content", "extract_records",
            "dump_interactive_elements", "run_js", "wait_for",
            "press", "hotkey", "scroll_down", "tabs",
        ],
        "description": "CDP browser control with persistent logins",
        "cost": "medium",
        "side_effects": "network",
        "parallel_safe": [],
    },
    "desktop": {
        "module": "proxima_agent.tools.desktop",
        "class": "Desktop",
        "functions": [],
        "key_methods": [
            "windows", "connect", "click", "write_text",
            "elements", "screenshot", "click_menu",
        ],
        "description": "Desktop app control via accessibility APIs (pywinauto/Atspi/AppleScript)",
        "cost": "cheap",
        "side_effects": "none",
        "parallel_safe": [],
    },
    "computer": {
        "module": "proxima_agent.tools.computer",
        "instance": "computer",
        "class": None,
        "functions": [],
        "key_methods": [
            "smart_click", "smart_write", "find_element",
            "windows", "context", "active_window",
        ],
        "description": "Unified window-aware control with smart fallback chain (Direct → Parent → Coord → OCR)",
        "cost": "medium",
        "side_effects": "none",
        "parallel_safe": [],
    },
    "files": {
        "module": "proxima_agent.tools.coding.file_ops",
        "class": None,
        "functions": [
            "read_file", "read_file_raw", "write_file", "edit_file",
            "patch_file", "copy_file", "move_file", "append_file",
            "insert_lines", "delete_lines",
        ],
        "key_methods": [],
        "description": "File read/write/edit/copy/move operations",
        "cost": "cheap",
        "side_effects": "modifies_files",
        "parallel_safe": ["read_file", "read_file_raw"],
    },
    "search": {
        "module": "proxima_agent.tools.coding.search_ops",
        "class": None,
        "functions": [
            "search_text", "grep", "dir_tree", "tree",
            "find_replace", "glob_files", "find_files",
            "file_stats", "list_dir",
        ],
        "key_methods": [],
        "description": "Text search, file discovery, directory traversal",
        "cost": "cheap",
        "side_effects": "none",
        "parallel_safe": ["search_text", "grep", "dir_tree", "tree", "glob_files", "find_files", "file_stats", "list_dir"],
    },
    "code": {
        "module": "proxima_agent.tools.coding.code_intel",
        "class": None,
        "functions": [
            "lint", "syntax_check", "find_functions",
            "validate_project", "diff_files", "get_imports",
        ],
        "key_methods": [],
        "description": "Static analysis, linting, code inspection",
        "cost": "medium",
        "side_effects": "none",
        "parallel_safe": ["lint", "syntax_check", "find_functions", "validate_project", "diff_files", "get_imports"],
    },
    "repo_intel": {
        "module": "proxima_agent.tools.coding.repo_intel",
        "class": None,
        "functions": [
            "repo_status", "repo_health", "analyze_project",
            "find_definition", "find_references", "get_impacted_files",
            "get_impacted_tests", "find_callers", "find_implementations",
            "rename_symbol", "compress_context", "autonomous_repair_loop",
        ],
        "key_methods": [],
        "description": "Repository intelligence and semantic code navigation",
        "cost": "medium",
        "side_effects": "modifies_files",
        "parallel_safe": ["repo_status", "repo_health", "analyze_project", "find_definition", "find_references", "get_impacted_files", "get_impacted_tests", "find_callers", "find_implementations", "compress_context"],
    },
    "git": {
        "module": "proxima_agent.tools.coding.git_ops",
        "class": None,
        "functions": [
            "git_status", "git_diff", "git_log",
            "git_commit", "git_branch", "git_stash", "git_blame",
        ],
        "key_methods": [],
        "description": "Git version control operations",
        "cost": "cheap",
        "side_effects": "modifies_files",
        "parallel_safe": ["git_status", "git_diff", "git_log", "git_blame", "git_branch"],
    },
    "shell": {
        "module": "proxima_agent.tools.system.shell_ops",
        "class": None,
        "functions": [
            "run_shell", "powershell", "run_shell_bg", "native_shell",
        ],
        "key_methods": [],
        "description": "Shell command execution (sync, async, PowerShell)",
        "cost": "expensive",
        "side_effects": "destructive",
        "parallel_safe": [],
    },
    "network": {
        "module": "proxima_agent.tools.system.network_ops",
        "class": None,
        "functions": [
            "http_get", "http_post", "download",
        ],
        "key_methods": [],
        "description": "HTTP requests and file downloads",
        "cost": "medium",
        "side_effects": "network",
        "parallel_safe": ["http_get", "download"],
    },
    "ocr": {
        "module": "proxima_agent.tools.ocr",
        "class": None,
        "functions": [
            "read_screen", "read_region", "read_image",
            "find_text_on_screen",
        ],
        "key_methods": [],
        "description": "Screen/image text extraction (Windows OCR → Tesseract fallback)",
        "cost": "expensive",
        "side_effects": "none",
        "parallel_safe": ["read_screen", "read_region", "read_image", "find_text_on_screen"],
    },
    "utils": {
        "module": "proxima_agent.tools.utils",
        "class": None,
        "functions": [
            "screenshot", "workspace", "json_read", "json_write",
            "system_info", "env_get", "env_set",
        ],
        "key_methods": [],
        "description": "Screenshots, workspace paths, JSON I/O, environment vars",
        "cost": "cheap",
        "side_effects": "none",
        "parallel_safe": ["screenshot", "workspace", "json_read", "system_info", "env_get"],
    },
    "help": {
        "module": "proxima_agent.tools.help_docs",
        "class": None,
        "functions": ["fetch_help"],
        "key_methods": [],
        "description": "Detailed API reference for browser, desktop, shell, file, screen and repo tools",
        "cost": "cheap",
        "side_effects": "none",
        "parallel_safe": ["fetch_help"],
    },
    "verification": {
        "module": "proxima_agent.tools.verification",
        "class": None,
        "functions": ["verify"],
        "key_methods": [],
        "description": "Proof-based checks: url_match, content_contains, file_exists, file_contains, element_exists, custom",
        "cost": "cheap",
        "side_effects": "none",
        "parallel_safe": ["verify"],
    },
}


def describe(category: str) -> dict:
    """Returns metadata for a specific tool category."""
    if category not in TOOL_REGISTRY:
        available = ", ".join(sorted(TOOL_REGISTRY.keys()))
        raise KeyError(f"Unknown tool category: '{category}'. Available: {available}")
    return TOOL_REGISTRY[category].copy()


def import_for(category: str) -> str:
    """Generates the python import statement for a tool category."""
    info = describe(category)
    module = info["module"]
    cls = info.get("class")
    instance = info.get("instance")
    functions = info.get("functions", [])

    parts = []
    if cls:
        parts.append(f"from {module} import {cls}")
    elif instance:
        parts.append(f"from {module} import {instance}")
    if functions:
        parts.append(f"from {module} import {', '.join(functions)}")
    return "\n".join(parts) if parts else f"import {module}"


def quick_ref() -> str:
    """Compact one-line-per-category reference."""
    lines = []
    for name in sorted(TOOL_REGISTRY):
        info = TOOL_REGISTRY[name]
        callables = []
        if info.get("class"):
            callables.append(info["class"])
        if info.get("instance"):
            callables.append(info["instance"])
        callables.extend(info.get("functions", []))
        display = callables[:6]
        suffix = f" +{len(callables) - 6} more" if len(callables) > 6 else ""
        lines.append(f"  {name:12s} {', '.join(display)}{suffix}")
    return "\n".join(lines)


def capabilities() -> dict[str, dict]:
    return {name: info.copy() for name, info in TOOL_REGISTRY.items()}


def cost_of(category: str) -> str:
    """Returns the cost classification of a tool category."""
    return describe(category)["cost"]


def side_effects_of(category: str) -> str:
    """Returns the side effects classification of a tool category."""
    return describe(category)["side_effects"]


def parallel_safe_set() -> frozenset[str]:
    """Returns the complete set of functions safe for parallel execution."""
    safe = set()
    for info in TOOL_REGISTRY.values():
        safe.update(info.get("parallel_safe", []))
    return frozenset(safe)


def list_tools() -> str:
    lines = ["Python tool categories (call describe_tool('name') for details):", ""]
    for name in sorted(TOOL_REGISTRY):
        info = TOOL_REGISTRY[name]
        lines.append(f"  {name:12s} {info['description']}")
        lines.append(f"  {'':12s} {import_for(name).splitlines()[0]}")
    return "\n".join(lines)


_HELP_ALIASES = {"files": "file", "search": "file", "utils": "file", "computer": "screen",
                 "ocr": "screen", "code": "repo_intel", "git": "shell", "network": "shell"}


def describe_tool(category: str) -> str:
    """Import line, key calls and detailed help for one category; never raises."""
    name = (category or "").lower().strip()
    if name not in TOOL_REGISTRY:
        available = ", ".join(sorted(TOOL_REGISTRY))
        return f"Unknown category '{category}'. Available: {available}"
    info = TOOL_REGISTRY[name]
    calls = info.get("key_methods") or info.get("functions") or []
    out = [f"{name}: {info['description']}", import_for(name)]
    if calls:
        out.append("Key calls: " + ", ".join(calls))
    try:
        from .help_docs import fetch_help
        detail = fetch_help(_HELP_ALIASES.get(name, name), "all")
        if not detail.startswith("Environment"):
            out += ["", detail]
    except Exception:
        pass
    return "\n".join(out)
