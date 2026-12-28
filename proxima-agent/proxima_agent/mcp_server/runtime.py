"""Registers MCP tools and runs each call through permissions, retry and output limits."""
import functools
import inspect
import itertools
import json
import re
import time
from typing import Any, Callable, Optional

from mcp.server.mcpserver import Image, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

from .control import Control
from .policy import CATEGORIES, PolicyStore, Risk

MAX_TEXT_CHARS = 40_000
_DETAILS_CHARS = 30_000


def cap_details(text: str) -> str:
    text = text or ""
    if len(text) <= _DETAILS_CHARS:
        return text
    hidden = len(text) - _DETAILS_CHARS
    return text[:_DETAILS_CHARS] + f"\n\n[... {hidden:,} more characters are not shown here ...]"


def limit_text(text: str, max_chars: int = MAX_TEXT_CHARS) -> str:
    """Truncates the middle of long text, keeping its start and end."""
    if len(text) <= max_chars:
        return text
    half = max_chars // 2
    cut = len(text) - max_chars
    return (
        text[:half]
        + f"\n\n[... {cut:,} characters cut to keep the reply small. "
        "Ask for a narrower range, a filter, or a smaller limit to see the rest ...]\n\n"
        + text[-half:]
    )


def to_text(value: Any) -> str:
    if value is None:
        return "Done."
    if isinstance(value, str):
        return value or "(empty)"
    try:
        return json.dumps(value, indent=2, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        return str(value)


def _shape_result(value: Any):
    if isinstance(value, Image):
        return value
    if isinstance(value, (list, tuple)) and any(isinstance(v, Image) for v in value):
        return [v if isinstance(v, Image) else limit_text(to_text(v)) for v in value]
    return limit_text(to_text(value))


def _call_with_retry(name: str, fn: Callable, params: dict):
    """Retries read-only calls on temporary failures and remembers what worked."""
    from ..tools.analytics import classify_failure
    from ..tools.learned_fixes import learned_fixes
    from ..tools.retry import retry_engine

    errors: list[Exception] = []
    deliberate: list[ToolError] = []

    def task():
        try:
            return fn(**params)
        except ToolError as e:
            deliberate.append(e)
            return None
        except Exception as e:
            errors.append(e)
            raise

    result = retry_engine.execute(task, tool=name, idempotent=True)
    if deliberate:
        raise deliberate[-1]
    if result.succeeded:
        if errors:
            try:
                learned_fixes.record_success(
                    classify_failure(str(errors[0])), name,
                    f"{name} worked when retried after a short wait",
                )
            except Exception:
                pass
        return result.value
    raise errors[-1] if errors else RuntimeError(result.final_error or f"{name} failed")


# Shared helper errors name run_python calls; these rewrite them to the matching MCP tools.
_TOOL_WORDING = (
    (re.compile(r"Debug: use b\.elements\(\).*$", re.S), "Call browser_state to see the fields on the page."),
    (re.compile(r"Use b\.elements\(\) to list visible elements\."), "Call browser_state to see the clickable elements."),
    (re.compile(r"Use d\.elements\(\) to see available elements\."), "Call desktop_controls to see the controls in the window."),
    (re.compile(r"Use d\.windows\(\) to see available windows\."), "Call list_windows to see the open windows."),
    (re.compile(r"Use computer\.windows\(\) to see all open windows\."), "Call list_windows to see the open windows."),
    (re.compile(r"Not connected\. Use d\.connect\('window title'\) first\."),
     "No app window is connected. Call desktop_connect or desktop_start_app first."),
    (re.compile(r"b\.answer_dialog\(True\) for OK, b\.answer_dialog\(False\) for Cancel"),
     "call browser_dialog with accept=true for OK, accept=false for Cancel"),
    (re.compile(r"b\.goto\(('[^']*')\)"), r"browser_open (url \1)"),
    (re.compile(r"b\.goto\(url\)"), "browser_open"),
    (re.compile(r"b\.new_tab\(url\)"), "browser_open with new_tab=true"),
    (re.compile(r"b\.close_tab\(\)"), "browser_tabs with action=close"),
)


def tool_wording(message: str) -> str:
    for pattern, replacement in _TOOL_WORDING:
        message = pattern.sub(replacement, message)
    return message


def _error_hint(tool: str, message: str) -> str:
    try:
        from ..tools.analytics import classify_failure
        from ..tools.learned_fixes import learned_fixes
        failure_class = classify_failure(message)
        fix = learned_fixes.lookup(failure_class, tool)
        if fix:
            return f"\nTip from earlier runs: {fix.recovery_action}"
    except Exception:
        pass
    return ""


class ToolKit:
    def __init__(self, server: MCPServer, policy: PolicyStore, control: Control):
        self.server = server
        self.policy = policy
        self.control = control
        self.registry: dict[str, dict] = {}
        self._call_ids = itertools.count(1)

    def tool(
        self,
        category: str,
        *,
        title: str,
        read_only: bool = False,
        destructive: bool = False,
        idempotent: bool = False,
        open_world: bool = False,
        summary: Optional[Callable[[dict], str]] = None,
        risks: Optional[Callable[[dict], list[Risk]]] = None,
        details: Optional[Callable[[dict], str]] = None,
        retry: Optional[bool] = None,
        category_for: Optional[Callable[[dict], str]] = None,
    ):
        """`category_for(params)` overrides the permission category per call."""
        if category not in CATEGORIES:
            raise ValueError(f"Unknown tool category: {category}")

        def decorator(fn):
            name = fn.__name__
            sig = inspect.signature(fn)
            auto_retry = read_only if retry is None else retry

            @functools.wraps(fn)
            def wrapper(*args, **kwargs):
                bound = sig.bind_partial(*args, **kwargs)
                bound.apply_defaults()
                params = dict(bound.arguments)
                chosen = self._safe(category_for, params)
                call_category = chosen if chosen in CATEGORIES else category
                return self._run(name, call_category, fn, params, summary, risks, details, auto_retry)

            self.server.add_tool(
                wrapper,
                name=name,
                title=title,
                description=inspect.getdoc(fn),
                annotations=ToolAnnotations(
                    title=title,
                    read_only_hint=read_only,
                    destructive_hint=destructive,
                    idempotent_hint=idempotent or read_only,
                    open_world_hint=open_world,
                ),
                structured_output=False,
            )
            self.registry[name] = {"category": category, "title": title, "read_only": read_only}
            return fn

        return decorator

    @staticmethod
    def _blocked_error(label: str) -> ToolError:
        return ToolError(
            f"Blocked: the user has turned off '{label}' for this agent in the Proxima app. "
            "Do not retry this; tell the user what you need and why."
        )

    def ensure_not_blocked(self, category: str) -> None:
        """Raises if `category` is set to Block; never asks."""
        if self.policy.category(category) == "deny":
            raise self._blocked_error(CATEGORIES[category]["label"])

    def _check_permission(self, name, category, params, summary_text, call_risks, details_text) -> None:
        decision = self.policy.decide(category, call_risks)
        label = CATEGORIES[category]["label"]
        if decision == "deny":
            self._activity(name, category, summary_text, "blocked")
            raise self._blocked_error(label)
        if decision == "allow":
            return
        unapproved = self.policy.unapproved(call_risks)
        answer = self.control.approve({
            "tool": name,
            "category": category,
            "category_label": label,
            "summary": summary_text,
            "details": cap_details(details_text),
            "risks": [{"type": r.type, "label": r.label} for r in unapproved],
        })
        if answer == "always":
            if self.policy.category(category) != "always":
                self.policy.set_category(category, "always")
            self.policy.allow_risks([r.type for r in unapproved])
            return
        if answer == "allow":
            return
        self._activity(name, category, summary_text, "blocked")
        if answer == "timeout":
            raise ToolError(
                "Waiting for approval: the user has not answered the permission request in the "
                "Proxima app yet. Ask the user to approve it there, then try again."
            )
        raise ToolError(
            "Denied: the user declined this action in the Proxima app. Do not repeat it; "
            "ask the user how they want to proceed."
        )

    def _activity(self, name: str, category: str, summary_text: str, status: str,
                  call_id: Optional[int] = None, ms: Optional[float] = None, error: str = "") -> None:
        event = {"type": "activity", "tool": name, "category": category,
                 "summary": summary_text, "status": status, "time": time.time()}
        if call_id is not None:
            event["call"] = call_id
        if ms is not None:
            event["ms"] = round(ms)
        if error:
            event["error"] = error[:300]
        self.control.emit(event)

    def _run(self, name, category, fn, params, summary, risks, details, auto_retry):
        summary_text = self._safe(summary, params) or name.replace("_", " ")
        call_risks = self._safe(risks, params) or []
        details_text = self._safe(details, params) or ""
        self._check_permission(name, category, params, summary_text, call_risks, details_text)

        call_id = next(self._call_ids)
        self._activity(name, category, summary_text, "running", call_id)
        started = time.perf_counter()
        try:
            value = _call_with_retry(name, fn, params) if auto_retry else fn(**params)
        except ToolError as e:
            self._finish(name, category, summary_text, call_id, started, str(e))
            raise
        except Exception as e:
            message = tool_wording(f"{type(e).__name__}: {e}" if str(e) else type(e).__name__)
            self._finish(name, category, summary_text, call_id, started, message)
            raise ToolError(message + _error_hint(name, message)) from e
        self._finish(name, category, summary_text, call_id, started, "")
        return _shape_result(value)

    def _finish(self, name, category, summary_text, call_id, started, error: str) -> None:
        ms = (time.perf_counter() - started) * 1000
        self._activity(name, category, summary_text, "failed" if error else "done", call_id, ms, error)
        try:
            from ..tools.replay import recorder
            recorder.log(tool=name, args_summary=summary_text, duration_ms=ms,
                         error=RuntimeError(error) if error else None)
        except Exception:
            pass

    @staticmethod
    def _safe(fn, params):
        if fn is None:
            return None
        try:
            return fn(params)
        except Exception:
            return None
