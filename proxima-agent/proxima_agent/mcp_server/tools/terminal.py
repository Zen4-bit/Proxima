"""Terminal tools: commands, background processes and edit-and-test."""
import atexit
import itertools
import os
import platform
import shutil
import subprocess
import threading
import time
from typing import Annotated, Literal, Optional

from pydantic import Field

from ...tools.coding import repo_intel
from ...tools.system import proc_tree
from ..policy import scan_shell
from ._common import edit_pairs, fail, resolve_path, short

_OS = platform.system()
_PS_PREFIX = "[Console]::OutputEncoding=[System.Text.Encoding]::UTF8; $ProgressPreference='SilentlyContinue'; "
Shell = Literal["auto", "powershell", "cmd", "bash", "sh"]


def _argv(command: str, shell: str):
    """Command line for `shell`; cmd gets one string because it parses its own command line."""
    if shell == "auto":
        shell = "powershell" if _OS == "Windows" else ("bash" if shutil.which("bash") else "sh")
    if shell == "powershell":
        exe = "powershell" if _OS == "Windows" else (shutil.which("pwsh") or "pwsh")
        return [exe, "-NoProfile", "-NonInteractive", "-Command", _PS_PREFIX + command]
    if shell == "cmd":
        if _OS != "Windows":
            fail("cmd is only available on Windows. Use shell='bash' or 'sh'.")
        system32 = os.path.join(os.environ.get("SystemRoot") or r"C:\Windows", "System32")
        comspec = os.environ.get("COMSPEC") or os.path.join(system32, "cmd.exe")
        # /s strips only the outer quotes added here, so the command runs as written.
        return f'"{comspec}" /d /s /c "{command}"'
    return [shutil.which(shell) or f"/bin/{shell}", "-c", command]


def _env() -> dict:
    return proc_tree.user_env({"PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1", "GIT_TERMINAL_PROMPT": "0",
                               "GIT_PAGER": "cat", "PAGER": "cat", "NO_COLOR": "1"})


def _run(command: str, cwd: str, shell: str, timeout: int) -> str:
    try:
        r = proc_tree.run(_argv(command, shell), cwd=cwd, env=_env(), timeout=timeout)
    except FileNotFoundError:
        fail(f"The {shell} shell was not found on this computer. Try shell='auto'.")
    except OSError as e:
        fail(f"Could not start the command: {e}")
    out, err = r.stdout, r.stderr
    parts = []
    if r.timed_out:
        parts.append(f"Stopped after {timeout}s (timeout), together with the programs it started. "
                     "For long tasks use start_process.")
    code = "stopped" if r.returncode is None else r.returncode
    parts.append(f"Exit code: {code}  |  {r.seconds:.1f}s  |  in {cwd}")
    if r.left_running and not r.timed_out:
        parts.append("(A program it started is still running in the background.)")
    if out and out.strip():
        parts.append(out.rstrip())
    if err and err.strip():
        parts.append("--- stderr ---\n" + err.rstrip())
    if not (out or "").strip() and not (err or "").strip():
        parts.append("(no output)")
    return "\n".join(parts)


class _Processes:
    def __init__(self):
        self._lock = threading.Lock()
        self._ids = itertools.count(1)
        self._items: dict[int, dict] = {}

    def _log_dir(self) -> str:
        path = os.path.join(os.path.expanduser("~"), ".proxima-agent", "processes")
        os.makedirs(path, exist_ok=True)
        return path

    def start(self, command: str, cwd: str, shell: str) -> dict:
        pid_id = next(self._ids)
        log_path = os.path.join(self._log_dir(), f"process_{os.getpid()}_{pid_id}.log")
        log = open(log_path, "wb")
        try:
            proc = proc_tree.popen(_argv(command, shell), cwd=cwd, env=_env(),
                                   stdout=log, stderr=subprocess.STDOUT)
        except OSError as e:
            log.close()
            fail(f"Could not start the command: {e}")
        item = {"id": pid_id, "proc": proc, "log": log, "log_path": log_path,
                "command": command, "cwd": cwd, "started": time.time()}
        with self._lock:
            self._items[pid_id] = item
        return item

    def get(self, pid_id: int) -> Optional[dict]:
        with self._lock:
            return self._items.get(pid_id)

    def all(self) -> list[dict]:
        with self._lock:
            return list(self._items.values())

    def stop(self, pid_id: int) -> bool:
        item = self.get(pid_id)
        if not item:
            return False
        proc_tree.kill_tree(item["proc"])
        proc_tree.release(item["proc"])
        try:
            item["log"].close()
        except Exception:
            pass
        return True

    def stop_all(self) -> None:
        for item in self.all():
            self.stop(item["id"])


processes = _Processes()
atexit.register(processes.stop_all)


def _tail(path: str, lines: int) -> str:
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            f.seek(max(0, size - 4 * 1024 * 1024))
            content = proc_tree.decode_output(f.read())
    except OSError:
        return ""
    rows = content.splitlines()
    if len(rows) > lines:
        return f"... ({len(rows) - lines} earlier lines hidden)\n" + "\n".join(rows[-lines:])
    return "\n".join(rows)


def _state(item: dict) -> str:
    code = item["proc"].poll()
    return "running" if code is None else f"finished (exit code {code})"


def register(kit) -> None:
    @kit.tool("terminal", title="Run command", open_world=True,
              summary=lambda p: f"Run: {short(p['command'], 90)}",
              details=lambda p: p["command"], risks=lambda p: scan_shell(p["command"]))
    def run_command(
        command: Annotated[str, Field(description="Command line to run. Chain steps with && or ; as the shell allows.")],
        cwd: Annotated[Optional[str], Field(description="Folder to run in. Defaults to the working folder.")] = None,
        shell: Annotated[Shell, Field(description="auto = PowerShell on Windows, bash elsewhere.")] = "auto",
        timeout: Annotated[int, Field(description="Seconds before the command is stopped.")] = 120,
    ) -> str:
        """Run a terminal command and wait for it to finish. Returns exit code, output
        and errors. The command cannot read keyboard input, so pass flags like -y.
        For servers, watchers or anything long-running use start_process."""
        folder = resolve_path(cwd) if cwd else os.getcwd()
        if not os.path.isdir(folder):
            fail(f"Folder not found: {folder}")
        return _run(command, folder, shell, max(1, min(int(timeout), 3600)))

    @kit.tool("terminal", title="Start background process", open_world=True,
              summary=lambda p: f"Start: {short(p['command'], 90)}",
              details=lambda p: p["command"], risks=lambda p: scan_shell(p["command"]))
    def start_process(
        command: str,
        cwd: Optional[str] = None,
        shell: Shell = "auto",
        wait_seconds: Annotated[int, Field(description="Wait this long, then return the first output.")] = 5,
    ) -> str:
        """Start a long-running command (dev server, watcher, build) in the background.
        Returns a process id; read more output with process_output and stop it with
        stop_process."""
        folder = resolve_path(cwd) if cwd else os.getcwd()
        if not os.path.isdir(folder):
            fail(f"Folder not found: {folder}")
        item = processes.start(command, folder, shell)
        time.sleep(max(0, min(int(wait_seconds), 60)))
        return (f"Process id: {item['id']}  |  {_state(item)}\n"
                f"First output:\n{_tail(item['log_path'], 60) or '(nothing yet)'}")

    @kit.tool("terminal", title="Background process output", read_only=True,
              summary=lambda p: f"Output of process {p['process_id']}")
    def process_output(process_id: int, last_lines: int = 100) -> str:
        """Latest output of a background process and whether it is still running."""
        item = processes.get(process_id)
        if not item:
            fail(f"No process with id {process_id}. Use list_processes.")
        return f"{_state(item)}\n{_tail(item['log_path'], max(1, min(last_lines, 2000))) or '(no output yet)'}"

    @kit.tool("terminal", title="Stop background process", summary=lambda p: f"Stop process {p['process_id']}")
    def stop_process(process_id: int) -> str:
        """Stop a background process started with start_process (and its child processes)."""
        if not processes.stop(process_id):
            fail(f"No process with id {process_id}. Use list_processes.")
        return f"Stopped process {process_id}."

    @kit.tool("terminal", title="List background processes", read_only=True)
    def list_processes() -> str:
        """Background processes started in this session."""
        items = processes.all()
        if not items:
            return "No background processes."
        return "\n".join(f"[{i['id']}] {_state(i)}  {short(i['command'], 80)}  (in {i['cwd']})" for i in items)

    def _edit_test_details(p: dict) -> str:
        try:
            changes = "\n\n".join(f"- {e['old']}\n+ {e['new']}" for e in edit_pairs(p["edits"]))
        except Exception:
            changes = str(p.get("edits"))
        return f"Test command:\n{p['test_command']}\n\nChanges to {p['path']}:\n{changes}"

    @kit.tool("terminal", title="Edit and test", summary=lambda p: f"Edit {p['path']} and run tests",
              details=_edit_test_details, risks=lambda p: scan_shell(p["test_command"]))
    def edit_and_test(
        path: Annotated[str, Field(description="File to edit (relative to the project folder, or a full path).")],
        edits: Annotated[list[dict], Field(description='List of {"old_text": exact text, "new_text": replacement}.')],
        test_command: Annotated[str, Field(description="Command that runs the relevant tests (run in the project folder).")],
        project: Annotated[str, Field(description="Project folder.")] = ".",
        attempts: Annotated[int, Field(description="Kept for older clients; the edits are applied once.")] = 1,
        timeout: Annotated[int, Field(description="Seconds the tests may take.")] = 300,
    ) -> dict:
        """Apply edits to a file, run the tests before and after, and keep the edit
        unless it makes things worse (then the original file is put back). Each
        old_text must match exactly one place. The result says whether the edit was
        kept and whether the tests now pass."""
        root = resolve_path(project)
        if not os.path.isdir(root):
            fail(f"Project folder not found: {root}")
        full = resolve_path(path) if os.path.isabs(os.path.expanduser(path)) else resolve_path(os.path.join(root, path))
        markers = "".join(f"<<<old<<<{e['old']}===new==={e['new']}>>>end>>>" for e in edit_pairs(edits))
        result = repo_intel.autonomous_repair_loop(
            full, markers, test_command, root,
            run_tests=lambda command: proc_tree.run(_argv(command, "auto"), cwd=root, env=_env(),
                                                    timeout=max(5, min(int(timeout), 3600))),
        )
        if isinstance(result, dict) and result.get("error"):
            fail(str(result["error"]))
        return result
