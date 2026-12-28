"""Tests that file_ops edits never leave a stale .pyc behind."""
import importlib.util
import os
import py_compile
import shutil
import subprocess
import sys
import tempfile
import unittest

from proxima_agent.tools.coding import file_ops


class TestEditedCodeIsWhatRuns(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="px-gh-")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _module(self, name, text):
        path = os.path.join(self.tmp, name)
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        return path

    def _compiled(self, path):
        cached = importlib.util.cache_from_source(path)
        if not cached.startswith(os.path.join(self.tmp, "__pycache__")):
            self.skipTest("compiled files are kept in a separate folder on this computer")
        py_compile.compile(path, doraise=True)
        self.assertTrue(os.path.exists(cached))
        return cached

    def _value(self, module):
        out = subprocess.run(
            [sys.executable, "-c", f"import {module}; print({module}.VALUE)"],
            cwd=self.tmp, capture_output=True, text=True, timeout=60,
        )
        self.assertEqual(out.returncode, 0, out.stderr)
        return out.stdout.strip()

    def test_same_length_edit_in_the_same_second_runs_the_new_code(self):
        calc = self._module("calc.py", "VALUE = 1\n")
        stamp = os.stat(calc).st_mtime
        self._compiled(calc)
        self.assertEqual(self._value("calc"), "1")

        self.assertTrue(file_ops.edit_file(calc, "VALUE = 1", "VALUE = 2").startswith("✓"))
        # Same size and mtime as when compiled, so the old .pyc still looks valid.
        os.utime(calc, (stamp, stamp))
        self.assertEqual(self._value("calc"), "2")

    def test_putting_the_old_text_back_runs_the_old_code_again(self):
        calc = self._module("calc.py", "VALUE = 1\n")
        stamp = os.stat(calc).st_mtime
        file_ops.write_file(calc, "VALUE = 2\n")
        os.utime(calc, (stamp, stamp))
        self._compiled(calc)
        self.assertEqual(self._value("calc"), "2")

        file_ops._atomic_write(calc, b"VALUE = 1\n")
        os.utime(calc, (stamp, stamp))
        self.assertEqual(self._value("calc"), "1")

    def test_only_the_edited_file_loses_its_compiled_copy(self):
        calc = self._module("calc.py", "VALUE = 1\n")
        other = self._module("other.py", "VALUE = 7\n")
        calc_cache = self._compiled(calc)
        other_cache = self._compiled(other)

        self.assertTrue(file_ops.edit_file(calc, "VALUE = 1", "VALUE = 3").startswith("✓"))
        self.assertFalse(os.path.exists(calc_cache))
        self.assertTrue(os.path.exists(other_cache))

    def test_files_that_are_not_python_are_saved_as_before(self):
        notes = os.path.join(self.tmp, "notes.txt")
        file_ops.write_file(notes, "hello\n")
        self.assertTrue(file_ops.edit_file(notes, "hello", "hi").startswith("✓"))
        with open(notes, encoding="utf-8") as f:
            self.assertEqual(f.read(), "hi\n")


if __name__ == "__main__":
    unittest.main()
