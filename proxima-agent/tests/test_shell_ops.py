"""Tests for proxima_agent.tools.system.shell_ops — command execution wrappers."""
import subprocess
import unittest
from unittest.mock import patch, MagicMock

from proxima_agent.tools.system import proc_tree, shell_ops


def _result(returncode=0, stdout="", stderr="", timed_out=False):
    return proc_tree.RunResult(returncode, stdout, stderr, timed_out, 0.1, False)


def _completed(returncode=0, stdout="", stderr=""):
    m = MagicMock()
    m.returncode = returncode
    m.stdout = stdout
    m.stderr = stderr
    return m


class TestFormatResult(unittest.TestCase):
    def test_stdout_only(self):
        self.assertEqual(shell_ops._format_result(_completed(0, "hello")), "hello")

    def test_stderr_appended(self):
        out = shell_ops._format_result(_completed(0, "out", "warn"))
        self.assertIn("out", out)
        self.assertIn("--- stderr ---", out)
        self.assertIn("warn", out)

    def test_exit_code_appended_on_failure(self):
        out = shell_ops._format_result(_completed(1, "x"))
        self.assertIn("[exit code: 1]", out)

    def test_no_output(self):
        self.assertEqual(shell_ops._format_result(_completed(0, "", "")), "(no output)")


class TestRunShell(unittest.TestCase):
    def test_success(self):
        with patch.object(shell_ops.proc_tree, "run", return_value=_result(0, "done")):
            self.assertEqual(shell_ops.run_shell("echo done"), "done")

    def test_timeout_keeps_partial_output(self):
        with patch.object(shell_ops.proc_tree, "run", return_value=_result(None, "step 1 done", "", True)):
            out = shell_ops.run_shell("sleep 100")
        self.assertIn("timed out", out)
        self.assertIn("step 1 done", out)

    def test_commands_run_like_a_normal_terminal(self):
        with patch.object(shell_ops.proc_tree, "run", return_value=_result(0, "x")) as run, \
                patch.dict(shell_ops.os.environ, {"NoDefaultCurrentDirectoryInExePath": "1"}):
            shell_ops.run_shell("build.bat")
        env = run.call_args.kwargs["env"]
        self.assertFalse(any(k.lower() == "nodefaultcurrentdirectoryinexepath" for k in env))

    @unittest.skipUnless(shell_ops._OS == "Windows", "cmd only on Windows")
    def test_real_cmd_keeps_quoted_paths(self):
        import os
        import tempfile
        d = tempfile.mkdtemp(prefix="px shell ")
        with open(os.path.join(d, "a b.txt"), "w", encoding="utf-8") as f:
            f.write("inside")
        out = shell_ops.run_shell('type "a b.txt"', cwd=d, timeout=30)
        self.assertEqual(out, "inside")


class TestNativeShellArgv(unittest.TestCase):
    def test_powershell_passes_command_as_single_argv(self):
        with patch.object(shell_ops, "_run_argv", return_value="ok") as ra:
            shell_ops.powershell("Get-Process")
        argv = ra.call_args[0][0]
        # Command is a discrete argv entry after -Command (no wrapping quotes).
        self.assertIn("-Command", argv)
        self.assertTrue(any("Get-Process" in a for a in argv))

    def test_run_argv_passes_argv_list(self):
        with patch.object(shell_ops.proc_tree, "run", return_value=_result(0, "x")) as run:
            shell_ops._run_argv(["echo", "hi"])
        self.assertEqual(run.call_args[0][0], ["echo", "hi"])


class TestBackgroundRegistry(unittest.TestCase):
    def tearDown(self):
        with shell_ops._BG_LOCK:
            shell_ops._BG_PROCS.clear()

    def test_reap_removes_exited_processes(self):
        exited = MagicMock()
        exited.poll.return_value = 0  # already exited
        running = MagicMock()
        running.poll.return_value = None
        with shell_ops._BG_LOCK:
            shell_ops._BG_PROCS.clear()
            shell_ops._BG_PROCS[1] = exited
            shell_ops._BG_PROCS[2] = running
        shell_ops._reap_finished_bg()
        self.assertNotIn(1, shell_ops._BG_PROCS)
        self.assertIn(2, shell_ops._BG_PROCS)

    def test_kill_background_terminates_running(self):
        proc = MagicMock()
        proc.poll.return_value = None  # running
        with shell_ops._BG_LOCK:
            shell_ops._BG_PROCS.clear()
            shell_ops._BG_PROCS[99] = proc
        with patch.object(shell_ops.proc_tree, "kill_tree") as kill_tree:
            killed = shell_ops.kill_background_processes()
        self.assertEqual(killed, 1)
        proc.terminate.assert_called_once()
        kill_tree.assert_called_once_with(proc)
        self.assertEqual(len(shell_ops._BG_PROCS), 0)

    def test_run_shell_bg_tracks_pid_and_gives_no_input(self):
        fake_proc = MagicMock()
        fake_proc.pid = 4321
        with patch.object(shell_ops.proc_tree, "popen", return_value=fake_proc) as popen:
            out = shell_ops.run_shell_bg("npm run dev")
        self.assertIn("4321", out)
        self.assertIn(4321, shell_ops._BG_PROCS)
        self.assertIs(popen.call_args.kwargs["stdin"], subprocess.DEVNULL)


if __name__ == "__main__":
    unittest.main()
