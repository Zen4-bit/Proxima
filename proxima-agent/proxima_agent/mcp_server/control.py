"""JSON-lines control channel to the Proxima app over stdin/stdout."""
import itertools
import json
import os
import sys
import threading
from typing import Callable, Optional


class Control:
    def __init__(self, connected: bool, auto_decision: str = "deny"):
        self.connected = connected
        self._auto_decision = auto_decision
        self._out = None
        self._out_lock = threading.Lock()
        self._ids = itertools.count(1)
        self._pending: dict[str, dict] = {}
        self._pending_lock = threading.Lock()
        self._handlers: dict[str, Callable[[dict], None]] = {}
        self._closed = threading.Event()

    def open(self) -> None:
        """Reserves stdout for the protocol; stray prints go to stderr."""
        if not self.connected:
            return
        try:
            proto_fd = os.dup(1)
            self._out = os.fdopen(proto_fd, "w", encoding="utf-8", buffering=1)
            os.dup2(2, 1)
            sys.stdout = os.fdopen(os.dup(1), "w", encoding="utf-8", buffering=1)
        except OSError:
            self._out = sys.__stdout__
        # Child processes must not inherit the control pipe; some wait for it to close.
        self._in = sys.stdin
        try:
            in_fd = os.dup(0)
            self._in = os.fdopen(in_fd, "r", encoding="utf-8")
            null = os.open(os.devnull, os.O_RDONLY)
            os.dup2(null, 0)
            os.close(null)
            sys.stdin = open(os.devnull, "r", encoding="utf-8")
        except OSError:
            pass
        threading.Thread(target=self._read_loop, name="proxima-control", daemon=True).start()

    def on(self, message_type: str, handler: Callable[[dict], None]) -> None:
        self._handlers[message_type] = handler

    @property
    def closed(self) -> threading.Event:
        return self._closed

    def emit(self, event: dict) -> None:
        if not self.connected or self._out is None:
            if event.get("type") in ("status", "error"):
                print(f"[proxima-agent] {json.dumps(event, ensure_ascii=False)}", file=sys.stderr)
            return
        line = json.dumps(event, ensure_ascii=False, default=str)
        with self._out_lock:
            try:
                self._out.write(line + "\n")
                self._out.flush()
            except (OSError, ValueError):
                self._closed.set()

    def _request(self, message: dict, timeout: float) -> Optional[dict]:
        if not self.connected:
            return None
        req_id = f"r{next(self._ids)}"
        slot = {"event": threading.Event(), "reply": None}
        with self._pending_lock:
            self._pending[req_id] = slot
        self.emit({**message, "id": req_id})
        try:
            if not slot["event"].wait(timeout):
                self.emit({"type": "request_expired", "id": req_id})
                return None
            return slot["reply"]
        finally:
            with self._pending_lock:
                self._pending.pop(req_id, None)

    def deny_pending(self, reason: str = "The agent is stopping.") -> int:
        """Fails every pending request (approvals as denied); returns how many."""
        with self._pending_lock:
            slots = list(self._pending.values())
        for slot in slots:
            if slot["reply"] is None:
                slot["reply"] = {"decision": "deny", "ok": False, "error": reason}
            slot["event"].set()
        return len(slots)

    def approve(self, request: dict, timeout: float = 180.0) -> str:
        """Returns 'allow', 'always', 'deny' or 'timeout'."""
        if not self.connected:
            return self._auto_decision
        reply = self._request({"type": "approval_request", **request}, timeout)
        if reply is None:
            return "timeout"
        decision = reply.get("decision")
        return decision if decision in ("allow", "always", "deny") else "deny"

    def call(self, method: str, params: dict, timeout: float = 300.0) -> dict:
        if not self.connected:
            return {"ok": False, "error": "The Proxima app is not connected."}
        reply = self._request({"type": "call", "method": method, "params": params}, timeout)
        if reply is None:
            return {"ok": False, "error": "The Proxima app did not answer in time."}
        return reply

    def _resolve(self, message: dict) -> None:
        req_id = message.get("id")
        with self._pending_lock:
            slot = self._pending.get(req_id)
        if slot is not None:
            slot["reply"] = message
            slot["event"].set()

    def _read_loop(self) -> None:
        stream = getattr(self, "_in", None) or sys.stdin
        try:
            for raw in stream:
                raw = raw.strip()
                if not raw:
                    continue
                try:
                    message = json.loads(raw)
                except ValueError:
                    continue
                if not isinstance(message, dict):
                    continue
                if message.get("type") in ("approval_response", "call_result"):
                    self._resolve(message)
                    continue
                handler = self._handlers.get(message.get("type"))
                if handler is not None:
                    try:
                        handler(message)
                    except Exception as e:
                        self.emit({"type": "log", "level": "error", "message": f"control handler failed: {e}"})
        except (OSError, ValueError):
            pass
        finally:
            self._closed.set()
            with self._pending_lock:
                slots = list(self._pending.values())
            for slot in slots:
                slot["event"].set()
