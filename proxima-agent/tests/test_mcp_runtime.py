"""Tests for proxima_agent.mcp_server.runtime."""
import asyncio
import unittest

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from proxima_agent.mcp_server.policy import PolicyStore, make_risks
from proxima_agent.mcp_server.runtime import MAX_TEXT_CHARS, ToolKit, limit_text


class FakeControl:
    connected = True

    def __init__(self, answers=None):
        self.answers = list(answers or [])
        self.requests = []
        self.events = []

    def approve(self, request, timeout=180.0):
        self.requests.append(request)
        return self.answers.pop(0) if self.answers else "deny"

    def emit(self, event):
        self.events.append(event)


def make_kit(policy=None, answers=None):
    server = MCPServer(name="test", log_level=None)
    control = FakeControl(answers)
    kit = ToolKit(server, policy or PolicyStore(), control)
    calls = {"n": 0}

    @kit.tool("terminal", title="Echo", summary=lambda p: f"echo {p['text']}",
              risks=lambda p: make_risks("delete") if "rm" in p["text"] else [])
    def echo(text: str) -> str:
        """Echo text back."""
        calls["n"] += 1
        return f"you said {text}"

    @kit.tool("system", title="Big", read_only=True)
    def big() -> str:
        """Returns a lot of text."""
        return "x" * (MAX_TEXT_CHARS + 5000)

    @kit.tool("system", title="Boom", read_only=True, retry=False)
    def boom() -> str:
        """Always fails."""
        raise ValueError("bad input here")

    return server, kit, control, calls


def call(server, name, args=None):
    try:
        result = asyncio.run(server.call_tool(name, args or {}))
    except ToolError as e:
        return True, str(e)
    text = " ".join(getattr(c, "text", "") for c in result.content)
    return result.is_error, text


class TestPermissions(unittest.TestCase):
    def test_always_runs_without_asking(self):
        server, _, control, calls = make_kit(PolicyStore({"terminal": "always"}))
        err, text = call(server, "echo", {"text": "hi"})
        self.assertFalse(err)
        self.assertIn("you said hi", text)
        self.assertEqual(control.requests, [])
        self.assertEqual(calls["n"], 1)

    def test_deny_blocks_without_running(self):
        server, _, control, calls = make_kit(PolicyStore({"terminal": "deny"}))
        err, text = call(server, "echo", {"text": "hi"})
        self.assertTrue(err)
        self.assertIn("turned off", text)
        self.assertEqual(calls["n"], 0)
        self.assertEqual(control.requests, [])

    def test_default_runs_everyday_work_and_asks_only_for_risky(self):
        server, _, control, calls = make_kit(PolicyStore(), ["deny"])
        err, text = call(server, "echo", {"text": "hi"})
        self.assertFalse(err)
        self.assertIn("you said hi", text)
        self.assertEqual(control.requests, [], "no prompt for everyday work")
        err, text = call(server, "echo", {"text": "rm stuff"})
        self.assertTrue(err)
        self.assertEqual(len(control.requests), 1, "a risky action asks first")
        self.assertEqual(control.requests[0]["risks"][0]["type"], "delete")
        self.assertEqual(calls["n"], 1)

    def test_ask_then_allow_once(self):
        policy = PolicyStore({"terminal": "ask"})
        server, _, control, calls = make_kit(policy, ["allow"])
        err, _ = call(server, "echo", {"text": "hi"})
        self.assertFalse(err)
        self.assertEqual(len(control.requests), 1)
        self.assertEqual(control.requests[0]["summary"], "echo hi")
        self.assertEqual(policy.category("terminal"), "ask")

    def test_ask_then_always_updates_policy(self):
        policy = PolicyStore({"terminal": "ask"})
        server, _, control, calls = make_kit(policy, ["always"])
        call(server, "echo", {"text": "hi"})
        self.assertEqual(policy.category("terminal"), "always")
        call(server, "echo", {"text": "again"})
        self.assertEqual(len(control.requests), 1)
        self.assertEqual(calls["n"], 2)

    def test_risky_call_asks_even_when_category_always(self):
        policy = PolicyStore({"terminal": "always"})
        server, _, control, calls = make_kit(policy, ["deny"])
        err, text = call(server, "echo", {"text": "rm stuff"})
        self.assertTrue(err)
        self.assertIn("declined", text)
        self.assertEqual(control.requests[0]["risks"][0]["type"], "delete")
        self.assertEqual(calls["n"], 0)

    def test_always_on_risky_call_allows_that_risk(self):
        policy = PolicyStore({"terminal": "always"})
        server, _, control, _ = make_kit(policy, ["always"])
        call(server, "echo", {"text": "rm a"})
        self.assertEqual(policy.decide("terminal", make_risks("delete")), "allow")

    def test_timeout_tells_model_to_wait(self):
        server, _, _, calls = make_kit(PolicyStore({"terminal": "ask"}), ["timeout"])
        err, text = call(server, "echo", {"text": "hi"})
        self.assertTrue(err)
        self.assertIn("not answered", text)
        self.assertEqual(calls["n"], 0)


class TestResults(unittest.TestCase):
    def test_long_output_is_cut_in_the_middle(self):
        server, _, _, _ = make_kit()
        err, text = call(server, "big")
        self.assertFalse(err)
        self.assertLess(len(text), MAX_TEXT_CHARS + 500)
        self.assertIn("characters cut", text)

    def test_errors_return_message_to_model(self):
        server, _, control, _ = make_kit()
        err, text = call(server, "boom")
        self.assertTrue(err)
        self.assertIn("bad input here", text)
        statuses = [e["status"] for e in control.events if e.get("tool") == "boom"]
        self.assertEqual(statuses, ["running", "failed"])

    def test_activity_events_for_successful_call(self):
        server, _, control, _ = make_kit(PolicyStore({"terminal": "always"}))
        call(server, "echo", {"text": "hi"})
        events = [e for e in control.events if e.get("tool") == "echo"]
        self.assertEqual([e["status"] for e in events], ["running", "done"])
        self.assertEqual(events[0]["call"], events[1]["call"])
        self.assertIn("ms", events[1])

    def test_registry_records_category(self):
        _, kit, _, _ = make_kit()
        self.assertEqual(kit.registry["echo"]["category"], "terminal")
        self.assertTrue(kit.registry["big"]["read_only"])

    def test_unknown_category_rejected(self):
        _, kit, _, _ = make_kit()
        with self.assertRaises(ValueError):
            kit.tool("nonsense", title="x")

    def test_limit_text_keeps_short_text(self):
        self.assertEqual(limit_text("short"), "short")


if __name__ == "__main__":
    unittest.main()
