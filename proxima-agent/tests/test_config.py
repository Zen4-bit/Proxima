"""Tests for proxima_agent.config."""
import os
import tempfile
import unittest
from unittest.mock import patch

from proxima_agent import config


class TestNormalizeLocalhost(unittest.TestCase):
    def test_rewrites_http_https_ws_localhost(self):
        with patch.object(config, "LOCAL_HOST", "127.0.0.1"):
            self.assertEqual(
                config.normalize_localhost("http://localhost:3210/v1"),
                "http://127.0.0.1:3210/v1",
            )
            self.assertEqual(
                config.normalize_localhost("ws://localhost:8500/ws"),
                "ws://127.0.0.1:8500/ws",
            )

    def test_noop_for_non_localhost_and_empty(self):
        self.assertEqual(config.normalize_localhost("https://api.example.com/v1"),
                         "https://api.example.com/v1")
        self.assertEqual(config.normalize_localhost(""), "")
        self.assertIsNone(config.normalize_localhost(None))


class TestGetWorkspaceDir(unittest.TestCase):
    def test_creates_and_returns_workspace(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = os.path.join(tmp, "Proxima")
            with patch.object(config, "WORKSPACE_DIR", ws):
                got = config.get_workspace_dir()
                self.assertEqual(got, ws)
                self.assertTrue(os.path.isdir(ws))


class TestGetLimit(unittest.TestCase):
    def test_returns_default_for_missing_key(self):
        with patch.object(config, "load_config", return_value={}):
            self.assertEqual(config.get_limit("nope", 42), 42)

    def test_rejects_non_positive_and_malformed(self):
        with patch.object(config, "load_config", return_value={"x": 0}):
            self.assertEqual(config.get_limit("x", 10), 10)  # 0 → default
        with patch.object(config, "load_config", return_value={"x": "abc"}):
            self.assertEqual(config.get_limit("x", 7), 7)    # unparseable → default

    def test_returns_configured_positive_value(self):
        with patch.object(config, "load_config", return_value={"x": 99}):
            self.assertEqual(config.get_limit("x", 10), 99)


class TestConfigRoundTrip(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.mkdtemp()
        self._path = os.path.join(self._tmp, "config.json")
        self._patcher = patch.object(config, "CONFIG_PATH", self._path)
        self._patcher.start()

    def tearDown(self):
        self._patcher.stop()

    def test_defaults_when_no_file(self):
        cfg = config.load_config()
        self.assertEqual(cfg["max_exec_output_chars"], 15000)

    def test_save_then_load_merges_over_defaults(self):
        config.save_config({"max_exec_output_chars": 500, "extra": True})
        cfg = config.load_config()
        self.assertEqual(cfg["max_exec_output_chars"], 500)
        self.assertTrue(cfg["extra"])

    def test_corrupt_file_falls_back_to_defaults(self):
        with open(self._path, "w", encoding="utf-8") as f:
            f.write("{not json")
        self.assertEqual(config.load_config(), config.DEFAULT_CONFIG)

if __name__ == "__main__":
    unittest.main()
