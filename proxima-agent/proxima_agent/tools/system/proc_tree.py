"""Starts process trees that can be stopped together, and reads and decodes their output."""
import os
import platform
import signal
import subprocess
import threading
import time
from collections import deque
from dataclasses import dataclass
from typing import Callable, Optional, Union

_OS = platform.system()
_HEAD_BYTES = 256 * 1024
_TAIL_BYTES = 2 * 1024 * 1024


def user_env(extra: Optional[dict] = None) -> dict:
    """Environment for terminal commands: programs in the current folder can be started by name."""
    env = {k: v for k, v in os.environ.items() if k.lower() != "nodefaultcurrentdirectoryinexepath"}
    if extra:
        env.update(extra)
    return env


def _as_utf8(data: bytes) -> Optional[str]:
    """`data` decoded if it is UTF-8 (a split character at either end is allowed), else None."""
    start = 0
    while start < min(3, len(data)) and 0x80 <= data[start] <= 0xBF:
        start += 1
    chunk = data[start:]
    try:
        return chunk.decode("utf-8")
    except UnicodeDecodeError as e:
        if e.reason == "unexpected end of data" and e.end == len(chunk) and len(chunk) - e.start < 4:
            return chunk[:e.start].decode("utf-8")
        return None


def decode_output(data: bytes, encoding: Optional[str] = None) -> str:
    """Decodes output as UTF-8 when valid, else with the console code page."""
    if not data:
        return ""
    if encoding:
        return data.decode(encoding, errors="replace")
    text = _as_utf8(data)
    if text is not None:
        return text
    if _OS == "Windows":
        try:
            import ctypes
            return data.decode(f"cp{ctypes.windll.kernel32.GetOEMCP()}", errors="replace")
        except (OSError, LookupError, AttributeError, ValueError):
            pass
    import locale
    try:
        return data.decode(locale.getpreferredencoding(False) or "utf-8", errors="replace")
    except LookupError:
        return data.decode("utf-8", errors="replace")


def _kernel32():
    import ctypes
    from ctypes import wintypes
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateJobObjectW.restype = wintypes.HANDLE
    k32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    k32.AssignProcessToJobObject.restype = wintypes.BOOL
    k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    k32.TerminateJobObject.restype = wintypes.BOOL
    k32.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
    k32.CloseHandle.restype = wintypes.BOOL
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    return k32


def _attach_job(proc: subprocess.Popen) -> None:
    try:
        k32 = _kernel32()
        job = k32.CreateJobObjectW(None, None)
        if not job:
            return
        if k32.AssignProcessToJobObject(job, int(proc._handle)):
            proc._proxima_job = job
        else:
            k32.CloseHandle(job)
    except (OSError, AttributeError, ValueError, TypeError):
        pass


def release(proc: subprocess.Popen) -> None:
    """Closes the job handle; the processes keep running."""
    job = getattr(proc, "_proxima_job", None)
    if job:
        proc._proxima_job = None
        try:
            _kernel32().CloseHandle(job)
        except (OSError, AttributeError):
            pass


def popen(args: Union[str, list], *, cwd: Optional[str] = None, env: Optional[dict] = None,
          stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
          **kwargs) -> subprocess.Popen:
    """Starts a program in its own group, so kill_tree can end it and its children."""
    if _OS == "Windows":
        flags = kwargs.pop("creationflags", 0) | subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
        proc = subprocess.Popen(args, cwd=cwd, env=env, stdin=stdin, stdout=stdout, stderr=stderr,
                                creationflags=flags, **kwargs)
        _attach_job(proc)
        return proc
    return subprocess.Popen(args, cwd=cwd, env=env, stdin=stdin, stdout=stdout, stderr=stderr,
                            start_new_session=True, **kwargs)


def kill_tree(proc: subprocess.Popen, grace: float = 2.0) -> None:
    """Ends the program and every program it started (also ones whose parent already exited)."""
    if _OS == "Windows":
        job = getattr(proc, "_proxima_job", None)
        if job:
            try:
                _kernel32().TerminateJobObject(job, 1)
            except (OSError, AttributeError):
                pass
        if proc.poll() is None:
            try:
                subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)],
                               capture_output=True, timeout=15, stdin=subprocess.DEVNULL)
            except (OSError, subprocess.SubprocessError):
                pass
        if proc.poll() is None:
            try:
                proc.kill()
            except OSError:
                pass
        return
    try:
        pgid = os.getpgid(proc.pid)
    except (ProcessLookupError, OSError):
        pgid = None
    if pgid is not None:
        try:
            os.killpg(pgid, signal.SIGTERM)
        except (ProcessLookupError, PermissionError, OSError):
            pass
        deadline = time.monotonic() + grace
        while proc.poll() is None and time.monotonic() < deadline:
            time.sleep(0.05)
        try:
            os.killpg(pgid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError, OSError):
            pass
    if proc.poll() is None:
        try:
            proc.kill()
        except OSError:
            pass


class _Collector:
    """Reads one output stream in the background, keeping the start and the end."""

    def __init__(self, stream):
        self._lock = threading.Lock()
        self._head = bytearray()
        self._tail: deque = deque()
        self._tail_len = 0
        self.dropped = 0
        self._thread = None
        if stream is not None:
            self._thread = threading.Thread(target=self._pump, args=(stream,), daemon=True)
            self._thread.start()

    def _pump(self, stream) -> None:
        try:
            fd = stream.fileno()
            while True:
                chunk = os.read(fd, 65536)
                if not chunk:
                    break
                self._add(chunk)
        except (OSError, ValueError):
            pass
        finally:
            try:
                stream.close()
            except (OSError, ValueError):
                pass

    def _add(self, chunk: bytes) -> None:
        with self._lock:
            room = _HEAD_BYTES - len(self._head)
            if room > 0:
                self._head += chunk[:room]
                chunk = chunk[room:]
            if not chunk:
                return
            self._tail.append(chunk)
            self._tail_len += len(chunk)
            while self._tail_len > _TAIL_BYTES and len(self._tail) > 1:
                old = self._tail.popleft()
                self._tail_len -= len(old)
                self.dropped += len(old)

    def join(self, timeout: float) -> bool:
        """True when the stream has ended."""
        if self._thread is None:
            return True
        self._thread.join(timeout)
        return not self._thread.is_alive()

    def text(self, decode: Callable[[bytes], str]) -> str:
        with self._lock:
            head = bytes(self._head)
            tail = b"".join(self._tail)
            dropped = self.dropped
        if not dropped:
            return decode(head + tail)
        return (decode(head) + f"\n\n[... {dropped:,} bytes of output not kept ...]\n\n" + decode(tail))


@dataclass
class RunResult:
    returncode: Optional[int]
    stdout: str
    stderr: str
    timed_out: bool
    seconds: float
    left_running: bool  # child processes still hold the output open


def run(args: Union[str, list], *, cwd: Optional[str] = None, env: Optional[dict] = None,
        timeout: float = 120, encoding: Optional[str] = None, input_data: Optional[bytes] = None) -> RunResult:
    """Runs a program; on timeout stops its tree; never blocks on output held open by children."""
    started = time.monotonic()
    proc = popen(args, cwd=cwd, env=env,
                 stdin=subprocess.PIPE if input_data is not None else subprocess.DEVNULL)
    out = _Collector(proc.stdout)
    err = _Collector(proc.stderr)
    if input_data is not None:
        try:
            proc.stdin.write(input_data)
        except (OSError, ValueError):
            pass
        finally:
            try:
                proc.stdin.close()
            except (OSError, ValueError):
                pass
    timed_out = False
    try:
        proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        timed_out = True
        kill_tree(proc)
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            pass
    ended = out.join(3.0 if timed_out else 2.0)
    ended = err.join(1.0) and ended
    release(proc)
    decode = (lambda b: decode_output(b, encoding))
    return RunResult(proc.returncode, out.text(decode), err.text(decode), timed_out,
                     time.monotonic() - started, not ended)
