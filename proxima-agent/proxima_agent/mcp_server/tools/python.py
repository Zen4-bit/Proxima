"""Persistent Python session tool with the agent helpers preloaded."""
import os
from typing import Annotated

from pydantic import Field

from ...tools import attach, execute
from ..policy import scan_python
from ._common import IMAGE_EXTS, short
from .screen import image_for_model


def register(kit) -> None:
    @kit.tool("python", title="Run Python code", open_world=True,
              summary=lambda p: "Run Python: " + short(p["code"].strip().splitlines()[0] if p["code"].strip() else "", 80),
              details=lambda p: p["code"], risks=lambda p: scan_python(p["code"]))
    def run_python(
        code: Annotated[str, Field(description="Python code. Use print() for anything you want back.")],
        timeout: Annotated[int, Field(description="Seconds before the code is interrupted.")] = 120,
    ):
        """Run Python code on this computer in a session that keeps variables and
        imports between calls. Use it to combine many steps in one call, process
        data, automate apps, or do anything the other tools do not cover.

        Already imported: file helpers (read_file, write_file, edit_file, grep,
        find_files, dir_tree), lint/syntax_check, git_*, run_shell/powershell,
        http_get/http_post/download, screenshot, workspace(), verify(), computer,
        and list_tools()/describe_tool() to discover more. Browser:
        `from proxima_agent.tools.browser_cdp import ChromeBrowser; b = ChromeBrowser()`.
        Desktop: `from proxima_agent.tools.desktop import Desktop; d = Desktop()`.
        Screenshots saved during the run are returned as an image."""
        attach.clear_pending()
        result = execute.execute_code(code, timeout=max(1, min(int(timeout), 3600)), cwd=os.getcwd())
        image_path = attach.consume_pending()
        if image_path and os.path.isfile(image_path) and os.path.splitext(image_path)[1].lower() in IMAGE_EXTS:
            image, _scale = image_for_model(image_path)
            return [result, image]
        return result

    @kit.tool("python", title="Restart Python session", summary=lambda p: "Restart Python session")
    def reset_python() -> str:
        """Clear all variables and imports by restarting the Python session."""
        execute.kill_worker()
        return "Python session restarted. Variables and imports from earlier calls are gone."
