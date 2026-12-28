"""Tests for the agent server's secret-link gate and its channel to the Proxima app."""
import asyncio
import io
import json
import threading
import unittest
from unittest.mock import patch

from proxima_agent.mcp_server.control import Control
from proxima_agent.mcp_server.serve import SecretGate


class _App:
    def __init__(self):
        self.seen = []

    async def __call__(self, scope, receive, send):
        self.seen.append(scope)
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})


def run_gate(path, secret="s3cret", method="POST", probe=None):
    app = _App()
    gate = SecretGate(app, lambda: secret, (lambda: probe) if probe else None)
    sent = []

    async def send(message):
        sent.append(message)

    async def receive():
        return {"type": "http.request", "body": b""}

    asyncio.run(gate({"type": "http", "method": method, "path": path, "raw_path": path.encode()}, receive, send))
    return app, sent[0]["status"]


class TestSecretGate(unittest.TestCase):
    def test_probe_answers_only_with_the_right_token(self):
        app, status = run_gate("/_proxima/tok", probe="tok")
        self.assertEqual(status, 200)
        self.assertEqual(app.seen, [])
        self.assertEqual(run_gate("/_proxima/nope", probe="tok")[1], 404)
        self.assertEqual(run_gate("/_proxima/tok")[1], 404)

    def test_event_stream_request_is_refused_politely(self):
        app, status = run_gate("/mcp/s3cret", method="GET")
        self.assertEqual(status, 405)
        self.assertEqual(app.seen, [])
        self.assertEqual(run_gate("/mcp/wrong", method="GET")[1], 404)

    def test_right_secret_reaches_mcp_endpoint(self):
        app, status = run_gate("/mcp/s3cret")
        self.assertEqual(status, 200)
        self.assertEqual(app.seen[0]["path"], "/mcp")

    def test_wrong_or_missing_secret_is_404(self):
        for path in ("/mcp/wrong", "/mcp/", "/mcp", "/", "/mcp/s3cret-extra", "/other/s3cret"):
            with self.subTest(path=path):
                app, status = run_gate(path)
                self.assertEqual(status, 404)
                self.assertEqual(app.seen, [])

    def test_regenerated_secret_takes_effect_immediately(self):
        current = {"v": "old"}
        app = _App()
        gate = SecretGate(app, lambda: current["v"])
        statuses = []

        async def send(message):
            if message["type"] == "http.response.start":
                statuses.append(message["status"])

        async def receive():
            return {"type": "http.request"}

        asyncio.run(gate({"type": "http", "path": "/mcp/old"}, receive, send))
        current["v"] = "new"
        asyncio.run(gate({"type": "http", "path": "/mcp/old"}, receive, send))
        asyncio.run(gate({"type": "http", "path": "/mcp/new"}, receive, send))
        self.assertEqual(statuses, [200, 404, 200])


class TestSingleInstance(unittest.TestCase):
    def test_second_server_on_same_data_folder_is_refused(self):
        import tempfile
        from proxima_agent.mcp_server.serve import _single_instance
        folder = tempfile.mkdtemp()
        first = _single_instance(folder)
        self.assertIsNotNone(first)
        try:
            self.assertIsNone(_single_instance(folder))
        finally:
            first.close()
        again = _single_instance(folder)
        self.assertIsNotNone(again)
        again.close()


class TestControl(unittest.TestCase):
    def test_standalone_uses_auto_decision(self):
        self.assertEqual(Control(connected=False, auto_decision="allow").approve({}), "allow")
        self.assertEqual(Control(connected=False).approve({}), "deny")
        self.assertFalse(Control(connected=False).call("ask_ai", {})["ok"])

    def test_approval_round_trip(self):
        control = Control(connected=True)
        out = io.StringIO()
        control._out = out
        result = {}

        def ask():
            result["answer"] = control.approve({"tool": "run_command"}, timeout=5)

        t = threading.Thread(target=ask)
        t.start()
        for _ in range(100):
            if out.getvalue():
                break
            threading.Event().wait(0.02)
        request = json.loads(out.getvalue().splitlines()[0])
        self.assertEqual(request["type"], "approval_request")
        control._resolve({"type": "approval_response", "id": request["id"], "decision": "always"})
        t.join(5)
        self.assertEqual(result["answer"], "always")

    def test_unanswered_approval_times_out(self):
        control = Control(connected=True)
        control._out = io.StringIO()
        self.assertEqual(control.approve({"tool": "x"}, timeout=0.05), "timeout")
        last = json.loads(control._out.getvalue().splitlines()[-1])
        self.assertEqual(last["type"], "request_expired")

    def test_read_loop_dispatches_handlers(self):
        control = Control(connected=True)
        got = []
        control.on("policy", got.append)
        lines = io.StringIO('{"type": "policy", "categories": {"git": "always"}}\nnot json\n')
        with patch("sys.stdin", lines):
            control._read_loop()
        self.assertEqual(got[0]["categories"], {"git": "always"})
        self.assertTrue(control.closed.is_set())


if __name__ == "__main__":
    unittest.main()
