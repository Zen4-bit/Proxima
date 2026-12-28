"""Proxima — Shell Operations.
Cross-platform shell command and background process execution.
"""
import os
import platform
import subprocess
import threading

from . import proc_tree

_OS = platform.system()

# Subprocess output is decoded as UTF-8 to prevent Mojibake and encoding crashes.
# Force Windows PowerShell 5.1 to emit UTF-8.
_PS_UTF8_PREFIX = "[Console]::OutputEncoding=[System.Text.Encoding]::UTF8; "

# Background process registry
_BG_PROCS: dict[int, subprocess.Popen] = {}
_BG_LOCK = threading.Lock()


def _env() -> dict:
    return proc_tree.user_env({"PYTHONIOENCODING": "utf-8"})


def _cmd_line(cmd: str) -> str:
    """cmd reads its own command line, so the command goes in as one string, as typed."""
    comspec = os.environ.get("COMSPEC") or os.path.join(os.environ.get("SystemRoot") or r"C:\Windows",
                                                         "System32", "cmd.exe")
    return f'"{comspec}" /d /s /c "{cmd}"'


def _reap_finished_bg():
    with _BG_LOCK:
        for pid in list(_BG_PROCS):
            proc = _BG_PROCS[pid]
            try:
                if proc.poll() is not None:
                    _BG_PROCS.pop(pid, None)
                    proc_tree.release(proc)
            except Exception:
                _BG_PROCS.pop(pid, None)


def kill_background_processes() -> int:
    with _BG_LOCK:
        procs = list(_BG_PROCS.items())
        _BG_PROCS.clear()
    killed = 0
    for _pid, proc in procs:
        try:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    pass
                proc_tree.kill_tree(proc)
                killed += 1
            proc_tree.release(proc)
        except Exception:
            pass
    return killed


def _format_result(result):
    output = ""
    if result.stdout:
        output += result.stdout
    if result.stderr:
        output += ("\n--- stderr ---\n" + result.stderr) if result.stdout else result.stderr
    if result.returncode not in (0, None):
        output += f"\n[exit code: {result.returncode}]"
    return output.strip() or "(no output)"


def _run(args, label, cwd=None, timeout=60):
    """Runs a command; on timeout stops its process tree and returns the output so far."""
    try:
        result = proc_tree.run(args, cwd=cwd or os.getcwd(), env=_env(), timeout=timeout)
    except FileNotFoundError:
        return f"Error: program not found: {label}"
    except Exception as e:
        return f"Error: {e}"
    if result.timed_out:
        partial = (result.stdout or "").strip() or (result.stderr or "").strip()
        note = f"Command timed out after {timeout}s and was stopped: {label}"
        return note + ("\nOutput before it was stopped:\n" + _format_result(result) if partial else "")
    return _format_result(result)


def _run_argv(argv, cwd=None, timeout=60):
    return _run(list(argv), argv, cwd=cwd, timeout=timeout)


def run_shell(cmd, cwd=None, timeout=60):
    args = _cmd_line(cmd) if _OS == "Windows" else ["/bin/sh", "-c", cmd]
    return _run(args, cmd, cwd=cwd, timeout=timeout)


def run_shell_bg(cmd, cwd=None):
    _reap_finished_bg()
    args = _cmd_line(cmd) if _OS == "Windows" else ["/bin/sh", "-c", cmd]
    # stdin=DEVNULL: a background process must not read the agent's stdin.
    proc = proc_tree.popen(args, cwd=cwd or os.getcwd(), env=_env(), stdin=subprocess.DEVNULL,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    with _BG_LOCK:
        _BG_PROCS[proc.pid] = proc
    return f"Started background process (PID: {proc.pid}): {cmd}"


def native_shell(cmd, cwd=None, timeout=60):
    if _OS == "Windows":
        return powershell(cmd, cwd=cwd, timeout=timeout)
    else:
        # Try bash first, fallback to sh. Pass cmd as a single argv argument so
        # embedded quotes/`$()`/backticks can't break out of an outer wrapper.
        bash = "/bin/bash" if os.path.exists("/bin/bash") else "/bin/sh"
        return _run_argv([bash, "-c", cmd], cwd=cwd, timeout=timeout)


def powershell(cmd, cwd=None, timeout=60):
    if _OS != "Windows":
        # Check if pwsh (PowerShell Core) is available cross-platform
        import shutil
        if shutil.which("pwsh"):
            return _run_argv(["pwsh", "-NoProfile", "-Command", _PS_UTF8_PREFIX + cmd], cwd=cwd, timeout=timeout)
        return "PowerShell not available on this OS. Use native_shell() or run_shell() instead."
    return _run_argv(["powershell", "-NoProfile", "-NonInteractive", "-Command", _PS_UTF8_PREFIX + cmd],
                     cwd=cwd, timeout=timeout)


# Aliases
shell = run_shell
shell_bg = run_shell_bg
