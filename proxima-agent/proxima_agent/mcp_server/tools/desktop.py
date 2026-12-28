"""Desktop tools: accessibility APIs first, mouse and keyboard as fallback."""
import re
from typing import Annotated, Literal, Optional

from pydantic import Field

from .. import resources
from ..policy import scan_shell, scan_ui
from ._common import fail, short

# A shell or script runner started with arguments is a terminal command.
_COMMAND_RUNNER = re.compile(
    r'^\s*"?(?:[^"]*[\\/])?(cmd|powershell|pwsh|bash|sh|wsl|python\d*|pythonw|py|node|wscript|cscript|mshta)'
    r'(\.exe)?"?\s+\S', re.I)

_on_ui = resources.on_ui_thread


def _desktop(fn):
    return resources.desktop.run(fn)


_DIRECT_WAIT = 3.0
_FALLBACK_WAIT = 2.0


def _first_line(e) -> str:
    return short(str(e).strip().splitlines()[0] if str(e).strip() else type(e).__name__, 140)


def _screen_result(target: str, result, first: Exception = None) -> str:
    text = str(result or "")
    if text.startswith("Error"):
        fail(f"Could not find '{target}' in the app window or on the screen. "
             "Call desktop_controls to see the controls in the window, or take a screenshot.")
    return text + (f"\n(direct attempt failed: {_first_line(first)})" if first else "")


def _with_elements(d, message: str) -> str:
    try:
        return f"{message}\n{d.elements(depth=3)}"
    except Exception:
        return message


def register(kit) -> None:
    @kit.tool("desktop", title="List open windows", read_only=True, summary=lambda p: "List open windows")
    def list_windows() -> str:
        """All open windows with their title, app and handle, plus the focused one."""
        def look():
            c = resources.computer()
            return f"{c.active_window()}\n{c.windows()}"
        return _on_ui(look)

    @kit.tool("desktop", title="Connect to window", summary=lambda p: f"Connect to {p.get('window') or p.get('handle')}")
    def desktop_connect(
        window: Annotated[Optional[str], Field(description="Part of the window title, e.g. 'Notepad'.")] = None,
        handle: Annotated[Optional[int], Field(description="Exact window handle from list_windows.")] = None,
    ) -> str:
        """Connect to an app window so the next desktop_* calls act on it. Returns
        the window's controls (buttons, fields, menus)."""
        if not window and not handle:
            fail("Give part of the window title (window) or a handle from list_windows.")

        def connect(d):
            msg = d.connect(handle=handle) if handle else d.connect(title=window)
            try:
                c = resources.computer()
                c.target_handle(handle) if handle else c.target(window)
            except Exception:
                pass
            return _with_elements(d, msg)
        return _desktop(connect)

    @kit.tool("desktop", title="Start app", summary=lambda p: f"Start {p['program']}",
              details=lambda p: p["program"], risks=lambda p: scan_shell(p["program"]))
    def desktop_start_app(
        program: Annotated[str, Field(description="Program path or name ('notepad.exe', optionally with "
                                                  "arguments), a Start-menu app name ('Calculator'), or a URI "
                                                  "('ms-settings:').")],
    ) -> str:
        """Start a program (including Microsoft Store apps) and connect to its window."""
        if not (program or "").strip():
            fail("Give the program, app name or address to start.")
        if _COMMAND_RUNNER.match(program):
            kit.ensure_not_blocked("terminal")
        return _desktop(lambda d: _with_elements(d, d.connect(path=program)))

    @kit.tool("desktop", title="Window controls", read_only=True, summary=lambda p: "List window controls")
    def desktop_controls(
        depth: int = 3,
        tree: Annotated[bool, Field(description="Show the full nested UI tree instead of a flat list.")] = False,
    ) -> str:
        """Buttons, fields, menus and other controls of the connected window."""
        return _desktop(lambda d: d.ui_tree(depth=max(depth, 4)) if tree else d.elements(depth=depth))

    @kit.tool("desktop", title="Click in app", summary=lambda p: f"Click '{p['target']}' in app",
              risks=lambda p: scan_ui(p["target"]))
    def desktop_click(target: Annotated[str, Field(description="Name of the button, menu item or control.")]) -> str:
        """Click a control by name in the connected window. If it can't be found
        that way, falls back to locating it on screen (including by reading text)."""
        def click(d):
            first = None
            if d.is_connected():
                try:
                    return _with_elements(d, d.click(target, timeout=_DIRECT_WAIT))
                except Exception as e:
                    first = e
            return _screen_result(target, resources.computer().smart_click(target, timeout=_FALLBACK_WAIT), first)
        return _desktop(click)

    @kit.tool("desktop", title="Type into app field", summary=lambda p: f"Type into '{p['field']}' in app")
    def desktop_type(field: str, text: str) -> str:
        """Fill a text field by name in the connected window."""
        def fill(d):
            first = None
            if d.is_connected():
                try:
                    return d.write_text(field, text, timeout=_DIRECT_WAIT)
                except Exception as e:
                    first = e
            return _screen_result(field, resources.computer().smart_write(field, text, timeout=_FALLBACK_WAIT), first)
        return _desktop(fill)

    @kit.tool("desktop", title="Read app text", read_only=True, summary=lambda p: "Read text in app")
    def desktop_read(control: Annotated[Optional[str], Field(description="Control to read; empty = whole window.")] = None) -> str:
        """Read the text of a control, or of the whole connected window."""
        return _desktop(lambda d: d.read_text(control))

    @kit.tool("desktop", title="Choose option in app", summary=lambda p: f"Select '{p['option']}' in app")
    def desktop_select(field: str, option: str) -> str:
        """Pick an item in a dropdown or list of the connected window."""
        return _desktop(lambda d: d.select(field, option))

    @kit.tool("desktop", title="Tick checkbox in app", summary=lambda p: f"Set '{p['field']}' in app")
    def desktop_checkbox(field: str, checked: bool = True) -> str:
        """Check or uncheck a checkbox in the connected window."""
        return _desktop(lambda d: d.toggle_check(field, checked))

    @kit.tool("desktop", title="Use app menu", summary=lambda p: f"Menu {p['path']}",
              risks=lambda p: scan_ui(p["path"]))
    def desktop_menu(path: Annotated[str, Field(description="Menu path like 'File -> Save As'.")]) -> str:
        """Click through the connected window's menu bar."""
        return _desktop(lambda d: _with_elements(d, d.click_menu(path)))

    @kit.tool("desktop", title="Send keys to app", summary=lambda p: f"Keys {p['keys']}")
    def desktop_keys(
        keys: Annotated[str, Field(description="A shortcut like 'ctrl+s', 'alt+f4', 'enter' or 'tab tab enter', "
                                               "or text with key names like 'Hello{ENTER}'.")],
        literal: Annotated[bool, Field(description="Type the text exactly as written; no shortcuts or key names.")] = False,
    ) -> str:
        """Send keystrokes to the connected window. To fill a text field, prefer
        desktop_type."""
        return _desktop(lambda d: d.type_keys(keys, literal=literal))

    @kit.tool("desktop", title="Focus window", summary=lambda p: "Bring window to front")
    def desktop_focus() -> str:
        """Bring the connected window to the front."""
        def focus(d):
            msg = str(d.focus() or "")
            if msg.lower().startswith("focus failed"):
                fail(msg)
            return msg or "Window focused"
        return _desktop(focus)

    @kit.tool("desktop", title="Mouse click on screen", summary=lambda p: f"Mouse click at ({p['x']}, {p['y']})")
    def mouse_click(
        x: int, y: int,
        button: Literal["left", "right", "middle"] = "left",
        double: bool = False,
    ) -> str:
        """Click at screen coordinates with the real mouse. Use after a screenshot
        or find_text_on_screen when there is no better way to reach a control."""
        def click():
            import pyautogui
            pyautogui.click(x=x, y=y, clicks=2 if double else 1, button=button)
            return f"Clicked {button} at ({x}, {y})"
        return _on_ui(click)

    @kit.tool("desktop", title="Keyboard typing", summary=lambda p: "Type with keyboard")
    def keyboard_type(
        text: Optional[str] = None,
        hotkey: Annotated[Optional[str], Field(description="Key combination like 'ctrl+s' or 'alt+tab'.")] = None,
    ) -> str:
        """Type text or press a key combination into whatever window has focus."""
        def press():
            import pyautogui
            if hotkey:
                pyautogui.hotkey(*[k.strip() for k in hotkey.split("+") if k.strip()])
                return f"Pressed {hotkey}"
            if text:
                pyautogui.write(text, interval=0.02)
                return f"Typed {len(text)} characters"
            fail("Give the text to type or a hotkey.")
        return _on_ui(press)
