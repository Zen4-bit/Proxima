"""Tests for the shared UI worker in proxima_agent.mcp_server.resources."""
import threading
import time
import unittest

from proxima_agent.mcp_server import resources


class TestUiWorker(unittest.TestCase):
    def test_runs_on_one_named_thread_and_returns_value(self):
        names = {resources.on_ui_thread(lambda: threading.current_thread().name) for _ in range(3)}
        self.assertEqual(names, {"proxima-ui"})
        self.assertEqual(resources.on_ui_thread(lambda a, b: a + b, 2, 3), 5)

    def test_exceptions_reach_the_caller(self):
        def boom():
            raise ValueError("bad window")
        with self.assertRaises(ValueError):
            resources.on_ui_thread(boom)

    def test_hung_call_times_out_and_next_call_still_works(self):
        release = threading.Event()
        started = time.monotonic()
        with self.assertRaises(TimeoutError):
            resources.on_ui_thread(release.wait, 10, timeout=0.2)
        self.assertLess(time.monotonic() - started, 5)
        self.assertEqual(resources.on_ui_thread(lambda: "fresh", timeout=5), "fresh")
        release.set()

    def test_desktop_is_rebuilt_after_a_hang(self):
        holder = resources._DesktopHolder()
        holder._desktop = object()
        release = threading.Event()
        original = resources.on_ui_thread

        def hang(fn, *a, **k):
            raise TimeoutError("hung")

        resources.on_ui_thread = hang
        try:
            with self.assertRaises(TimeoutError):
                holder.run(lambda d: d)
        finally:
            resources.on_ui_thread = original
            release.set()
        self.assertIsNone(holder._desktop)


if __name__ == "__main__":
    unittest.main()
