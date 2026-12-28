"""Entry point: runs the agent MCP server and talks to the Proxima app over stdio."""
import argparse
import asyncio
import hmac
import os
import secrets
import socket
import threading

import uvicorn
from mcp.server.transport_security import TransportSecuritySettings

from .app import build_server
from .control import Control
from .policy import PolicyStore

_NOT_FOUND = b"Not found"


class SecretGate:
    """Only requests to /mcp/<secret> reach the agent; everything else is a plain 404."""

    def __init__(self, app, get_secret, get_probe=None):
        self.app = app
        self.get_secret = get_secret
        self.get_probe = get_probe

    @staticmethod
    async def _reply(send, status: int, body: bytes, extra=()):
        headers = [(b"content-type", b"text/plain"), (b"content-length", str(len(body)).encode()),
                   (b"cache-control", b"no-store"), *extra]
        await send({"type": "http.response.start", "status": status, "headers": headers})
        await send({"type": "http.response.body", "body": body})

    async def __call__(self, scope, receive, send):
        if scope["type"] == "lifespan":
            return await self.app(scope, receive, send)
        path = scope.get("path", "")
        if self.get_probe and path.startswith("/_proxima/") and hmac.compare_digest(
                path[len("/_proxima/"):].encode(), self.get_probe().encode()):
            return await self._reply(send, 200, b"ok")
        given = path[len("/mcp/"):].split("/", 1)[0] if path.startswith("/mcp/") else ""
        if not given or not hmac.compare_digest(given.encode(), self.get_secret().encode()):
            return await self._reply(send, 404, _NOT_FOUND)
        # No GET event stream: tunnels do not carry long-lived streams.
        if scope.get("method") == "GET":
            return await self._reply(send, 405, b"Method not allowed", [(b"allow", b"POST, DELETE")])
        await self.app(dict(scope, path="/mcp", raw_path=b"/mcp"), receive, send)


def _single_instance(data_dir: str):
    """Locks the data folder (the OS releases it on exit); None if already locked."""
    path = os.path.join(data_dir, "remote", "server.lock")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    handle = open(path, "a+")
    try:
        if os.name == "nt":
            import msvcrt
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return handle
    except OSError:
        handle.close()
        return None


def _data_dir() -> str:
    path = os.environ.get("PROXIMA_DATA_DIR") or os.path.join(os.path.expanduser("~"), ".proxima-agent")
    os.makedirs(path, exist_ok=True)
    return path


def _start_in_workspace() -> None:
    try:
        from ..config import get_workspace_dir
        os.chdir(get_workspace_dir())
    except OSError:
        pass


def _parse(argv):
    p = argparse.ArgumentParser(prog="proxima-agent serve", description="Run the Proxima agent MCP server.")
    p.add_argument("--connected", action="store_true", help="Talk to the Proxima app over stdin/stdout.")
    p.add_argument("--local", action="store_true", help="Serve plain HTTP on 127.0.0.1 only (testing).")
    p.add_argument("--port", type=int, default=8765, help="Port for --local.")
    p.add_argument("--allow-all", action="store_true", help="Without the app, approve every action (testing).")
    p.add_argument("--staging", action="store_true", help="Use the certificate authority's test service.")
    return p.parse_args(argv)


def main(argv=None) -> int:
    args = _parse(argv)
    control = Control(connected=args.connected, auto_decision="allow" if args.allow_all else "deny")
    control.open()
    policy = PolicyStore()
    if args.allow_all and not args.connected:
        policy.update({cid: "always" for cid in policy.snapshot()["categories"]})
    _start_in_workspace()

    server, kit = build_server(policy, control)
    inner = server.streamable_http_app(
        streamable_http_path="/mcp",
        json_response=True,
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
        host="0.0.0.0",
    )
    control.on("policy", lambda m: policy.update(m.get("categories"), m.get("always_risks")))
    control.emit({"type": "hello", "tools": kit.registry})

    manager = None
    if args.local:
        secret = os.environ.get("PROXIMA_AGENT_SECRET") or secrets.token_urlsafe(24)
        gate = SecretGate(inner, lambda: secret)
        config = uvicorn.Config(gate, host="127.0.0.1", port=args.port, log_config=None,
                                log_level="warning", lifespan="on")
        sockets = None
        url = f"http://127.0.0.1:{args.port}/mcp/{secret}"
        control.emit({"type": "status", "state": "ready", "url": url, "local": True})
        if not args.connected:
            print(f"Proxima agent MCP server: {url}", flush=True)
    else:
        from .link.acme import STAGING
        from .link.manager import LinkManager
        instance_lock = _single_instance(_data_dir())
        if instance_lock is None:
            control.emit({"type": "status", "state": "error", "error_code": "already_running",
                          "detail": "another agent server holds the lock"})
            return 3
        manager = LinkManager(_data_dir(), control.emit, STAGING if args.staging else None)
        plain = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        plain.bind(("127.0.0.1", 0))
        plain.listen(128)
        plain.setblocking(False)
        sockets = [plain]
        manager.http_port = plain.getsockname()[1]
        gate = SecretGate(inner, lambda: manager.secret, lambda: manager.probe_token)
        config = uvicorn.Config(gate, log_config=None, log_level="warning", lifespan="on",
                                timeout_keep_alive=30, proxy_headers=False, timeout_graceful_shutdown=10)
        control.on("regenerate", lambda m: manager.regenerate())
        control.on("retry", lambda m: manager.retry_now())
        control.emit({"type": "status", "state": "starting"})
        threading.Thread(target=manager.run_forever, name="proxima-link", daemon=True).start()

    uv = uvicorn.Server(config)
    deleting = threading.Event()

    def stop(_message=None):
        # Pending approvals would otherwise hold up the shutdown.
        control.deny_pending()
        uv.should_exit = True

    def delete(_message=None):
        deleting.set()
        if manager:
            threading.Thread(target=manager.delete, name="proxima-link-delete", daemon=True).start()
        uv.force_exit = True
        stop()

    control.on("shutdown", stop)
    control.on("delete", delete)
    threading.Thread(target=lambda: (control.closed.wait(), stop()), daemon=True).start()

    try:
        asyncio.run(uv.serve(sockets=sockets))
    finally:
        if manager and deleting.is_set():
            manager.delete()
        elif manager:
            manager.close()
        try:
            from .tools.terminal import processes
            processes.stop_all()
            from ..tools.execute import kill_worker
            kill_worker()
        except Exception:
            pass
        control.emit({"type": "status", "state": "deleted" if deleting.is_set() else "stopped"})
    return 0
