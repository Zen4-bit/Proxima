"""Persistent Python worker; each piece of code is sent to it at most once."""
import collections
import json
import os
import platform
import queue
import subprocess
import sys
import threading
import time

from .system import proc_tree

MAX_OUTPUT = 15000
DEFAULT_TIMEOUT = 120


def _max_output() -> int:
    """Resolves output character limit from config."""
    try:
        from .. import config
        return config.get_limit("max_exec_output_chars", MAX_OUTPUT)
    except Exception:
        return MAX_OUTPUT


def _safe_cwd() -> str:
    try:
        cwd = os.getcwd()
        if os.path.isdir(cwd):
            return cwd
    except Exception:
        pass
    try:
        from .. import config
        ws = config.get_workspace_dir()
        if os.path.isdir(ws):
            return ws
    except Exception:
        pass
    return os.path.expanduser("~")


def _truncate_output(output: str) -> str:
    """Truncates output to length limit."""
    cap = _max_output()
    if len(output) > cap:
        half = cap // 2
        output = (
            output[:half]
            + f"\n\n... [truncated {len(output) - cap} chars] ...\n\n"
            + output[-half:]
        )
    return output


def _format_result(stdout: str, stderr: str, success: bool) -> str:
    """Formats stdout and stderr outputs into execution result string."""
    parts = []
    if stdout.strip():
        parts.append(stdout.strip())
    if stderr.strip():
        parts.append(f"[stderr]\n{stderr.strip()}")
    output = "\n".join(parts) if parts else "(no output)"
    output = _truncate_output(output)
    status = "✓" if success else "✗ exit=1"
    return f"[{status}]\n{output}"


_STATE_LOST_BANNER = (
    "[Note: the Python session was restarted, so earlier variables and imports "
    "are gone. Re-create anything you still need.]"
)


def _inject_state_banner(result: str, banner: str) -> str:
    """Injects state loss restart warning banner into execution result."""
    if not banner:
        return result
    head, sep, rest = result.partition("\n")
    if sep:
        return f"{head}\n{banner}\n{rest}"
    return f"{result}\n{banner}"


class _PersistentWorker:
    """Manages a long-lived worker process for persistent executions."""

    def __init__(self):
        self._proc: subprocess.Popen | None = None
        self._cmd_id: int = 0
        self._lock = threading.Lock()
        self._state_lost: bool = False
        self._last_exception_type: str | None = None
        self._out_queue: queue.Queue | None = None
        self._stderr_tail: collections.deque = collections.deque(maxlen=40)

    def get_last_exception_type(self) -> str | None:
        """Gets exception type of the last code execution."""
        return self._last_exception_type

    @property
    def is_alive(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def _start(self):
        """Starts worker process."""
        self._cleanup()

        worker_script = os.path.join(os.path.dirname(__file__), "_exec_worker.py")
        py = sys.executable or ("python" if platform.system() == "Windows" else "python3")
        kwargs = {}
        if platform.system() == "Windows":
            kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW

        self._proc = subprocess.Popen(
            [py, "-u", worker_script],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=proc_tree.user_env({
                "PYTHONIOENCODING": "utf-8",
                "PROXIMA_EXEC_CWD": _safe_cwd(),
                # Lets the code start programs from its own folder (see proxima_agent/__init__.py).
                "PROXIMA_USER_CODE": "1",
            }),
            **kwargs,
        )
        self._cmd_id = 0
        self._out_queue = queue.Queue()
        self._stderr_tail = collections.deque(maxlen=40)

        out_queue = self._out_queue
        worker_proc = self._proc
        stderr_tail = self._stderr_tail

        def _reader():
            try:
                while True:
                    line = worker_proc.stdout.readline()
                    if not line:
                        out_queue.put(None)
                        break
                    out_queue.put(line.strip())
            except Exception:
                out_queue.put(None)

        threading.Thread(target=_reader, daemon=True).start()

        def _drain_stderr():
            try:
                while True:
                    line = worker_proc.stderr.readline()
                    if not line:
                        break
                    if line.strip():
                        stderr_tail.append(line.rstrip()[:500])
            except Exception:
                pass

        threading.Thread(target=_drain_stderr, daemon=True).start()

    def _cleanup(self):
        """Kills active worker process."""
        if self._proc:
            try:
                self._proc.stdin.close()
            except Exception:
                pass
            try:
                self._proc.kill()
                self._proc.wait(timeout=5)
            except Exception:
                pass
            self._proc = None

    def kill(self):
        """Kills the active execution worker."""
        with self._lock:
            self._cleanup()
            self._state_lost = False

    def execute(self, code: str, timeout: float = DEFAULT_TIMEOUT, cwd: str | None = None) -> str:
        """Executes code block inside the persistent worker."""
        with self._lock:
            return self._execute_locked(code, timeout, cwd)

    def _send(self, code: str, timeout: float, cwd: str | None) -> bool:
        """Sends the code to the worker; False if the worker is gone."""
        self._cmd_id += 1
        cmd = {"id": self._cmd_id, "code": code, "timeout": timeout, "cwd": cwd or _safe_cwd()}
        try:
            self._proc.stdin.write(json.dumps(cmd) + "\n")
            self._proc.stdin.flush()
            return True
        except (BrokenPipeError, OSError, ValueError, AttributeError):
            return False

    def _stopped_while_running(self, banner: str) -> str:
        self._cleanup()
        self._last_exception_type = "WorkerCrash"
        reason = "\n".join(list(self._stderr_tail)[-8:])
        return _inject_state_banner(
            "[✗ exit=1]\n"
            "ERROR: The Python session stopped while running this code, so it may have run only "
            "partly. It was not run again. Earlier variables and imports are gone."
            + (f"\nLast messages from Python:\n{reason}" if reason else ""),
            banner,
        )

    def _execute_locked(self, code: str, timeout: float, cwd: str | None) -> str:
        """Runs execution flow on the persistent worker."""
        was_previously_alive = self._proc is not None
        if not self.is_alive:
            self._start()
            if was_previously_alive:
                self._state_lost = True

        if not self._send(code, timeout, cwd):
            # Nothing ran yet, so the code is sent once to a fresh worker.
            self._cleanup()
            self._start()
            self._state_lost = True
            if not self._send(code, timeout, cwd):
                self._cleanup()
                self._last_exception_type = "WorkerCrash"
                return "[✗ exit=1]\nERROR: Python could not be started on this computer, so the code did not run."

        banner = ""
        if self._state_lost:
            banner = _STATE_LOST_BANNER
            self._state_lost = False

        # The worker enforces `timeout` itself; this deadline catches a stuck worker.
        deadline = time.monotonic() + timeout + 30

        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                self._cleanup()
                self._state_lost = True
                self._last_exception_type = "TimeoutError"
                return _inject_state_banner(
                    "[✗ exit=1]\n"
                    f"ERROR: Code did not finish within {timeout:.0f} seconds and the Python "
                    "session had to be restarted.",
                    banner,
                )

            try:
                result_line = self._out_queue.get(timeout=remaining)
            except queue.Empty:
                continue

            if result_line is None:
                return self._stopped_while_running(banner)

            try:
                r = json.loads(result_line)
            except (json.JSONDecodeError, ValueError):
                return self._stopped_while_running(banner)

            if not isinstance(r, dict) or r.get("ready"):
                continue
            if r.get("id") not in (self._cmd_id, 0):
                continue

            self._last_exception_type = r.get("exception_type")
            result = _format_result(r.get("stdout", ""), r.get("stderr", ""), r.get("success", False))
            return _inject_state_banner(result, banner)


_worker = _PersistentWorker()


def execute_code(code: str, timeout: float = DEFAULT_TIMEOUT, cwd: str | None = None) -> str:
    """Executes code block using persistent worker with fallback."""
    return _worker.execute(code, timeout=timeout, cwd=cwd)


def get_last_exception_type() -> str | None:
    """Gets exception type of the last code execution."""
    return _worker.get_last_exception_type()


def kill_worker():
    """Kills the active execution worker."""
    _worker.kill()
