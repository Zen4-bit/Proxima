"""Proxima — Windows Desktop Automation Backend.
Desktop automation via pywinauto with UIA backend.
"""

import os
import re
import subprocess
import time

from ._keys import parse_keys, to_pywinauto


def _escape_type_keys(text: str) -> str:
    """Escapes text for pywinauto type_keys special syntax (e.g. curly braces, newlines)."""
    out = []
    for ch in text:
        if ch == "\n":
            out.append("{ENTER}")
        elif ch == "\r":
            continue
        elif ch == "\t":
            out.append("{TAB}")
        elif ch in "{}()+^%~[]":
            out.append("{" + ch + "}")
        else:
            out.append(ch)
    return "".join(out)


# {ENTER}, {TAB 3}, {VK_LWIN down}, {+} ...
_PW_TOKEN = re.compile(r"\{(?:[A-Za-z_]\w*(?:\s+(?:\d+|down|up))?|[^\w\s])\}")
_PW_PURE = re.compile(r"(?:[\^%+]*(?:\{(?:[A-Za-z_]\w*(?:\s+(?:\d+|down|up))?|[^\w\s])\}|[^\s{}()\^%+~]))+")


def _pywinauto_keys(text: str) -> str:
    """pywinauto keys for `text`: key syntax passes through, plain text is escaped around {KEY}s."""
    if text and text[0] in "^%+{" and _PW_PURE.fullmatch(text):
        return text
    out, pos = [], 0
    for m in _PW_TOKEN.finditer(text):
        out.append(_escape_type_keys(text[pos:m.start()]))
        out.append(m.group(0))
        pos = m.end()
    out.append(_escape_type_keys(text[pos:]))
    return "".join(out)


def _detail(e: Exception) -> str:
    text = str(e).strip()
    return text or type(e).__name__


def _foreground_handle() -> int:
    try:
        import ctypes
        return int(ctypes.windll.user32.GetForegroundWindow() or 0)
    except Exception:
        return 0


def _start_menu_app_id(name: str):
    """AppID of a Start-menu app (Store apps such as Calculator or Settings) by its name."""
    query = re.sub(r"\.exe$", "", (name or "").strip(), flags=re.I)
    if not query or len(query) > 120 or any(c in query for c in "\r\n\0"):
        return None
    # The name is passed as an env var, never as script text, so it cannot inject PowerShell.
    script = (
        "$n = $env:PROXIMA_APP_NAME; $apps = Get-StartApps; "
        "$a = $apps | Where-Object { $_.Name -eq $n } | Select-Object -First 1; "
        "if (-not $a) { $a = $apps | Where-Object { $_.Name.ToLower().Contains($n.ToLower()) } | Select-Object -First 1 }; "
        "if ($a) { $a.AppID }"
    )
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=25,
                           stdin=subprocess.DEVNULL, env={**os.environ, "PROXIMA_APP_NAME": query},
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except Exception:
        return None
    lines = (r.stdout or "").strip().splitlines()
    return lines[0].strip() if lines else None


def _set_clipboard(text: str) -> bool:
    """Sets clipboard text for lossless pasting instead of character-by-character typing."""
    try:
        import win32clipboard
        win32clipboard.OpenClipboard()
        try:
            win32clipboard.EmptyClipboard()
            win32clipboard.SetClipboardText(text, win32clipboard.CF_UNICODETEXT)
        finally:
            win32clipboard.CloseClipboard()
        return True
    except Exception:
        pass
    try:
        import tkinter
        _r = tkinter.Tk()
        _r.withdraw()
        _r.clipboard_clear()
        _r.clipboard_append(text)
        _r.update()  # flush to the OS clipboard before destroying the root
        _r.destroy()
        return True
    except Exception:
        return False


class WindowsDesktop:

    def __init__(self):
        try:
            from pywinauto import Desktop as PWDesktop
            from pywinauto.application import Application
            self._Application = Application
            self._PWDesktop = PWDesktop
            self._app = None
            self._win = None
        except ImportError:
            raise RuntimeError(
                "pywinauto not installed. Run: pip install pywinauto"
            )



    def windows(self) -> str:
        desktop = self._PWDesktop(backend="uia")
        wins = desktop.windows()
        lines = []
        for i, w in enumerate(wins):
            title = w.window_text()
            if not title or title.strip() == "":
                continue
            try:
                cls = w.element_info.class_name or ""
            except Exception:
                cls = ""
            try:
                pid = w.process_id()
            except Exception:
                pid = "?"
            lines.append(f'  [{i}] "{title}" (class={cls}, pid={pid})')
        return f"Found {len(lines)} windows:\n" + "\n".join(lines)

    def connect(self, title: str = None, pid: int = None,
                path: str = None, handle: int = None) -> str:
        try:
            if handle:
                # Connect by exact HWND — unique, no same-title ambiguity.
                hwnd = int(handle)
                self._app = self._Application(backend="uia").connect(handle=hwnd)
                self._win = self._app.window(handle=hwnd)
            elif pid:
                self._app = self._Application(backend="uia").connect(process=pid)
                self._win = self._app.top_window()
            elif title:
                hwnd = self._window_by_title(title)
                if not hwnd:
                    raise LookupError(f"No open window has '{title}' in its title.")
                self._app = self._Application(backend="uia").connect(handle=hwnd)
                self._win = self._app.window(handle=hwnd)
            elif path:
                hwnd = self._launch(path)
                self._app = self._Application(backend="uia").connect(handle=hwnd)
                self._win = self._app.window(handle=hwnd)
                try:
                    self._win.wait("ready", timeout=5)  # a new window may not take input yet
                except Exception:
                    pass
            else:
                raise ValueError("Provide title, pid, path, or handle")

            win_title = self._win.window_text()
            return f'Connected to: "{win_title}"'

        except Exception as e:
            # Leave state clean so a failed connect never looks "connected".
            self._app = None
            self._win = None
            raise RuntimeError(
                f"connect failed: {_detail(e)}\n"
                f"Use d.windows() to see available windows."
            ) from e

    def _window_by_title(self, title: str, timeout: float = 5.0):
        """Handle of a visible window whose title contains `title` (any case), frontmost first."""
        from pywinauto import findwindows
        pattern = f"(?i).*{re.escape(title)}.*"
        deadline = time.monotonic() + timeout
        while True:
            try:
                found = findwindows.find_elements(title_re=pattern, backend="uia",
                                                  top_level_only=True, visible_only=True)
            except Exception:
                found = []
            if found:
                front = _foreground_handle()
                return next((f.handle for f in found if f.handle == front), found[0].handle)
            if time.monotonic() >= deadline:
                return None
            time.sleep(0.3)

    def _top_windows(self) -> list:
        from pywinauto import findwindows
        try:
            return [f.handle for f in findwindows.find_elements(backend="uia", top_level_only=True, visible_only=True)
                    if (f.name or "").strip()]
        except Exception:
            return []

    def _launch(self, program: str, timeout: float = 20.0) -> int:
        """Starts an exe, Start-menu app or URI; returns its window (Store apps: any new window)."""
        before = set(self._top_windows())
        started = None
        try:
            started = self._Application(backend="uia").start(program, wait_for_idle=False)
        except Exception as first:
            try:
                os.startfile(program)
            except OSError:
                app_id = _start_menu_app_id(program)
                if not app_id:
                    raise RuntimeError(f"Could not start '{program}': {_detail(first)}") from first
                subprocess.Popen(["explorer.exe", f"shell:AppsFolder\\{app_id}"])
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            time.sleep(0.4)
            if started is not None:
                try:
                    wins = [w for w in started.windows() if w.is_visible() and w.window_text()]
                    if wins:
                        return wins[0].handle
                except Exception:
                    pass
            new = [h for h in self._top_windows() if h not in before]
            if new:
                front = _foreground_handle()
                return front if front in new else new[0]
        raise RuntimeError(f"'{program}' was started but no window appeared within {int(timeout)}s.")

    def is_connected(self) -> bool:
        return self._win is not None

    def focus(self) -> str:
        self._ensure_connected()
        try:
            self._win.set_focus()
            return "Window focused"
        except Exception as e:
            return f"Focus failed: {e}"

    def _ensure_connected(self):
        if not self._win:
            raise RuntimeError("Not connected. Use d.connect('window title') first.")



    # ── Role categories for element hinting ──
    _INPUT_TYPES = {"Edit", "Document"}
    _CLICKABLE_TYPES = {"Button", "Hyperlink", "MenuItem", "TabItem", "ListItem", "TreeItem", "DataItem"}
    _TOGGLEABLE_TYPES = {"CheckBox", "RadioButton"}
    _SELECTION_TYPES = {"ComboBox", "Slider", "Spinner"}

    def elements(self, depth: int = 3) -> str:
        self._ensure_connected()
        items = []
        self._collect_elements(self._win.wrapper_object(), items, depth=depth, current_depth=0)

        if not items:
            return "No interactive elements found"

        groups = {
            "INPUT FIELDS (writable — use write_text)": [],
            "CLICKABLE (use click)": [],
            "TOGGLEABLE (use toggle_check)": [],
            "SELECTION (use select)": [],
            "OTHER": [],
        }
        idx = 0
        for el in items:
            t = el["type"]
            entry = (
                f'  [{idx}] <{t}> "{el["name"]}" '
                f'(auto_id="{el["auto_id"]}", enabled={el["enabled"]})'
            )
            idx += 1
            if t in self._INPUT_TYPES:
                groups["INPUT FIELDS (writable — use write_text)"].append(entry)
            elif t in self._CLICKABLE_TYPES:
                groups["CLICKABLE (use click)"].append(entry)
            elif t in self._TOGGLEABLE_TYPES:
                groups["TOGGLEABLE (use toggle_check)"].append(entry)
            elif t in self._SELECTION_TYPES:
                groups["SELECTION (use select)"].append(entry)
            else:
                groups["OTHER"].append(entry)

        lines = [f"Found {len(items)} elements:"]
        for group_name, entries in groups.items():
            if entries:
                lines.append(f"\n── {group_name} ({len(entries)}) ──")
                lines.extend(entries)
        return "\n".join(lines)

    def _collect_elements(self, wrapper, result, depth, current_depth):
        if current_depth > depth:
            return

        interactive_types = {
            "Button", "Edit", "ComboBox", "CheckBox", "RadioButton",
            "ListItem", "MenuItem", "TabItem", "Hyperlink", "Slider",
            "Spinner", "TreeItem", "DataItem", "Text", "Document",
        }

        try:
            children = wrapper.children()
        except Exception:
            return

        for child in children:
            try:
                ctrl_type = child.element_info.control_type or ""
                name = child.element_info.name or ""
                auto_id = child.element_info.automation_id or ""
                enabled = child.is_enabled()

                if ctrl_type in interactive_types and (name or auto_id):
                    result.append({
                        "type": ctrl_type,
                        "name": name,
                        "auto_id": auto_id,
                        "enabled": enabled,
                        "_wrapper": child,
                    })
            except Exception:
                pass

            self._collect_elements(child, result, depth, current_depth + 1)

    def _find(self, query: str, control_type: str = None, timeout: float = 5.0, any_type: bool = False):
        """Finds a control by exact name, automation id, then partial name, within `timeout`."""
        self._ensure_connected()
        types = [control_type] if control_type else [None]
        if control_type and any_type:
            types.append(None)
        specs = []
        for ct in types:
            for crit in ({"title": query}, {"auto_id": query}, {"title_re": f"(?i).*{re.escape(query)}.*"}):
                kw = dict(crit, enabled_only=True, found_index=0)
                if ct:
                    kw["control_type"] = ct
                specs.append(kw)
        deadline = time.monotonic() + max(0.0, float(timeout or 0))
        while True:
            for kw in specs:
                try:
                    el = self._win.child_window(**kw)
                    el.wait("exists visible", timeout=0)
                    return el
                except Exception:
                    continue
            if time.monotonic() >= deadline:
                break
            time.sleep(0.25)
        return self._scan_descendants(query, types)

    def _scan_descendants(self, query: str, types: list):
        q = query.lower()
        try:
            descendants = self._win.descendants()
        except Exception:
            return None
        for ct in types:
            for desc in descendants:
                try:
                    info = desc.element_info
                    if ct is not None and info.control_type != ct:
                        continue
                    if q in (info.name or "").lower() or q in (info.automation_id or "").lower():
                        return desc
                except Exception:
                    continue
        return None



    def click(self, name: str, timeout: float = 5.0) -> str:
        el = self._find(name, timeout=timeout)
        if not el:
            raise RuntimeError(
                f"click('{name}') failed: element not found.\n"
                f"Use d.elements() to see available elements."
            )

        try:
            iface = el.iface_invoke
            if iface:
                iface.Invoke()
                time.sleep(0.2)
                return f"Invoked '{name}' (Invoke pattern, no mouse)"
        except Exception:
            pass

        try:
            iface = el.iface_toggle
            if iface:
                iface.Toggle()
                time.sleep(0.2)
                return f"Toggled '{name}' (Toggle pattern, no mouse)"
        except Exception:
            pass

        try:
            iface = el.iface_select
            if iface:
                iface.Select()
                time.sleep(0.2)
                return f"Selected '{name}' (Selection pattern, no mouse)"
        except Exception:
            pass

        try:
            el.click_input()
            time.sleep(0.2)
            return f"Clicked '{name}' (click_input)"
        except Exception as e:
            raise RuntimeError(f"click('{name}') all strategies failed: {e}")

    def write_text(self, name: str, value: str, timeout: float = 5.0) -> str:
        el = self._find(name, control_type="Edit", timeout=timeout, any_type=True)
        if not el:
            raise RuntimeError(
                f"fill('{name}') failed: text field not found.\n"
                f"Use d.elements() to see available elements."
            )

        method = None
        try:
            iface = el.iface_value
            if iface:
                iface.SetValue(value)
                time.sleep(0.1)
                method = "Value pattern"
        except Exception:
            pass

        if not method:
            try:
                el.set_edit_text(value)
                time.sleep(0.1)
                method = "set_edit_text"
            except Exception:
                pass

        if not method:
            # Clipboard paste fallback for fast/lossless pasting of special keys.
            try:
                if _set_clipboard(value):
                    el.set_focus()
                    time.sleep(0.05)
                    el.type_keys("^a{DELETE}", with_spaces=True)
                    el.type_keys("^v", with_spaces=True)
                    time.sleep(0.1)
                    method = "clipboard_paste"
            except Exception:
                pass

        if not method:
            try:
                el.set_focus()
                el.type_keys("^a{DELETE}", with_spaces=True)
                # Escape special characters so literal text is typed verbatim.
                el.type_keys(_escape_type_keys(value), with_spaces=True)
                method = "type_keys"
            except Exception as e:
                raise RuntimeError(f"fill('{name}') all strategies failed: {e}")


        readback = None
        verified = False
        try:
            texts = el.texts()
            if texts:
                readback = texts[0] if len(texts) == 1 else "".join(texts)
        except Exception:
            pass
        if readback is None:
            try:
                iface = el.iface_value
                if iface:
                    readback = iface.CurrentValue
            except Exception:
                pass

        chars_sent = len(value)
        if readback is not None:
            chars_verified = len(readback)
            verified = readback.strip() == value.strip()
            match_str = "MATCH" if verified else f"MISMATCH (got: '{readback[:50]}')"
            return (
                f"Filled '{name}' | method={method} | "
                f"chars_sent={chars_sent}, chars_verified={chars_verified}, {match_str}"
            )
        else:
            return (
                f"Filled '{name}' | method={method} | "
                f"chars_sent={chars_sent}, readback=unavailable (verify manually)"
            )

    def read_text(self, name: str = None, timeout: float = 5.0) -> str:
        self._ensure_connected()

        if name is None:
            all_text = []

            # Strategy 1: Try descendants' texts (deep read)
            try:
                descendants = self._win.descendants()
                for child in descendants:
                    try:
                        t = child.window_text()
                        if t and t.strip() and len(t.strip()) > 1:
                            all_text.append(t.strip())
                    except Exception:
                        continue
            except Exception:
                pass

            # Strategy 2: Try known editor control types directly
            if not all_text or all(len(t) < 50 for t in all_text):
                for ctrl_type in ["Edit", "Document", "RichEdit20W", "RichEditD2DPT"]:
                    try:
                        edit = self._win.child_window(control_type=ctrl_type)
                        if edit.exists(timeout=1):
                            val = edit.window_text()
                            if val and val.strip():
                                # Editor content found — return it with window title
                                title = self._win.window_text()
                                return f"Window: {title}\nContent:\n{val}"
                    except Exception:
                        continue

            if all_text:
                return "\n".join(dict.fromkeys(all_text))  # deduplicate, preserve order

            # Strategy 3: Fallback to basic window text
            return self._win.window_text()

        el = self._find(name, timeout=timeout)

        # Special case: if name is a control type name (like 'Edit'),
        # _find may match a menu/label instead of the actual control.
        # Try control_type search as fallback for known editor types.
        _EDITOR_TYPES = {"Edit", "Document", "RichEdit20W", "RichEditD2DPT"}
        if name in _EDITOR_TYPES:
            try:
                ctrl = self._win.child_window(control_type=name)
                if ctrl.exists(timeout=2):
                    val = ctrl.window_text()
                    if val and val.strip() and val.strip() != name:
                        return val
            except Exception:
                pass

        if not el:
            raise RuntimeError(f"text('{name}') failed: element not found")

        # Try IAccessible value (for value-bearing controls)
        try:
            iface = el.iface_value
            if iface:
                val = iface.CurrentValue
                if val and val.strip():
                    return val
        except Exception:
            pass

        # Try legacy text pattern
        try:
            from pywinauto.uia_defines import IUIA
            import comtypes
            text_pattern = el.iface_text
            if text_pattern:
                val = text_pattern.DocumentRange.GetText(-1)
                if val and val.strip():
                    return val
        except Exception:
            pass

        try:
            return el.window_text()
        except Exception:
            return el.element_info.name or ""

    def select(self, name: str, option: str, timeout: float = 5.0) -> str:
        el = self._find(name, control_type="ComboBox", timeout=timeout, any_type=True)
        if not el:
            raise RuntimeError(f"select('{name}') failed: dropdown not found")

        try:
            el.select(option)
            time.sleep(0.2)
            return f"Selected '{option}' in '{name}'"
        except Exception:
            pass

        try:
            try:
                el.expand()
                time.sleep(0.3)
            except Exception:
                pass
            item = el.child_window(title=option)
            item.click_input()
            time.sleep(0.2)
            return f"Selected '{option}' in '{name}'"
        except Exception as e:
            raise RuntimeError(f"select('{name}', '{option}') failed: {e}")

    def toggle_check(self, name: str, state: bool = True, timeout: float = 5.0) -> str:
        el = self._find(name, control_type="CheckBox", timeout=timeout, any_type=True)
        if not el:
            raise RuntimeError(f"check('{name}') failed: checkbox not found")

        try:
            current = el.get_toggle_state()
            desired = 1 if state else 0
            if current != desired:
                el.toggle()
                time.sleep(0.1)
            action = "Checked" if state else "Unchecked"
            return f"{action} '{name}' (Toggle pattern, no mouse)"
        except Exception as e:
            raise RuntimeError(f"check('{name}') failed: {e}")

    def click_menu(self, path: str) -> str:
        """Click a menu item by path (e.g. 'File -> Save As')."""
        self._ensure_connected()
        # Normalize arrow separators for pywinauto
        path = path.replace(" -> ", "->").replace("-> ", "->").replace(" ->", "->")
        try:
            self._win.menu_select(path)
            time.sleep(0.3)
            return f"Menu: {path}"
        except Exception as e:
            raise RuntimeError(f"menu('{path}') failed: {e}")

    def type_keys(self, keystrokes: str, literal: bool = False) -> str:
        """Presses shortcuts ('ctrl+s'), sends pywinauto keys ('^s', '{ENTER}') and types other text."""
        self._ensure_connected()
        if literal:
            seq = _escape_type_keys(keystrokes)
        else:
            presses = parse_keys(keystrokes)
            seq = to_pywinauto(presses) if presses else _pywinauto_keys(keystrokes)
        try:
            try:
                self._win.type_keys(seq, with_spaces=True)
            except Exception as e:
                # Safe to retry: the COMError comes from focusing, before any key is sent.
                if type(e).__name__ != "COMError":
                    raise
                time.sleep(0.6)
                self._win.type_keys(seq, with_spaces=True)
            time.sleep(0.1)
            return f"Sent keys: {keystrokes}"
        except Exception as e:
            raise RuntimeError(f"keys('{keystrokes}') failed: {_detail(e)}")



    def ui_tree(self, depth: int = 4) -> str:
        self._ensure_connected()
        lines = []
        self._print_tree(self._win.wrapper_object(), lines, depth=depth, indent=0)
        return "\n".join(lines[:200])

    def _print_tree(self, wrapper, lines, depth, indent):
        if indent > depth:
            return
        try:
            info = wrapper.element_info
            name = info.name or ""
            ctrl = info.control_type or ""
            aid = info.automation_id or ""
            prefix = "  " * indent
            display = f'{prefix}<{ctrl}> "{name[:40]}"'
            if aid:
                display += f" [id={aid}]"
            lines.append(display)
        except Exception:
            return

        try:
            for child in wrapper.children():
                self._print_tree(child, lines, depth, indent + 1)
        except Exception:
            pass

    def screenshot(self, path: str = "desktop_screenshot.png") -> str:
        """Screenshot the connected window, falling back to full-screen if not connected."""
        if not self._win:
            from ..utils import screenshot as _full_screenshot
            return _full_screenshot(path)
        try:
            img = self._win.capture_as_image()
            img.save(path)
            result = f"Window screenshot saved: {path}"
            try:
                from proxima_agent.tools.attach import note_screenshot
                result += note_screenshot(path)
            except Exception:
                pass
            return result
        except Exception as e:
            return f"Screenshot failed: {e}"



    def close(self) -> str:
        self._ensure_connected()
        try:
            self._win.close()
            self._win = None
            self._app = None
            return "Window closed"
        except Exception as e:
            return f"Close failed: {e}"

    def __repr__(self):
        win = self._win.window_text() if self._win else "not connected"
        return f'Desktop(backend="windows", window="{win}")'

    # Backward-compatible aliases
    fill = write_text
    text = read_text
    check = toggle_check
    menu = click_menu
    keys = type_keys
    tree = ui_tree

    # Synonym aliases
    list_windows = windows
    attach = connect
    open = connect
    elements_list = elements
    list_elements = elements
    click_element = click
    click_button = click
    press = click
    input_text = write_text
    set_text = write_text
    enter_text = write_text
    get_text = read_text
    read = read_text
    select_option = select
    toggle = toggle_check
    click_menu_item = click_menu
    send_keys = type_keys
    capture = screenshot
    screen_shot = screenshot
