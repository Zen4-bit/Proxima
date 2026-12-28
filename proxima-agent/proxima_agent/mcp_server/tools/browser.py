"""Browser tools that drive the agent's Chrome window."""
import json
import os
from typing import Annotated, Literal, Optional

from mcp.server.mcpserver import Image
from pydantic import Field

from ...tools.browser_cdp import DialogOpen, PageBlocked
from .. import resources
from ..policy import scan_ui
from ._common import fail, resolve_path, short

_MAX_ELEMENTS = 60


def _elements(b, limit: int = _MAX_ELEMENTS) -> str:
    try:
        items = json.loads(b.dump_interactive_elements() or "[]")
    except PageBlocked:
        raise
    except Exception:
        return ""
    rows = []
    for el in items[:limit]:
        label = short(el.get("label") or el.get("text") or el.get("placeholder") or "", 60)
        role = el.get("role") or el.get("tag") or "element"
        rows.append(f"  - {role} '{label}' at ({el.get('x', 0)},{el.get('y', 0)})")
    more = f"\n  ... {len(items) - limit} more" if len(items) > limit else ""
    return ("Interactive elements:\n" + "\n".join(rows) + more) if rows else "No interactive elements found."


def _state(b, with_elements: bool = True) -> str:
    parts = []
    try:
        parts.append(f"URL: {b.url()}\nTitle: {b.title()}")
    except PageBlocked:
        raise
    except Exception:
        parts.append("URL: (unavailable)")
    try:
        dialog = b._js("!!document.querySelector('dialog[open],[role=dialog],[aria-modal=true]')")
        if dialog:
            parts.append("A dialog or popup is open on the page.")
    except PageBlocked:
        raise
    except Exception:
        pass
    if with_elements:
        parts.append(_elements(b))
    return "\n".join(p for p in parts if p)


def _after(b, message: str, with_elements: bool = True) -> str:
    b.after_action()
    return f"{message}\n{_state(b, with_elements)}"


def _dialog_text(d: dict) -> str:
    kind = d.get("type") or "dialog"
    message = d.get("message", "")
    if kind == "beforeunload":
        shown = "The page is asking \"Leave this page?\": changes made on it may not be saved."
        how = "Answer with browser_dialog: accept=true to leave, accept=false to stay."
    elif kind == "prompt":
        shown = f"The page is showing a prompt dialog that asks for text: {message!r}"
        how = (f"Answer with browser_dialog: accept=true and the text to enter (the page suggests "
               f"{d.get('default', '')!r}), or accept=false to cancel.")
    else:
        shown = f"The page is showing a {kind} dialog: {message!r}"
        how = "Answer with browser_dialog: accept=true for OK, accept=false for Cancel."
    return f"{shown}\nNothing on the page responds until it is answered. {how}"


def _dialog_risks() -> list:
    """Risks of accepting the open dialog, judged by its text like a button."""
    try:
        d = resources.browser.run(lambda b: b.dialog())
    except Exception:
        return []
    return scan_ui(d.get("message", "")) if d else []


# Visible text of what a click or Enter would press, for the risk scan.
_TARGET_TEXT_JS = """((target, x, y) => {
  const label = (el) => !el ? '' : [el.innerText, el.value, el.getAttribute('aria-label'),
      el.getAttribute('title'), el.getAttribute('alt')].filter(Boolean).join(' ').replace(/\\s+/g, ' ').slice(0, 300);
  let el = null;
  if (x !== null && y !== null) el = document.elementFromPoint(x, y);
  else if (target) { try { el = document.querySelector(target); } catch (e) { el = null; } }
  if (!el) return '';
  return label(el.closest('button,a,[role=button],[role=link],input,label,summary,[onclick]') || el);
})"""

_SUBMIT_TEXT_JS = """((field) => {
  const norm = (s) => (s || '').toString().toLowerCase().trim();
  let el = null;
  if (field) {
    try { el = document.querySelector(field); } catch (e) { el = null; }
    if (!el) {
      const f = norm(field);
      el = [...document.querySelectorAll('input,textarea,select,[contenteditable=true]')].find((e) =>
        [e.getAttribute('aria-label'), e.placeholder, e.name, e.id, e.labels && e.labels[0] && e.labels[0].innerText]
          .some((v) => norm(v) && (norm(v) === f || norm(v).includes(f))));
    }
  }
  el = el || document.activeElement;
  if (!el) return '';
  const own = el.matches && el.matches('button,a,[role=button],input[type=submit]')
    ? (el.innerText || el.value || el.getAttribute('aria-label') || '') : '';
  const form = el.form || (el.closest && el.closest('form'));
  if (!form) return own;
  const buttons = [...form.querySelectorAll('button,input[type=submit],[role=button]')]
    .map((b) => b.innerText || b.value || b.getAttribute('aria-label') || '');
  return [own, ...buttons].join(' | ').slice(0, 600);
})"""


def _page_risks(target=None, x=None, y=None, submit_field=None, enter=False) -> list:
    """Risks of a click or Enter press, judged by the element it would actually press."""
    texts = [target or ""]
    try:
        if enter or submit_field is not None:
            code = f"{_SUBMIT_TEXT_JS}({json.dumps(submit_field)})"
        else:
            code = f"{_TARGET_TEXT_JS}({json.dumps(target)}, {json.dumps(x)}, {json.dumps(y)})"
        found = resources.browser.run(lambda b: b._js(code))
        if isinstance(found, str):
            texts.append(found)
    except Exception:
        pass
    return scan_ui(*texts)


def _presses_enter(keys: str) -> bool:
    return any(k.strip().lower() in ("enter", "return", "numpadenter") for k in (keys or "").split("+"))


def register(kit) -> None:
    def run(fn):
        """Runs one browser step; an opened dialog becomes the result and page notes are prepended."""
        def step(b):
            b.begin_action()
            try:
                out = fn(b)
            except DialogOpen as d:
                out = _dialog_text(d.dialog)
            notes = b.take_notes()
            if notes:
                out = [notes, *out] if isinstance(out, list) else f"{notes}\n{out}"
            return out
        return resources.browser.run(step)

    @kit.tool("browser", title="Open web page", open_world=True, summary=lambda p: f"Open {p['url']}")
    def browser_open(
        url: str,
        new_tab: Annotated[bool, Field(description="Open in a new tab instead of the current one.")] = False,
    ) -> str:
        """Open a URL in the agent's Chrome window. The window keeps the user's
        logins between sessions. Returns the page title, URL and clickable elements."""
        if "://" not in url and not url.startswith("about:"):
            url = "https://" + url

        def go(b):
            if new_tab:
                b.new_tab(url)
            else:
                b.goto(url)
            return _state(b)
        return run(go)

    @kit.tool("browser", title="Page state", read_only=True, summary=lambda p: "Check browser page")
    def browser_state(
        include_elements: bool = True,
        include_text: Annotated[bool, Field(description="Also return the page's main text.")] = False,
    ) -> str:
        """Current URL, title, open dialog and clickable elements of the active tab."""
        def look(b):
            out = _state(b, include_elements)
            if include_text:
                out += "\n\n" + b.read_content(max_chars=15000)
            return out
        return run(look)

    @kit.tool("browser", title="Click on page", open_world=True,
              summary=lambda p: f"Click '{p.get('target') or (p.get('x'), p.get('y'))}'",
              risks=lambda p: _page_risks(target=p.get("target"), x=p.get("x"), y=p.get("y")))
    def browser_click(
        target: Annotated[Optional[str], Field(description="Visible text, label or CSS selector of what to click.")] = None,
        x: Optional[int] = None,
        y: Optional[int] = None,
        button: Literal["left", "right", "double"] = "left",
    ) -> str:
        """Click an element by its visible text/label/selector, or at x,y page
        coordinates. Returns the page state after the click."""
        def click(b):
            if target:
                if button == "left":
                    msg = b.click_text(target)
                elif button == "double":
                    b.double_click(target)
                    msg = f"Double-clicked '{target}'"
                else:
                    b.right_click(target)
                    msg = f"Right-clicked '{target}'"
            elif x is not None and y is not None:
                if button == "double":
                    b.double_click(x, y)
                elif button == "right":
                    b.right_click(x, y)
                else:
                    b.click(x, y)
                msg = f"Clicked at ({x}, {y})"
            else:
                fail("Give the target text, or both x and y.")
            return _after(b, msg or "Clicked")
        return run(click)

    @kit.tool("browser", title="Type into field", open_world=True,
              summary=lambda p: f"Type into '{p['field']}'" + (" and press Enter" if p.get("submit") else ""),
              risks=lambda p: _page_risks(submit_field=p["field"]) if p.get("submit") else [])
    def browser_type(
        field: Annotated[str, Field(description="Label, placeholder, name or CSS selector of the input.")],
        text: str,
        submit: Annotated[bool, Field(description="Press Enter after typing.")] = False,
    ) -> str:
        """Fill one input field (works with React/Vue/Angular forms). Use one call
        per field; do not tab between fields."""
        def fill(b):
            msg = b.write_text(field, text) or f"Typed into '{field}'"
            if submit:
                b.press("Enter")
                msg += " and pressed Enter"
            return _after(b, msg, with_elements=submit)
        return run(fill)

    @kit.tool("browser", title="Press keys", open_world=True, summary=lambda p: f"Press {p['keys']}",
              risks=lambda p: _page_risks(enter=True) if _presses_enter(p["keys"]) else [])
    def browser_press(
        keys: Annotated[str, Field(description="A key like 'Enter', 'Escape', 'ArrowDown', or a combo like 'ctrl+a'.")],
    ) -> str:
        """Press a key or key combination in the page (goes to the focused element)."""
        def press(b):
            if "+" in keys and len(keys) > 1:
                b.hotkey(*[k.strip() for k in keys.split("+") if k.strip()])
            else:
                b.press(keys)
            return _after(b, f"Pressed {keys}", with_elements=False)
        return run(press)

    @kit.tool("browser", title="Scroll page", summary=lambda p: f"Scroll {p.get('direction', 'down')}")
    def browser_scroll(direction: Literal["down", "up"] = "down", amount: int = 700) -> str:
        """Scroll the page to load or reveal more content."""
        def scroll(b):
            b.scroll_down(amount) if direction == "down" else b.scroll_up(amount)
            return _after(b, f"Scrolled {direction} {amount}px")
        return run(scroll)

    @kit.tool("browser", title="Choose dropdown option", summary=lambda p: f"Select '{p['option']}' in '{p['field']}'")
    def browser_select(field: str, option: str) -> str:
        """Pick an option in a <select> dropdown by its label or value."""
        return run(lambda b: _after(b, str(b.select(field, option) or f"Selected '{option}'"), False))

    @kit.tool("browser", title="Tick checkbox", summary=lambda p: f"Set '{p['field']}' to {p.get('checked', True)}")
    def browser_checkbox(field: str, checked: bool = True) -> str:
        """Check or uncheck a checkbox or toggle by its label."""
        return run(lambda b: _after(b, str(b.toggle_check(field, checked) or "Done"), False))

    @kit.tool("browser", title="Read page", read_only=True, summary=lambda p: f"Read page ({p.get('mode', 'content')})")
    def browser_read(
        mode: Annotated[Literal["content", "text", "records", "html"], Field(
            description="content = main article as Markdown; text = all visible text; "
                        "records = repeated items (lists, tables, results) as data; html = raw HTML.")] = "content",
        max_chars: int = 20000,
    ):
        """Read the current page. Prefer 'records' for lists/search results/tables and
        'content' for articles and docs."""
        def read(b):
            if mode == "records":
                records = b.extract_records()
                if records:
                    return json.dumps(records, ensure_ascii=False, indent=1)
                return ("No repeated items (list, table or results) were found on this page. "
                        "Its main content:\n\n" + b.read_content(max_chars=max_chars))
            if mode == "text":
                return b.read_text()[:max_chars]
            if mode == "html":
                return b.read_html()[:max_chars]
            return b.read_content(max_chars=max_chars)
        return run(read)

    @kit.tool("browser", title="Browser screenshot", read_only=True, summary=lambda p: "Screenshot of the page")
    def browser_screenshot():
        """Picture of the visible part of the page, returned as an image."""
        path = resources.capture_path("page")
        run(lambda b: b.screenshot(path))
        return [f"Saved: {path}", Image(path=path)]

    @kit.tool("browser", title="Tabs", summary=lambda p: f"Tabs: {p.get('action', 'list')}")
    def browser_tabs(
        action: Literal["list", "switch", "new", "close"] = "list",
        index: Annotated[Optional[int], Field(description="Tab number from the list, for switch.")] = None,
        url: Optional[str] = None,
    ) -> str:
        """List tabs, switch to a tab by its number, open a new tab, or close the
        current tab."""
        def tabs(b):
            if action == "switch":
                if index is None:
                    fail("Give the tab number from the tab list.")
                b.switch_tab(index)
                return _state(b)
            if action == "new":
                target = url or "about:blank"
                if "://" not in target and not target.startswith("about:"):
                    target = "https://" + target
                b.new_tab(target)
                return _state(b)
            if action == "close":
                closed = b.close_tab()
                return f"{closed}\n{b.tabs()}"
            return b.tabs()
        return run(tabs)

    @kit.tool("browser", title="Back, forward or reload", summary=lambda p: f"Browser {p['action']}")
    def browser_navigate(action: Literal["back", "forward", "reload"]) -> str:
        """Go back, go forward, or reload the current page."""
        def nav(b):
            getattr(b, action)()
            return _state(b)
        return run(nav)

    @kit.tool("browser", title="Wait for page content", read_only=True, summary=lambda p: f"Wait for '{p['text']}'")
    def browser_wait(text: Annotated[str, Field(description="Text, label or selector to wait for.")], timeout: int = 15) -> str:
        """Wait until something appears on the page (after a slow load or submit)."""
        def wait(b):
            try:
                el = b.wait_for(text, timeout=float(timeout))
            except RuntimeError:
                fail(f"'{text}' did not appear within {timeout}s.")
            return f"Found '{el.get('found', text)}' at ({el.get('x')}, {el.get('y')})"
        return run(wait)

    @kit.tool("browser", title="Run JavaScript in page", open_world=True,
              summary=lambda p: "Run JavaScript: " + short(p["code"], 70), details=lambda p: p["code"])
    def browser_run_js(code: Annotated[str, Field(description="A JavaScript expression; its value is returned. Promises are awaited.")]) -> str:
        """Evaluate JavaScript in the current page and return the result. A thrown
        error is reported as an error with the JavaScript message."""
        def js(b):
            value = b.run_js(code)
            if value is None:
                return "(no value returned)"
            return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
        return run(js)

    @kit.tool("browser", title="Answer page dialog", open_world=True,
              summary=lambda p: "Answer the page's dialog with " + ("OK" if p.get("accept", True) else "Cancel"),
              risks=lambda p: _dialog_risks() if p.get("accept", True) else [])
    def browser_dialog(
        accept: Annotated[bool, Field(description="True for OK (or Leave), False for Cancel (or Stay).")] = True,
        text: Annotated[Optional[str], Field(description="The text to enter, for a prompt dialog.")] = None,
    ) -> str:
        """Answer the confirm, prompt or "leave this page?" dialog the page is showing.
        Plain alerts are closed by themselves and reported."""
        return run(lambda b: f"{b.answer_dialog(accept, text)}\n{_state(b)}")

    @kit.tool("browser", title="Upload file to page", open_world=True,
              summary=lambda p: "Upload " + ", ".join(os.path.basename(str(f)) for f in p["files"]) + " to the page",
              details=lambda p: "\n".join(resolve_path(str(f)) for f in p["files"]))
    def browser_upload(
        files: Annotated[list[str], Field(description="Files on this PC to attach: absolute paths, or relative to the working folder.")],
        field: Annotated[Optional[str], Field(description="Label, name, upload-button text or CSS selector of the file field. "
                                                          "Can be left out when the page has only one.")] = None,
    ) -> str:
        """Attach files from this PC to a file field on the page, as if the user picked
        them in the file dialog. Works with hidden fields behind an Upload button."""
        kit.ensure_not_blocked("read_files")
        paths = [resolve_path(str(f)) for f in files]
        missing = [f for f in paths if not os.path.isfile(f)]
        if missing:
            fail("Not found, or not a file: " + ", ".join(missing))
        return run(lambda b: _after(b, b.upload_files(field, paths)))

    @kit.tool("browser", title="Drag on page", summary=lambda p: "Drag on page")
    def browser_drag(from_x: int, from_y: int, to_x: int, to_y: int) -> str:
        """Drag with the mouse from one point of the page to another (sliders, drag and drop)."""
        return run(lambda b: (b.drag(from_x, from_y, to_x, to_y), _after(b, "Dragged", False))[1])
