"""Cloudflare / localhost.run tunnels for the agent link."""
import collections
import json
import os
import re
import subprocess
import threading
import time
from typing import Optional

from . import LinkError

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_DOWN_GRACE = 120


class _KillWithParent:
    """Windows job object: child processes end with this process, even on a crash."""

    def __init__(self):
        self.job = None
        if os.name != "nt":
            return
        try:
            import ctypes
            from ctypes import wintypes

            class IoCounters(ctypes.Structure):
                _fields_ = [(n, ctypes.c_ulonglong) for n in (
                    "ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
                    "ReadTransferCount", "WriteTransferCount", "OtherTransferCount")]

            class BasicLimits(ctypes.Structure):
                _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                            ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                            ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                            ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD),
                            ("SchedulingClass", wintypes.DWORD)]

            class ExtendedLimits(ctypes.Structure):
                _fields_ = [("BasicLimitInformation", BasicLimits), ("IoInfo", IoCounters),
                            ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                            ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]

            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            k32.CreateJobObjectW.restype = wintypes.HANDLE
            k32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
            k32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
            k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
            job = k32.CreateJobObjectW(None, None)
            if not job:
                return
            info = ExtendedLimits()
            info.BasicLimitInformation.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            if not k32.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info)):
                return
            self.job = job
            self._k32 = k32
        except (OSError, AttributeError):
            self.job = None

    def add(self, proc: subprocess.Popen) -> None:
        if self.job and getattr(proc, "_handle", None):
            try:
                self._k32.AssignProcessToJobObject(self.job, int(proc._handle))
            except OSError:
                pass


_guard = _KillWithParent()


def _record_pid(path: Optional[str], pid: Optional[int]) -> None:
    if not path or os.name == "nt":
        return
    try:
        if pid is None:
            os.remove(path)
        else:
            with open(path, "w", encoding="utf-8") as f:
                f.write(str(pid))
    except OSError:
        pass


def stop_leftover(path: str) -> None:
    """Ends a tunnel program left running by an agent that was killed (macOS / Linux)."""
    if os.name == "nt" or not os.path.isfile(path):
        return
    try:
        with open(path, encoding="utf-8") as f:
            pid = int(f.read().strip())
        name = subprocess.run(["ps", "-p", str(pid), "-o", "comm="], capture_output=True, text=True, errors="replace",
                              timeout=5).stdout.strip().lower()
        if "cloudflared" in name or os.path.basename(name) == "ssh":
            os.kill(pid, 15)
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    _record_pid(path, None)


class ProcessTunnel:
    """Runs a tunnel program and follows its output for the public address and health."""

    name = "tunnel"
    probe = True

    def __init__(self, port: int, pid_file: Optional[str] = None):
        self.port = port
        self.pid_file = pid_file
        self.proc: Optional[subprocess.Popen] = None
        self.base: Optional[str] = None
        self.up = False
        self.down_since: Optional[float] = None
        self.fatal: Optional[str] = None
        self.changed = threading.Event()
        self.tail = collections.deque(maxlen=30)
        self._closed = False

    def command(self) -> list[str]:
        raise NotImplementedError

    def on_line(self, line: str) -> None:
        raise NotImplementedError

    def _set_base(self, base: str) -> None:
        if base != self.base:
            self.base = base
            self.changed.set()

    def _read(self) -> None:
        proc = self.proc
        try:
            for raw in proc.stdout:
                line = raw.rstrip()
                if not line:
                    continue
                self.tail.append(line[:300])
                try:
                    self.on_line(line)
                except Exception:
                    pass
        except (OSError, ValueError):
            pass
        try:
            proc.stdout.close()
        except OSError:
            pass
        self.changed.set()

    def detail(self) -> str:
        return " | ".join(list(self.tail)[-4:])

    def start(self, timeout: float = 60) -> str:
        try:
            self.proc = subprocess.Popen(
                self.command(), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, encoding="utf-8", errors="replace", bufsize=1, creationflags=_NO_WINDOW)
        except OSError as e:
            raise LinkError("link_unavailable", f"{self.name} could not start: {e}") from e
        _guard.add(self.proc)
        _record_pid(self.pid_file, self.proc.pid)
        threading.Thread(target=self._read, name=f"proxima-{self.name}", daemon=True).start()
        deadline = time.monotonic() + timeout
        while True:
            if self._closed:
                self.close()
                raise LinkError("link_unavailable", f"{self.name} closed while starting")
            if self.fatal:
                self.close()
                raise LinkError("link_unavailable", f"{self.name}: {self.fatal}")
            if self.base and self.up:
                return self.base
            if self.proc.poll() is not None:
                self.close()
                raise LinkError("link_unavailable", f"{self.name} stopped: {self.detail()}")
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                self.close()
                raise LinkError("link_unavailable", f"{self.name} timed out: {self.detail()}")
            self.changed.wait(min(remaining, 0.5))
            self.changed.clear()

    def broken(self) -> Optional[str]:
        if self._closed:
            return "closed"
        if self.fatal:
            return self.fatal
        if not self.proc or self.proc.poll() is not None:
            return f"{self.name} stopped: {self.detail()}"
        if self.down_since and time.monotonic() - self.down_since > _DOWN_GRACE:
            return f"{self.name} lost its connection"
        return None

    def close(self) -> None:
        self._closed = True
        proc = self.proc
        if proc and proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(5)
            except (OSError, subprocess.TimeoutExpired):
                try:
                    proc.kill()
                    proc.wait(5)
                except (OSError, subprocess.TimeoutExpired):
                    pass
        if proc:
            _record_pid(self.pid_file, None)
        self.changed.set()


class CloudflareTunnel(ProcessTunnel):
    name = "cloudflare"
    _URL = re.compile(r"https://(?!api\.)[a-z0-9-]+\.trycloudflare\.com")
    _FATAL = ("failed to request quick tunnel", "failed to unmarshal quick tunnel", "error code: 1015")

    def __init__(self, binary: str, port: int, config_path: str, pid_file: Optional[str] = None):
        super().__init__(port, pid_file)
        self.binary = binary
        self.config_path = config_path

    def command(self) -> list[str]:
        if not os.path.isfile(self.config_path):
            with open(self.config_path, "w", encoding="utf-8") as f:
                f.write("no-autoupdate: true\n")
        return [self.binary, "tunnel", "--config", self.config_path, "--no-autoupdate",
                "--metrics", "127.0.0.1:0", "--url", f"http://127.0.0.1:{self.port}"]

    def on_line(self, line: str) -> None:
        low = line.lower()
        if any(s in low for s in self._FATAL):
            self.fatal = line[:300]
            self.changed.set()
            return
        if not self.base:
            m = self._URL.search(line)
            if m:
                self._set_base(m.group(0))
        if "registered tunnel connection" in low and "unregistered" not in low:
            self.up, self.down_since = True, None
            self.changed.set()
        elif "unregistered tunnel connection" in low or "connection terminated" in low \
                or "serve tunnel error" in low:
            self.up = False
            if self.down_since is None:
                self.down_since = time.monotonic()


class LocalhostRunTunnel(ProcessTunnel):
    name = "localhost_run"

    def __init__(self, ssh: str, port: int, state_dir: str, pid_file: Optional[str] = None):
        super().__init__(port, pid_file)
        self.ssh = ssh
        self.state_dir = state_dir

    def command(self) -> list[str]:
        config = os.path.join(self.state_dir, "ssh_config")
        if not os.path.isfile(config):
            open(config, "w").close()
        # ssh splits this option at spaces: quote the path (forward slashes work on Windows OpenSSH).
        known = os.path.join(self.state_dir, "known_hosts").replace("\\", "/")
        return [self.ssh, "-T", "-F", config,
                "-o", "StrictHostKeyChecking=accept-new", "-o", f'UserKnownHostsFile="{known}"',
                "-o", "BatchMode=yes", "-o", "PubkeyAuthentication=no", "-o", "PasswordAuthentication=no",
                "-o", "ConnectTimeout=20", "-o", "ServerAliveInterval=30", "-o", "ServerAliveCountMax=3",
                "-o", "ExitOnForwardFailure=yes",
                "-R", f"80:127.0.0.1:{self.port}", "nokey@localhost.run", "--", "--output", "json"]

    def on_line(self, line: str) -> None:
        if not line.startswith("{"):
            if re.search(r"permission denied \(", line, re.IGNORECASE):
                self.fatal = line[:300]
                self.changed.set()
            return
        try:
            event = json.loads(line)
        except ValueError:
            return
        if str(event.get("type", "")).endswith("tunnel.registered"):
            address = (event.get("data") or {}).get("address") or event.get("subject")
            if address and re.fullmatch(r"[A-Za-z0-9.-]+", address):
                self.up = True
                self._set_base(f"https://{address}")
