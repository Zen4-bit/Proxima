"""Tests for the agent's MCP tool set."""
import asyncio
import os
import tempfile
import unittest
from unittest.mock import patch

from mcp.server.mcpserver.exceptions import ToolError

from proxima_agent.mcp_server.app import build_server
from proxima_agent.mcp_server.control import Control
from proxima_agent.mcp_server.policy import CATEGORIES, RISK_TYPES, PolicyStore


def _server():
    policy = PolicyStore({cid: "always" for cid in CATEGORIES}, list(RISK_TYPES))
    return build_server(policy, Control(connected=False))


class TestCatalog(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server, cls.kit = _server()
        cls.tools = {t.name: t for t in asyncio.run(cls.server.list_tools())}

    def test_every_tool_has_category_and_description(self):
        self.assertGreater(len(self.tools), 60)
        for name, tool in self.tools.items():
            with self.subTest(tool=name):
                self.assertIn(self.kit.registry[name]["category"], CATEGORIES)
                self.assertTrue((tool.description or "").strip())
                self.assertIsNotNone(tool.annotations)

    def test_every_category_has_tools(self):
        used = {meta["category"] for meta in self.kit.registry.values()}
        self.assertEqual(used, set(CATEGORIES))

    def test_read_only_hints(self):
        self.assertTrue(self.tools["read_file"].annotations.read_only_hint)
        self.assertFalse(self.tools["write_file"].annotations.read_only_hint)
        self.assertTrue(self.tools["delete_path"].annotations.destructive_hint)

    def test_workflow_prompts_exist(self):
        names = {p.name for p in asyncio.run(self.server.list_prompts())}
        self.assertTrue({"fix_bug", "refactor", "research_web", "automate_app"} <= names)


class TestFileTools(unittest.TestCase):
    def setUp(self):
        self.server, _ = _server()
        self.tmp = tempfile.mkdtemp()

    def call(self, name, **args):
        try:
            result = asyncio.run(self.server.call_tool(name, args))
        except ToolError as e:
            return True, str(e)
        return result.is_error, "\n".join(getattr(c, "text", "") for c in result.content)

    def test_write_edit_returns_diff_and_check(self):
        path = os.path.join(self.tmp, "a.py")
        err, text = self.call("write_file", path=path, content="x = 1\nprint(x)\n")
        self.assertFalse(err)
        self.assertIn("Syntax check: OK", text)
        err, text = self.call("edit_file", path=path, old_text="x = 1", new_text="x = (")
        self.assertFalse(err)
        self.assertIn("-x = 1", text)
        self.assertIn("+x = (", text)
        self.assertIn("Syntax check: ERROR", text)

    def test_multi_edit_and_read_files(self):
        a, b = os.path.join(self.tmp, "a.txt"), os.path.join(self.tmp, "b.txt")
        self.call("write_file", path=a, content="one two three")
        self.call("write_file", path=b, content="hello")
        _, text = self.call("multi_edit", path=a, edits=[{"old": "one", "new": "1"}, {"old": "three", "new": "3"}])
        self.assertIn("+1 two 3", text)
        _, text = self.call("read_files", paths=[a, b, os.path.join(self.tmp, "missing.txt")])
        self.assertIn("1 two 3", text)
        self.assertIn("hello", text)
        self.assertIn("Not found", text)

    def test_delete_goes_to_trash_by_default(self):
        path = os.path.join(self.tmp, "gone.txt")
        self.call("write_file", path=path, content="bye")
        with patch("proxima_agent.mcp_server.tools.files.move_to_trash", return_value=True) as trash:
            _, text = self.call("delete_path", path=path)
        trash.assert_called_once()
        self.assertIn("Recycle Bin", text)

    def test_failed_trash_does_not_delete(self):
        path = os.path.join(self.tmp, "keep.txt")
        self.call("write_file", path=path, content="keep")
        with patch("proxima_agent.mcp_server.tools.files.move_to_trash", return_value=False):
            _, text = self.call("delete_path", path=path)
        self.assertIn("nothing was deleted", text)
        self.assertTrue(os.path.exists(path))

    def test_permanent_delete_and_home_guard(self):
        path = os.path.join(self.tmp, "gone.txt")
        self.call("write_file", path=path, content="bye")
        _, text = self.call("delete_path", path=path, permanently=True)
        self.assertIn("permanently", text)
        self.assertFalse(os.path.exists(path))
        _, text = self.call("delete_path", path=os.path.expanduser("~"))
        self.assertIn("Refusing", text)

    def test_move_will_not_overwrite(self):
        a, b = os.path.join(self.tmp, "a.txt"), os.path.join(self.tmp, "b.txt")
        self.call("write_file", path=a, content="a")
        self.call("write_file", path=b, content="b")
        _, text = self.call("move_path", source=a, destination=b)
        self.assertIn("already exists", text)

    def test_run_command_reports_exit_code(self):
        err, text = self.call("run_command", command="exit 3", cwd=self.tmp, timeout=30)
        self.assertFalse(err)
        self.assertIn("Exit code: 3", text)

    def test_set_working_folder_changes_relative_paths(self):
        cwd = os.getcwd()
        try:
            self.call("set_working_folder", path=self.tmp)
            self.call("write_file", path="rel.txt", content="here")
            self.assertTrue(os.path.isfile(os.path.join(self.tmp, "rel.txt")))
        finally:
            os.chdir(cwd)


class TestBrowserUploadChecks(unittest.TestCase):
    @staticmethod
    def call(server, **args):
        try:
            result = asyncio.run(server.call_tool("browser_upload", args))
        except ToolError as e:
            return str(e)
        return "\n".join(getattr(c, "text", "") for c in result.content)

    def test_blocked_file_reading_blocks_uploads(self):
        policy = PolicyStore({**{cid: "always" for cid in CATEGORIES}, "read_files": "deny"}, list(RISK_TYPES))
        server, _ = build_server(policy, Control(connected=False))
        with patch("proxima_agent.mcp_server.resources.browser.run") as run:
            text = self.call(server, files=[__file__])
        self.assertIn("Blocked", text)
        run.assert_not_called()

    def test_missing_file_is_reported_before_the_browser_is_used(self):
        server, _ = _server()
        missing = os.path.join(tempfile.gettempdir(), "proxima-no-such-file.pdf")
        with patch("proxima_agent.mcp_server.resources.browser.run") as run:
            text = self.call(server, files=[missing])
        self.assertIn("Not found", text)
        self.assertIn("proxima-no-such-file.pdf", text)
        run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
