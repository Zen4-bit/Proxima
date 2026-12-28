"""Tests for on-screen text reading (OCR fallbacks) and Windows window helpers."""
import json
import platform
import subprocess
import sys
import unittest
from unittest.mock import patch

from PIL import Image

from proxima_agent.tools import ocr


def _done(stdout="", stderr="", code=0):
    return subprocess.CompletedProcess([], code, stdout=stdout, stderr=stderr)


class TestWindowsOcr(unittest.TestCase):
    def setUp(self):
        self.image = Image.new("RGB", (40, 20), "white")

    def test_words_and_positions_are_read(self):
        out = json.dumps({"text": "Hello world", "words": [
            {"text": "Hello", "x": 1, "y": 2, "w": 10, "h": 5}, {"text": "world", "x": 15, "y": 2, "w": 12, "h": 5}]})
        with patch.object(subprocess, "run", return_value=_done(out)):
            result = ocr._windows_native_ocr(self.image)
        self.assertEqual(result["text"], "Hello world")
        self.assertEqual(result["word_count"], 2)
        self.assertEqual(result["blocks"][1]["x"], 15)

    def test_single_word_object_is_accepted(self):
        out = json.dumps({"text": "Hi", "words": {"text": "Hi", "x": 0, "y": 0, "w": 3, "h": 3}})
        with patch.object(subprocess, "run", return_value=_done(out)):
            self.assertEqual(ocr._windows_native_ocr(self.image)["word_count"], 1)

    def test_script_failure_is_an_error_not_empty_text(self):
        with patch.object(subprocess, "run", return_value=_done("", "Unable to find type [Windows.Storage]", 1)):
            with self.assertRaises(RuntimeError) as ctx:
                ocr._windows_native_ocr(self.image)
        self.assertIn("Unable to find type", str(ctx.exception))

    @unittest.skipUnless(platform.system() == "Windows", "Windows only")
    def test_failure_reason_reaches_the_caller(self):
        with patch.dict(sys.modules, {"pytesseract": None}), \
             patch.object(subprocess, "run", return_value=_done("", "boom", 1)):
            result = ocr._ocr_image(self.image)
        self.assertEqual(result["engine"], "none")
        self.assertIn("boom", result["error"])


@unittest.skipUnless(platform.system() == "Windows", "Windows only")
class TestWindowHelpers(unittest.TestCase):
    def test_user32_setup_and_window_list_work(self):
        import ctypes
        from proxima_agent.tools.computer import window_manager

        window_manager._configure_user32(ctypes.windll.user32)
        self.assertTrue(getattr(ctypes.windll.user32, "_proxima_prototyped", False))


if __name__ == "__main__":
    unittest.main()
