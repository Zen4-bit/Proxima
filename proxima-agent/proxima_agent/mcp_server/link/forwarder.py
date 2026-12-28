"""TLS listener on the public port that forwards to the local agent server."""
import asyncio
import socket
import ssl
import threading
from typing import Optional

# IDLE_SECONDS must exceed the longest tool call (one hour).
MAX_CONNECTIONS = 128
IDLE_SECONDS = 65 * 60


class TlsForwarder:
    def __init__(self, sockets: list[socket.socket], context: ssl.SSLContext, target_port: int):
        self.sockets = sockets
        self.context = context
        self.target_port = target_port
        self.loop: Optional[asyncio.AbstractEventLoop] = None
        self._servers: list[asyncio.base_events.Server] = []
        self._ready = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._active = 0

    def alive(self) -> bool:
        return bool(self._servers) and self._thread is not None and self._thread.is_alive() \
            and self.loop is not None and self.loop.is_running()

    async def _pipe(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            while True:
                try:
                    data = await asyncio.wait_for(reader.read(65536), IDLE_SECONDS)
                except asyncio.TimeoutError:
                    break
                if not data:
                    break
                writer.write(data)
                await writer.drain()
        except (OSError, ConnectionError, asyncio.IncompleteReadError, ssl.SSLError):
            pass
        finally:
            try:
                writer.close()
            except (OSError, RuntimeError):
                pass

    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        if self._active >= MAX_CONNECTIONS:
            writer.close()
            return
        self._active += 1
        try:
            try:
                up_reader, up_writer = await asyncio.wait_for(
                    asyncio.open_connection("127.0.0.1", self.target_port), 10)
            except (OSError, asyncio.TimeoutError):
                writer.close()
                return
            await asyncio.gather(self._pipe(reader, up_writer), self._pipe(up_reader, writer))
        finally:
            self._active -= 1

    async def _main(self) -> None:
        for sock in self.sockets:
            self._servers.append(await asyncio.start_server(
                self._handle, sock=sock, ssl=self.context, ssl_handshake_timeout=15))
        self._ready.set()

    def _run(self) -> None:
        loop = asyncio.new_event_loop()
        self.loop = loop
        loop.set_exception_handler(lambda _loop, _ctx: None)
        try:
            loop.run_until_complete(self._main())
        except OSError:
            self._ready.set()
            return
        loop.run_forever()
        for server in self._servers:
            server.close()
        tasks = asyncio.all_tasks(loop)
        for task in tasks:
            task.cancel()
        if tasks:
            loop.run_until_complete(asyncio.gather(*tasks, return_exceptions=True))
        loop.close()

    def start(self) -> bool:
        self._thread = threading.Thread(target=self._run, name="proxima-direct", daemon=True)
        self._thread.start()
        self._ready.wait(10)
        return bool(self._servers)

    def close(self) -> None:
        if self.loop and self.loop.is_running():
            self.loop.call_soon_threadsafe(self.loop.stop)
        if self._thread and self._thread is not threading.current_thread():
            self._thread.join(5)
        for sock in self.sockets:
            try:
                sock.close()
            except OSError:
                pass
