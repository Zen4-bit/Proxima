"""Tests for agent tool errors, shortcut parsing and the code index."""
import asyncio
import os
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from mcp.server.mcpserver.exceptions import ToolError

from proxima_agent.mcp_server.app import build_server
from proxima_agent.mcp_server.control import Control
from proxima_agent.mcp_server.policy import CATEGORIES, RISK_TYPES, PolicyStore
from proxima_agent.mcp_server.runtime import tool_wording
from proxima_agent.mcp_server.tools._common import checked, edit_pairs
from proxima_agent.tools.coding import repo_intel
from proxima_agent.tools.desktop import _keys
from proxima_agent.tools.desktop._windows import _pywinauto_keys


def _server():
    policy = PolicyStore({cid: "always" for cid in CATEGORIES}, list(RISK_TYPES))
    return build_server(policy, Control(connected=False))[0]


class _ToolCase(unittest.TestCase):
    def setUp(self):
        self.server = _server()
        self.tmp = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def call(self, name, **args):
        try:
            result = asyncio.run(self.server.call_tool(name, args))
        except ToolError as e:
            return True, str(e)
        return result.is_error, "\n".join(getattr(c, "text", "") for c in result.content)

    def write(self, rel, text):
        path = os.path.join(self.tmp, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8", newline="") as f:
            f.write(text)
        return path


class TestKeyParsing(unittest.TestCase):
    def test_shortcuts(self):
        self.assertEqual(_keys.parse_keys("ctrl+s"), [(("ctrl",), "s")])
        self.assertEqual(_keys.parse_keys("Ctrl + Shift + S"), [(("ctrl", "shift"), "s")])
        self.assertEqual(_keys.parse_keys("alt+F4"), [(("alt",), "f4")])
        self.assertEqual(_keys.parse_keys("Enter"), [((), "enter")])
        self.assertEqual(_keys.parse_keys("tab tab enter"), [((), "tab"), ((), "tab"), ((), "enter")])
        self.assertEqual(_keys.parse_keys("ctrl++"), [(("ctrl",), "+")])

    def test_text_is_not_a_shortcut(self):
        for text in ("Hello World", "a+b", "50% off", "{ENTER}", "^s", "x", "", "notakey+s"):
            with self.subTest(text=text):
                self.assertIsNone(_keys.parse_keys(text))

    def test_backend_syntax(self):
        self.assertEqual(_keys.to_pywinauto(_keys.parse_keys("ctrl+s")), "^s")
        self.assertEqual(_keys.to_pywinauto(_keys.parse_keys("ctrl+shift+esc")), "^+{ESC}")
        self.assertEqual(_keys.to_pywinauto(_keys.parse_keys("alt+f4")), "%{F4}")
        self.assertEqual(_keys.to_pywinauto(_keys.parse_keys("win+e")), "{VK_LWIN down}e{VK_LWIN up}")
        self.assertEqual(_keys.to_pywinauto(_keys.parse_keys("ctrl++")), "^{+}")
        self.assertEqual(_keys.to_xdotool(_keys.parse_keys("ctrl+alt+t")[0]), "ctrl+alt+t")
        self.assertEqual(_keys.to_xdotool(_keys.parse_keys("enter")[0]), "Return")
        self.assertEqual(_keys.to_applescript(_keys.parse_keys("ctrl+s")[0]), ("char", "s", ["command down"]))
        self.assertEqual(_keys.to_applescript(_keys.parse_keys("enter")[0]), ("code", 36, []))

    def test_windows_text_is_typed_as_written(self):
        self.assertEqual(_pywinauto_keys("^s"), "^s")
        self.assertEqual(_pywinauto_keys("%{F4}"), "%{F4}")
        self.assertEqual(_pywinauto_keys("Hello{ENTER}"), "Hello{ENTER}")
        self.assertEqual(_pywinauto_keys("50% off (today) a+b"), "50{%} off {(}today{)} a{+}b")
        self.assertEqual(_pywinauto_keys("x=(1+2){TAB 2}done"), "x={(}1{+}2{)}{TAB 2}done")


class TestHelpers(unittest.TestCase):
    def test_edit_pairs_accepts_common_key_names(self):
        self.assertEqual(edit_pairs([{"old_text": "a", "new_text": "b"}]), [{"old": "a", "new": "b"}])
        self.assertEqual(edit_pairs([{"old": "a", "new": ""}]), [{"old": "a", "new": ""}])
        self.assertEqual(edit_pairs([{"old_string": "a", "new_string": "b"}]), [{"old": "a", "new": "b"}])
        for bad in ([], [{"new_text": "b"}], [{"old_text": "a"}], ["text"]):
            with self.subTest(bad=bad), self.assertRaises(ToolError):
                edit_pairs(bad)

    def test_checked(self):
        self.assertEqual(checked("✓ Written"), "✓ Written")
        with self.assertRaises(ToolError) as ctx:
            checked("✗ Copy failed: x")
        self.assertEqual(str(ctx.exception), "Copy failed: x")

    def test_tool_wording(self):
        self.assertIn("Call desktop_controls", tool_wording("Use d.elements() to see available elements."))
        self.assertIn("Call browser_state", tool_wording("x failed. Use b.elements() to list visible elements."))
        self.assertIn("Call list_windows", tool_wording("connect failed: y\nUse d.windows() to see available windows."))


class TestFileToolErrors(_ToolCase):
    def test_missing_file_is_an_error(self):
        err, text = self.call("read_file", path=os.path.join(self.tmp, "nope.txt"))
        self.assertTrue(err)
        self.assertIn("Not found", text)

    def test_multi_edit_with_old_text_new_text(self):
        path = self.write("a.py", "one = 1\ntwo = 2\n")
        err, text = self.call("multi_edit", path=path, edits=[
            {"old_text": "one = 1", "new_text": "one = 10"}, {"old_text": "two = 2", "new_text": "two = 20"}])
        self.assertFalse(err, text)
        with open(path, encoding="utf-8") as f:
            self.assertEqual(f.read(), "one = 10\ntwo = 20\n")

    def test_multi_edit_is_all_or_nothing(self):
        path = self.write("b.txt", "alpha beta\r\n")
        with open(path, "rb") as f:
            before = f.read()
        err, text = self.call("multi_edit", path=path, edits=[
            {"old_text": "alpha", "new_text": "ALPHA"}, {"old_text": "missing words", "new_text": "x"}])
        self.assertTrue(err)
        self.assertIn("No changes were made", text)
        with open(path, "rb") as f:
            self.assertEqual(f.read(), before, "the file must be byte-for-byte unchanged")

    def test_edit_that_does_not_match_is_an_error(self):
        path = self.write("c.txt", "hello\n")
        err, text = self.call("edit_file", path=path, old_text="absent text", new_text="x")
        self.assertTrue(err)
        self.assertIn("Not found", text)

    def test_find_replace_preview_wording(self):
        self.write("d.txt", "cat cat")
        err, text = self.call("find_replace", query="cat", replacement="dog", path=self.tmp)
        self.assertFalse(err, text)
        self.assertIn("apply=true", text)
        self.assertNotIn("dry_run", text)

    def test_delete_missing_is_an_error(self):
        err, _ = self.call("delete_path", path=os.path.join(self.tmp, "gone"))
        self.assertTrue(err)


class TestOtherToolErrors(_ToolCase):
    def test_terminal_unknown_process_and_folder(self):
        self.assertTrue(self.call("process_output", process_id=987654)[0])
        self.assertTrue(self.call("stop_process", process_id=987654)[0])
        err, text = self.call("run_command", command="echo hi", cwd=os.path.join(self.tmp, "no-such-folder"))
        self.assertTrue(err)
        self.assertIn("Folder not found", text)

    def test_http_unknown_host_says_what_happened(self):
        err, text = self.call("http_request", url="http://proxima-test-host.invalid/")
        self.assertTrue(err)
        self.assertIn("Could not find the server", text)
        self.assertNotIn("allow_local", text, "a DNS failure is not about local addresses")
        err, text = self.call("http_request", url="http://127.0.0.1:9/")
        self.assertTrue(err)
        self.assertIn("allow_local=true", text)

    @unittest.skipUnless(shutil.which("git"), "git not installed")
    def test_git_errors(self):
        err, text = self.call("git_status", repo=self.tmp)
        self.assertTrue(err)
        self.assertIn("not a git repository", text.lower())
        subprocess.run(["git", "init", "-q", self.tmp], check=True)
        env_args = ["-c", "user.email=t@example.com", "-c", "user.name=t"]
        subprocess.run(["git", *env_args, "-C", self.tmp, "commit", "-q", "--allow-empty", "-m", "init"], check=True)
        err, text = self.call("git_commit", message="nothing", repo=self.tmp)
        self.assertTrue(err, "a commit with nothing to commit did not happen")
        self.assertFalse(self.call("git_status", repo=self.tmp)[0])

    def test_desktop_connect_needs_a_target(self):
        err, text = self.call("desktop_connect")
        self.assertTrue(err)
        self.assertIn("window title", text)


class TestCodeIndex(_ToolCase):
    def setUp(self):
        super().setUp()
        self.index_dir = tempfile.mkdtemp()
        self._env = patch.dict(os.environ, {"PROXIMA_AGENT_INDEX_DIR": self.index_dir})
        self._env.start()
        self.write("pyproject.toml", "[project]\nname = 'demo'\ndependencies = ['flask']\n")
        self.write("app/service.py", "class UserService:\n    def login(self, name):\n        return name\n")
        self.write("app/main.py", "from app.service import UserService\n\nUserService().login('x')\n")

    def tearDown(self):
        for repo in list(repo_intel._REPO_INDEXES.values()):
            if repo.workspace_path.startswith(self.tmp):
                t = getattr(repo, "_refresh_thread", None)
                if t is not None:
                    t.join(30)
                repo.close_all_connections()
        self._env.stop()
        shutil.rmtree(self.index_dir, ignore_errors=True)
        super().tearDown()

    def test_lookup_builds_the_index_outside_the_project(self):
        err, text = self.call("find_definition", symbol="UserService", path=self.tmp)
        self.assertFalse(err, text)
        self.assertIn("app/service.py", text)
        self.assertFalse(os.path.exists(os.path.join(self.tmp, ".proxima")), "nothing is written into the project")
        self.assertTrue(any(f.endswith("index.db") for _, _, files in os.walk(self.index_dir) for f in files))

    def test_index_follows_edits(self):
        self.call("find_definition", symbol="UserService", path=self.tmp)
        self.write("app/extra.py", "def brand_new_helper():\n    return 1\n")
        repo = repo_intel.get_repo_index(self.tmp)
        repo._refreshed_at = 0  # as if the refresh interval had passed
        err, text = self.call("find_definition", symbol="brand_new_helper", path=self.tmp)
        self.assertFalse(err, text)
        self.assertIn("app/extra.py", text)

    def test_overview_detects_the_project(self):
        err, text = self.call("project_overview", path=self.tmp)
        self.assertFalse(err, text)
        self.assertIn('"language": "Python"', text)
        self.assertIn('"framework": "flask"', text)

    def test_check_code_reports_syntax_once(self):
        path = self.write("ok.py", "x = 1\n")
        err, text = self.call("check_code", path=path)
        self.assertFalse(err, text)
        self.assertEqual(text.count("No syntax errors"), 1, text)

    def test_home_folder_is_refused(self):
        with self.assertRaises(ValueError):
            repo_intel.ensure_index(os.path.expanduser("~"), wait=0)

    def test_capped_walk_keeps_existing_rows(self):
        repo = repo_intel.ensure_index(self.tmp)
        before = repo_intel.repo_status(self.tmp)["files"]
        with patch.object(repo_intel, "MAX_INDEX_FILES", 1):
            repo.index_workspace()
        self.assertTrue(repo.last_partial)
        self.assertEqual(repo_intel.repo_status(self.tmp)["files"], before, "a capped walk must not delete rows")
        self.assertIn("only the first", repo_intel.index_note(self.tmp))


if __name__ == "__main__":
    unittest.main()
