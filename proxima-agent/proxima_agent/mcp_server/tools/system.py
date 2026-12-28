"""System tools: working folder, computer info, readiness checks and API help."""
import os
import platform
import shutil
from typing import Annotated, Literal, Optional

from pydantic import Field

from ...tools import health, registry, state_probe, verification
from ...tools.help_docs import fetch_help
from ...tools.tool_docs import tool_help as python_help
from ._common import fail, resolve_path


def register(kit) -> None:
    @kit.tool("system", title="Set working folder", summary=lambda p: f"Work in {p['path']}")
    def set_working_folder(path: Annotated[str, Field(description="Project or folder to work in.")]) -> str:
        """Choose the folder that relative paths, commands, git and Python use. Call
        this first when the user names a project. Returns what is inside."""
        full = resolve_path(path)
        if not os.path.isdir(full):
            fail(f"Folder not found: {full}")
        os.chdir(full)
        entries = sorted(os.listdir(full))[:80]
        listing = "\n".join(f"  {'📁' if os.path.isdir(os.path.join(full, e)) else '📄'} {e}" for e in entries)
        return f"Working folder: {full}\n{listing}"

    @kit.tool("system", title="Computer info", read_only=True, summary=lambda p: "Computer info")
    def computer_info() -> dict:
        """Operating system, user, home and working folder, available shells and
        developer tools, and which agent features are ready (browser, desktop, OCR,
        git, network). A good first call."""
        found = {name: bool(shutil.which(name)) for name in
                 ("git", "node", "npm", "python", "pip", "docker", "code", "powershell", "pwsh", "bash")}
        return {
            "os": f"{platform.system()} {platform.release()} ({platform.machine()})",
            "user": os.environ.get("USERNAME") or os.environ.get("USER"),
            "home": os.path.expanduser("~"),
            "working_folder": os.getcwd(),
            "programs_found": [k for k, v in found.items() if v],
            "features": health.tools_health(),
        }

    @kit.tool("system", title="What is on screen now", read_only=True, summary=lambda p: "Check current state")
    def current_state(
        include_browser: bool = True,
        include_desktop: Annotated[bool, Field(description="Also list open desktop windows.")] = False,
    ) -> str:
        """Snapshot of what is happening right now: working folder and recent files,
        the agent browser's open tabs and dialogs, and optionally open windows."""
        browser_off = kit.policy.category("browser") == "deny"
        desktop_off = kit.policy.category("desktop") == "deny"
        text = state_probe.probe_all(include_browser and not browser_off, include_desktop and not desktop_off)
        if include_browser and browser_off:
            text += "\n\n[BROWSER STATE]\nNot shown: 'Browser control' is turned off for this agent."
        if include_desktop and desktop_off:
            text += "\n\n[DESKTOP STATE]\nNot shown: 'Desktop apps, mouse & keyboard' is turned off for this agent."
        return text

    @kit.tool("system", title="Verify result", read_only=True, summary=lambda p: f"Verify {p['check']}")
    def verify(
        check: Literal["file_exists", "file_contains", "url_match", "content_contains", "element_exists", "custom"],
        path: Annotated[Optional[str], Field(description="For file checks.")] = None,
        text: Annotated[Optional[str], Field(description="Text that must appear (file, page or element).")] = None,
        expected: Annotated[Optional[str], Field(description="For url_match: part of the expected URL.")] = None,
        selector: Annotated[Optional[str], Field(description="For element_exists: a CSS selector.")] = None,
        passed: Annotated[Optional[bool], Field(description="For custom: your verdict.")] = None,
        reason: Annotated[Optional[str], Field(description="For custom: what you observed.")] = None,
    ) -> str:
        """Check with evidence that a task really worked before reporting success:
        a file exists or contains text, the browser is on the expected page, or the
        page shows some text or element."""
        if check in ("file_exists", "file_contains"):
            kit.ensure_not_blocked("read_files")
        elif check in ("url_match", "content_contains", "element_exists"):
            kit.ensure_not_blocked("browser")
        kwargs = {k: v for k, v in {"path": resolve_path(path) if path else None, "text": text,
                                    "expected": expected, "selector": selector,
                                    "passed": passed, "reason": reason or ""}.items() if v is not None}
        result = verification.verify(check, **kwargs)
        return f"{result.status}" + (f": {result.reason}" if result.reason else "")

    @kit.tool("system", title="Python API help", read_only=True,
              summary=lambda p: f"Help for {p.get('topic') or 'all tools'}")
    def tool_help(
        topic: Annotated[Optional[str], Field(description="browser, desktop, shell, file, screen, repo_intel, python, or a registry category.")] = None,
        detail: Annotated[Optional[str], Field(description="Sub-topic, e.g. 'fill' or 'tabs'; 'all' for everything.")] = None,
    ) -> str:
        """Reference for the Python helpers available inside run_python (classes,
        functions and examples). Without a topic, lists what exists."""
        if not topic:
            return registry.list_tools()
        if topic.lower() in ("python", "screenshots", "files") and not detail:
            return python_help(topic)
        result = fetch_help(topic, detail or "all")
        if result.startswith("Environment"):
            return registry.describe_tool(topic)
        return result

    @kit.tool("system", title="Tool failure report", read_only=True, summary=lambda p: "Tool failure report")
    def tool_failure_report() -> str:
        """Which tools failed this session and why, with fixes learned earlier."""
        from ...tools.analytics import analytics
        from ...tools.learned_fixes import learned_fixes
        fixes = "\n".join(f"  {f.tool} / {f.failure_class}: {f.recovery_action} ({f.success_rate:.0%})"
                          for f in learned_fixes.all()[:15])
        return analytics.report() + ("\n\nLearned fixes:\n" + fixes if fixes else "")
