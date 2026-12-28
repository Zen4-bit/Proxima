"""Live tests of the agent browser against a headless Chrome with a temp profile."""
import http.server
import json
import os
import shutil
import socket
import subprocess
import tempfile
import threading
import time
import unittest
import urllib.request

PAGE = """<!doctype html><html><head><title>Main page</title></head><body>
<h1>Results</h1>
<div id="list">%s</div>
<div style="height:4000px"></div>
</body></html>""" % "".join(
    f'<div class="card"><a href="/item/{i}"><h3>Item {i}</h3></a><p>Price {i * 10} USD, in stock</p></div>'
    for i in range(1, 9)
)
PLAIN = "<!doctype html><html><head><title>Plain</title></head><body><p>Just one paragraph.</p></body></html>"
SHOP = """<!doctype html><html><head><title>Shop</title><style>body{margin:0} button{display:block;width:300px;height:60px}</style></head><body>
<button id="go" style="position:absolute;left:0;top:0">Place your order</button>
<button id="other" style="position:absolute;left:0;top:100px">Show details</button>
<form id="pay" style="position:absolute;top:200px"><input name="coupon" placeholder="Coupon code"><button type="submit">Pay now</button></form>
<form id="search" style="position:absolute;top:300px"><input name="q" placeholder="Search"><button type="submit">Search</button></form>
</body></html>"""
LOGIN = """<!doctype html><html><head><title>Login</title></head><body>
<input name="email" value="ravi@example.com"><input type="password" name="pw" value="hunter2secret">
<input name="card_number" value="4111111111111111"><input type="hidden" name="csrf" value="tok123">
</body></html>"""
DIALOGS = """<!doctype html><html><head><title>Dialogs</title></head><body>
<button onclick="alert('Hello there')">Say hi</button>
<button onclick="document.title = confirm('Delete this item?') ? 'deleted' : 'kept'">Delete item</button>
<button onclick="document.title = 'name:' + prompt('Your name?', 'guest')">Your name</button>
<button onclick="alert('First'); alert('Second'); document.title = 'after alerts'">Two alerts</button>
</body></html>"""
SPA = """<!doctype html><html><head><title>Loading</title></head><body><div id="app">Loading</div>
<script>addEventListener('load', () => setTimeout(() => {
  document.getElementById('app').textContent = 'Ready content'; document.title = 'Ready'; }, 700));</script>
</body></html>"""
UPLOAD = """<!doctype html><html><head><title>Upload</title></head><body>
<label for="docs">Choose files</label>
<input type="file" id="docs" name="documents" multiple style="display:none"
  onchange="document.getElementById('picked').textContent = [...this.files].map((f) => f.name + ':' + f.size).join(',')">
<div id="picked"></div>
<p>Profile picture <input type="file" name="avatar" accept="image/*"
  onchange="document.getElementById('avatar_picked').textContent = this.files[0].name"></p>
<div id="avatar_picked"></div>
</body></html>"""
LEAVE = """<!doctype html><html><head><title>Editor</title></head><body>
<textarea placeholder="Write here"></textarea>
<script>addEventListener('beforeunload', (e) => { e.preventDefault(); e.returnValue = ''; });</script>
</body></html>"""
SLOW = "<!doctype html><html><head><title>Slow page loaded</title></head><body><p>Finally here.</p></body></html>"
FETCHES = """<!doctype html><html><head><title>Loading</title></head><body><div id="app">Loading</div>
<script>fetch('/data?0.8').then((r) => r.text()).then((t) => {
  document.getElementById('app').textContent = t; document.title = 'Fetched'; });</script>
</body></html>"""
LINKS = """<!doctype html><html><head><title>Links</title></head><body>
<a href="/slow?from-link">Next page</a></body></html>"""


def _free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


class _QuietServer(http.server.ThreadingHTTPServer):
    def handle_error(self, request, client_address):
        pass  # connections drop when Chrome is killed at teardown


class _Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        pages = {"/plain": PLAIN, "/shop": SHOP, "/login": LOGIN, "/dialogs": DIALOGS, "/spa": SPA,
                 "/upload": UPLOAD, "/leave": LEAVE, "/slow": SLOW, "/fetches": FETCHES, "/links": LINKS}
        if self.path.startswith("/nocontent"):
            self.send_response(204)
            self.end_headers()
            return
        if self.path.startswith("/slow"):
            time.sleep(3)
        if self.path.startswith("/data"):
            time.sleep(min(2.0, float(self.path.partition("?")[2] or 0)))
            body = b"Ready content"
        else:
            body = next((v for k, v in pages.items() if self.path.startswith(k)), PAGE).encode()
        self.send_response(200)
        self.send_header("content-type", "text/html; charset=utf-8")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def _chrome_path():
    if os.environ.get("PROXIMA_SKIP_BROWSER_TESTS"):
        return None
    try:
        from proxima_agent.tools import browser_cdp
        return browser_cdp._find_chrome()
    except Exception:
        return None


CHROME = _chrome_path()


@unittest.skipUnless(CHROME, "Chrome not installed (or PROXIMA_SKIP_BROWSER_TESTS set)")
class TestBrowserLive(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.web = _QuietServer(("127.0.0.1", 0), _Handler)
        threading.Thread(target=cls.web.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.web.server_address[1]}"
        cls.port = _free_port()
        cls.profile = tempfile.mkdtemp(prefix="proxima-test-chrome-")
        cls.chrome = subprocess.Popen(
            [CHROME, "--headless=new", f"--remote-debugging-port={cls.port}", f"--user-data-dir={cls.profile}",
             "--no-first-run", "--no-default-browser-check", "--window-size=1200,900", "about:blank"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        deadline = time.time() + 20
        while time.time() < deadline:
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{cls.port}/json/version", timeout=1).close()
                break
            except Exception:
                time.sleep(0.3)
        from proxima_agent.tools import browser_cdp
        cls.mod = browser_cdp
        cls._saved = (browser_cdp.CDP_PORT, browser_cdp.CDP_URL)
        browser_cdp.CDP_PORT = cls.port
        browser_cdp.CDP_URL = f"http://127.0.0.1:{cls.port}"
        cls.b = browser_cdp.ChromeBrowser(connect_only=True)

    @classmethod
    def tearDownClass(cls):
        try:
            cls.b.close()
        except Exception:
            pass
        cls.mod.CDP_PORT, cls.mod.CDP_URL = cls._saved
        cls.chrome.kill()
        try:
            cls.chrome.wait(timeout=10)
        except Exception:
            pass
        cls.web.shutdown()
        shutil.rmtree(cls.profile, ignore_errors=True)

    def test_1_scroll_direction(self):
        self.b.goto(self.base + "/")
        self.assertEqual(self.b.run_js("Math.round(scrollY)"), 0)
        self.b.scroll_down(500)
        time.sleep(0.6)
        down = self.b.run_js("Math.round(scrollY)")
        self.assertGreater(down, 0, "scroll_down must move the page down")
        self.b.scroll_up(500)
        time.sleep(0.6)
        self.assertLess(self.b.run_js("Math.round(scrollY)"), down, "scroll_up must move the page up")

    def test_2_run_js_values_promises_and_errors(self):
        self.assertEqual(self.b.run_js("1 + 1"), 2)
        self.assertEqual(self.b.run_js("Promise.resolve(42)"), 42)
        self.assertEqual(self.b.run_js("new Promise(r => setTimeout(() => r('late'), 300))"), "late")
        self.assertIsNone(self.b.run_js("undefined"))
        self.assertEqual(self.b.run_js("({a: 1})"), {"a": 1})
        with self.assertRaises(RuntimeError) as ctx:
            self.b.run_js("throw new Error('boom here')")
        self.assertIn("boom here", str(ctx.exception))
        with self.assertRaises(RuntimeError):
            self.b.run_js("Promise.reject(new Error('rejected'))")

    def test_3_records(self):
        self.b.goto(self.base + "/")
        records = self.b.extract_records()
        self.assertGreaterEqual(len(records), 8, records)
        self.assertIn("Item 1", json.dumps(records))

    def test_4_tabs_open_switch_close(self):
        self.b.goto(self.base + "/")
        first = self.b._tab_id
        self.b.new_tab(self.base + "/plain#section-2")
        self.assertNotEqual(self.b._tab_id, first)
        self.assertTrue(self.b.url().endswith("/plain#section-2"), self.b.url())
        listing = self.b.tabs()
        self.assertIn("(current)", listing)
        self.assertIn("2 tabs", listing)

        closed = self.b.close_tab()
        self.assertIn("Plain", closed)
        self.assertEqual(self.b._tab_id, first, "after closing, work continues in the remaining tab")
        self.assertEqual(self.b.title(), "Main page")

        last = self.b.close_tab()
        self.assertIn("Main page", last)
        tabs = [t for t in self.b._get_tabs() if self.b._is_webpage_tab(t)]
        self.assertEqual(len(tabs), 1, "closing the last tab leaves one blank tab")
        self.assertEqual(self.b.run_js("1"), 1, "the browser still works")

    def test_6_payment_clicks_are_recognised_however_they_are_aimed(self):
        from proxima_agent.mcp_server import resources
        from proxima_agent.mcp_server.tools import browser as browser_tools
        saved = resources.browser._browser
        resources.browser._browser = self.b
        try:
            self.b.goto(self.base + "/shop")
            kinds = lambda risks: sorted(r.type for r in risks)
            self.assertEqual(kinds(browser_tools._page_risks(target="#go")), ["money"], "CSS selector")
            self.assertEqual(kinds(browser_tools._page_risks(x=50, y=30)), ["money"], "screen point")
            self.assertEqual(kinds(browser_tools._page_risks(target="#other")), [])
            self.assertEqual(kinds(browser_tools._page_risks(submit_field="coupon")), ["money"], "Enter in a pay form")
            self.assertEqual(kinds(browser_tools._page_risks(submit_field="q")), [], "Enter in a search box")
        finally:
            resources.browser._browser = saved

    def test_7_page_snapshot_never_shows_password_or_card_values(self):
        from proxima_agent.tools import state_probe
        self.b.goto(self.base + "/login")
        fields = "\n".join(self.b.eval_js(state_probe._FORM_FIELDS_JS) or [])
        self.assertIn("ravi@example.com", fields)
        self.assertNotIn("hunter2secret", fields)
        self.assertNotIn("4111111111111111", fields)
        self.assertNotIn("tok123", fields)
        self.assertIn("(value hidden)", fields)

    def tearDown(self):
        # Close any dialog a failed test left open.
        try:
            if self.b.dialog():
                self.b.answer_dialog(False)
        except Exception:
            pass
        self.b.take_notes()

    def test_8_alerts_are_closed_and_reported(self):
        self.b.goto(self.base + "/dialogs")
        self.b.begin_action()
        self.b.click_text("Say hi")
        self.b.after_action()
        self.assertIn("Hello there", self.b.take_notes())
        self.assertEqual(self.b.run_js("1 + 1"), 2, "the page works after the alert")
        self.b.begin_action()
        self.b.click_text("Two alerts")
        self.b.after_action()
        notes = self.b.take_notes()
        self.assertIn("First", notes)
        self.assertIn("Second", notes)
        self.assertEqual(self.b.title(), "after alerts")

    def test_9_confirm_waits_for_an_answer(self):
        self.b.goto(self.base + "/dialogs")
        self.b.begin_action()
        with self.assertRaises(self.mod.DialogOpen) as ctx:
            self.b.click_text("Delete item")
            self.b.after_action()
        self.assertEqual(ctx.exception.dialog["type"], "confirm")
        self.assertEqual(ctx.exception.dialog["message"], "Delete this item?")
        started = time.time()
        with self.assertRaises(self.mod.DialogOpen):
            self.b.run_js("1")
        self.assertLess(time.time() - started, 1.0, "no long wait while the dialog is open")
        tabs_before = len([t for t in self.b._get_tabs() if self.b._is_webpage_tab(t)])
        with self.assertRaises(self.mod.DialogOpen, msg="leaving the tab would leave the dialog unanswerable"):
            self.b.new_tab(self.base + "/plain")
        self.assertEqual(len([t for t in self.b._get_tabs() if self.b._is_webpage_tab(t)]), tabs_before)
        self.assertIn("Cancel", self.b.answer_dialog(False))
        self.assertEqual(self.b.title(), "kept")
        self.b.begin_action()
        with self.assertRaises(self.mod.DialogOpen):
            self.b.click_text("Delete item")
            self.b.after_action()
        self.b.answer_dialog(True)
        self.assertEqual(self.b.title(), "deleted")
        with self.assertRaises(RuntimeError):
            self.b.answer_dialog(True)

    def test_10_prompt_gets_the_text(self):
        self.b.goto(self.base + "/dialogs")
        with self.assertRaises(self.mod.DialogOpen) as ctx:
            self.b.click_text("Your name")
        self.assertEqual(ctx.exception.dialog["default"], "guest")
        self.b.answer_dialog(True, "Ravi")
        self.assertEqual(self.b.title(), "name:Ravi")

    def test_11_a_dialog_only_another_connection_knows_freezes_the_tab_until_it_is_reopened(self):
        from proxima_agent.mcp_server import resources
        self.b.goto(self.base + "/dialogs")
        self.b.run_js("setTimeout(() => { document.title = confirm('Keep going?') ? 'went on' : 'stopped'; }, 200); 1")
        time.sleep(0.6)
        saved = resources.browser._browser
        resources.browser._browser = self.b
        try:
            self.assertTrue(resources.browser._healthy(), "an open dialog is not a broken browser")
        finally:
            resources.browser._browser = saved
        self.assertEqual(self.b.dialog()["message"], "Keep going?")
        # Chrome reports a dialog only to connections attached when it opened.
        target = next(t for t in self.b._get_tabs() if t.get("id") == self.b._tab_id)
        started = time.time()
        other = self.mod.ChromeBrowser(connect_only=True)
        try:
            other._attach(target)
            with self.assertRaises(self.mod.PageFrozen) as ctx:
                other.run_js("1")
            self.assertLess(time.time() - started, 15, "a frozen tab is reported, not waited on")
            self.assertIn("/dialogs", str(ctx.exception), "the message says which page to open again")
            from proxima_agent.mcp_server.runtime import tool_wording
            self.assertIn("browser_open", tool_wording(str(ctx.exception)))
            self.assertEqual(other.goto(self.base + "/plain"), "Plain", "opening a page closes the dialog")
            self.assertEqual(other.run_js("1 + 1"), 2)
        finally:
            other.close()
        self.assertIsNone(self.b.dialog(), "the first connection hears that the dialog closed")
        self.assertEqual(self.b.title(), "Plain")

    def test_12_slow_page_is_waited_for(self):
        started = time.time()
        self.assertEqual(self.b.goto(self.base + "/slow"), "Slow page loaded")
        self.assertGreaterEqual(time.time() - started, 2.5)

    def test_13_content_drawn_after_loading_is_waited_for(self):
        self.b.goto(self.base + "/spa")
        self.assertIn("Ready content", self.b.read_text())

    def test_19_content_fetched_after_loading_is_waited_for(self):
        self.b.goto(self.base + "/fetches")
        self.assertIn("Ready content", self.b.read_text())
        self.assertEqual(self.b.title(), "Fetched")

    def test_20_a_click_that_opens_a_slow_page_waits_for_it(self):
        self.b.goto(self.base + "/links")
        self.b.begin_action()
        self.b.click_text("Next page")
        self.b.after_action()
        self.assertEqual(self.b.title(), "Slow page loaded")

    def test_21_an_address_without_a_page_is_reported(self):
        self.b.goto(self.base + "/plain")
        self.b.take_notes()
        self.b.goto(self.base + "/nocontent")
        self.assertIn("did not open a new page", self.b.take_notes())
        self.assertEqual(self.b.title(), "Plain")

    def test_14_an_unreachable_address_is_an_error(self):
        with self.assertRaises(RuntimeError) as ctx:
            self.b.goto(f"http://127.0.0.1:{_free_port()}/")
        self.assertIn("ERR_CONNECTION_REFUSED", str(ctx.exception))

    def test_15_back_and_forward_wait_for_the_page(self):
        self.b.goto(self.base + "/plain")
        self.b.goto(self.base + "/slow")
        self.b.back()
        self.assertEqual(self.b.title(), "Plain")
        self.b.forward()
        self.assertEqual(self.b.title(), "Slow page loaded")

    def test_16_upload_files_to_a_field(self):
        tmp = tempfile.mkdtemp(prefix="proxima-test-upload-")
        try:
            report = os.path.join(tmp, "report.pdf")
            photo = os.path.join(tmp, "photo.png")
            with open(report, "wb") as f:
                f.write(b"%PDF-1.4 test")
            with open(photo, "wb") as f:
                f.write(b"\x89PNG\r\n\x1a\n1234")
            self.b.goto(self.base + "/upload")
            with self.assertRaises(RuntimeError) as ctx:
                self.b.upload_files(None, [report])
            self.assertIn("2 file fields", str(ctx.exception))
            msg = self.b.upload_files("Choose files", [report, photo])
            self.assertIn("report.pdf, photo.png", msg)
            self.assertEqual(self.b.run_js("document.getElementById('picked').textContent"),
                             "report.pdf:13,photo.png:12", "the page saw both files, hidden field and all")
            self.assertIn("image/*", self.b.upload_files("avatar", [photo]))
            self.assertEqual(self.b.run_js("document.getElementById('avatar_picked').textContent"), "photo.png")
            with self.assertRaises(RuntimeError) as ctx:
                self.b.upload_files("avatar", [report, photo])
            self.assertIn("only one file", str(ctx.exception))
            with self.assertRaises(RuntimeError):
                self.b.upload_files("avatar", [os.path.join(tmp, "missing.png")])
            with self.assertRaises(RuntimeError) as ctx:
                self.b.upload_files("Resume", [report])
            self.assertIn("No file field matches", str(ctx.exception))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_17_leaving_unsaved_work_asks_first(self):
        self.b.goto(self.base + "/leave")
        self.b.write_text("Write here", "my draft")
        with self.assertRaises(self.mod.DialogOpen) as ctx:
            self.b.goto(self.base + "/plain")
        self.assertEqual(ctx.exception.dialog["type"], "beforeunload")
        self.assertEqual(self.b.answer_dialog(False), "Stayed on the page.")
        self.assertEqual(self.b.title(), "Editor")
        self.assertEqual(self.b.run_js("document.querySelector('textarea').value"), "my draft")
        self.b.write_text("Write here", "my draft, longer")
        with self.assertRaises(self.mod.DialogOpen):
            self.b.goto(self.base + "/plain")
        self.assertEqual(self.b.answer_dialog(True), "Left the page.")
        self.assertEqual(self.b.title(), "Plain")

    def test_18_tools_show_a_dialog_to_the_ai_and_answer_it(self):
        import asyncio
        from proxima_agent.mcp_server import resources
        from proxima_agent.mcp_server.app import build_server
        from proxima_agent.mcp_server.policy import PolicyStore

        class _Control:
            def emit(self, *a, **k): pass
            def on(self, *a, **k): pass
            def approve(self, *a, **k): return "deny"
            def call(self, *a, **k): return {"ok": False}

        saved = resources.browser._browser
        resources.browser._browser = self.b
        try:
            server, _ = build_server(PolicyStore(), _Control())

            def call(name, args):
                from mcp.server.mcpserver.exceptions import ToolError
                try:
                    result = asyncio.run(server.call_tool(name, args))
                except ToolError as e:
                    return str(e)
                return " ".join(getattr(c, "text", "") for c in result.content)

            self.b.goto(self.base + "/dialogs")
            out = call("browser_click", {"target": "Your name"})
            self.assertIn("prompt dialog", out)
            self.assertIn("browser_dialog", out)
            self.assertIn("prompt dialog", call("browser_state", {}), "every step shows the open dialog")
            out = call("browser_dialog", {"accept": True, "text": "Asha"})
            self.assertIn("name:Asha", out)
            self.assertIn("Hello there", call("browser_click", {"target": "Say hi"}))
            out = call("browser_dialog", {"accept": True})
            self.assertIn("No dialog is open", out)
        finally:
            resources.browser._browser = saved

    def test_5_switch_by_number(self):
        self.b.goto(self.base + "/")
        self.b.new_tab(self.base + "/plain")
        tabs = [t for t in self.b._get_tabs() if self.b._is_webpage_tab(t)]
        target = next(i for i, t in enumerate(tabs) if "plain" not in t.get("url", ""))
        self.b.switch_tab(target)
        self.assertEqual(self.b.title(), "Main page")
        with self.assertRaises(RuntimeError):
            self.b.switch_tab(99)


if __name__ == "__main__":
    unittest.main()
