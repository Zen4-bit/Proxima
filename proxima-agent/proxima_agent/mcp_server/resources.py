"""Browser, desktop and screen controllers shared across tool calls."""
import concurrent.futures
import os
import platform
import queue
import threading
import time
from typing import Any, Callable

_IS_WINDOWS = platform.system() == "Windows"


def _ui_thread_init() -> None:
    if _IS_WINDOWS:
        try:
            import comtypes
            comtypes.CoInitialize()
        except Exception:
            pass
        try:
            from ..tools._exec_worker import _set_dpi_aware
            _set_dpi_aware()
        except Exception:
            pass


class _UiWorker:
    """Single UI thread (COM needs a fixed thread), replaced by a new one when a call hangs."""

    def __init__(self):
        self._lock = threading.Lock()
        self._queue = None

    def _spawn(self):
        q: "queue.Queue" = queue.Queue()

        def loop():
            _ui_thread_init()
            while True:
                item = q.get()
                if item is None:
                    return
                fn, future = item
                if future.set_running_or_notify_cancel():
                    try:
                        future.set_result(fn())
                    except BaseException as e:
                        future.set_exception(e)

        threading.Thread(target=loop, name="proxima-ui", daemon=True).start()
        return q

    def run(self, fn: Callable[[], Any], timeout: float) -> Any:
        with self._lock:
            if self._queue is None:
                self._queue = self._spawn()
            q = self._queue
        future: concurrent.futures.Future = concurrent.futures.Future()
        q.put((fn, future))
        try:
            return future.result(timeout=timeout)
        except concurrent.futures.TimeoutError:
            with self._lock:
                if self._queue is q:
                    self._queue = None
            # Cancel queued actions so they never run after their callers have given up.
            while True:
                try:
                    item = q.get_nowait()
                except queue.Empty:
                    break
                if item is not None:
                    item[1].cancel()
            q.put(None)
            raise TimeoutError(
                f"The app did not respond within {int(timeout)} seconds. "
                "It may be frozen or showing a dialog; check it with screenshot, then try again."
            ) from None
        except concurrent.futures.CancelledError:
            raise TimeoutError(
                "An earlier action on the desktop did not finish, so this one was not done. "
                "Check the app with a screenshot, then try again."
            ) from None


_ui_worker = _UiWorker()


def on_ui_thread(fn: Callable[..., Any], *args, timeout: float = 120.0, **kwargs) -> Any:
    return _ui_worker.run(lambda: fn(*args, **kwargs), timeout)


class _BrowserHolder:
    def __init__(self):
        self._lock = threading.RLock()
        self._browser = None

    def _healthy(self) -> bool:
        from ..tools.browser_cdp import PageBlocked
        try:
            return self._browser is not None and self._browser._js("1+1") in ("2", 2)
        except PageBlocked:
            return True  # the browser responds; only the page is blocked
        except Exception:
            return False

    def get(self):
        from ..tools.browser_cdp import ChromeBrowser
        if not self._healthy():
            self._browser = ChromeBrowser()
        return self._browser

    def run(self, fn: Callable[[Any], Any]) -> Any:
        """Runs fn(browser) under the lock, retrying once with a fresh browser on connection errors."""
        with self._lock:
            browser = self.get()
            try:
                return fn(browser)
            except (ConnectionError, OSError, BrokenPipeError):
                self._browser = None
                browser = self.get()
                return fn(browser)

    def running(self) -> bool:
        from ..tools.browser_cdp import _is_cdp_alive
        try:
            return bool(_is_cdp_alive())
        except Exception:
            return False


browser = _BrowserHolder()


class _DesktopHolder:
    def __init__(self):
        self._desktop = None

    def get(self):
        if self._desktop is None:
            from ..tools.desktop import Desktop
            self._desktop = Desktop()
        return self._desktop

    def run(self, fn: Callable[[Any], Any]) -> Any:
        try:
            return on_ui_thread(lambda: fn(self.get()))
        except TimeoutError:
            # COM objects from the abandoned UI thread cannot be used on the new one.
            self._desktop = None
            raise


desktop = _DesktopHolder()


def computer():
    from ..tools.computer import computer as _computer
    return _computer


def capture_dir() -> str:
    from ..config import get_workspace_dir
    path = os.path.join(get_workspace_dir(), "screenshots")
    os.makedirs(path, exist_ok=True)
    return path


def capture_path(prefix: str) -> str:
    return os.path.join(capture_dir(), f"{prefix}_{int(time.time() * 1000)}.png")
