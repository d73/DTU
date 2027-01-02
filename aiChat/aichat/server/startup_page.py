"""The verified Windows launcher's loopback-only startup surface."""

import json
import os
import re
import secrets
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PAGE = "/startup"
STATUS = "/startup/status"
CLIENT = "/startup/client"
TAB_HEADER = "X-AiChat-Startup-Tab"
RESERVE_HEADER = "X-AiChat-Startup-Reserve"
RESERVE_KEY_HEADER = "X-AiChat-Startup-Reserve-Key"
ROOM_RECONNECT_GRACE = 3.0
TAB_PROBE_TIMEOUT = 0.15
PAGE_HEADERS = {
    "Cache-Control": "no-store",
    "X-Content-Type-Options": "nosniff",
    "Content-Security-Policy": (
        "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
        "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'"
    ),
}
ROOM_CLIENT_SCRIPT = '<script src="/static/startup-page.js?v=2"></script>'


class StartupPage:
    def __init__(self, port, template):
        self.port = port
        self.origin = f"http://127.0.0.1:{port}"
        self.host = f"127.0.0.1:{port}"
        self.generation = secrets.token_hex(24)
        self.template = template
        self.failure = None
        self.ready = lambda: False
        self._http = self._thread = None
        self._awaiting_client = 0.0
        self._reserved_until = 0.0
        self._reconnect_until = 0.0
        self._tab_key = self._reserve_key = None
        self._clients = set()
        # Probe state and silent membership are confined to the ASGI loop.
        self._silent = set()
        self._probe = self._challenge = self._pong = None
        self._lock = threading.Lock()
        self._failure_seen = threading.Event()

    def _valid(self, client, host, origin):
        return client == "127.0.0.1" and host == self.host and origin in (None, self.origin)

    def _reserve(self, now, key):
        # Called under the lease lock. A retry never extends the original window.
        if not key or not re.fullmatch(r"[0-9a-fA-F]{48}", key):
            key = None
        if now >= self._reserved_until:
            self._tab_key = secrets.token_hex(24)
            self._reserve_key = key
            self._reserved_until = now + 5
            return self._tab_key
        if key and self._reserve_key and secrets.compare_digest(key, self._reserve_key):
            return self._tab_key
        return None

    def _response(self, path, tab, reserve=False, reserve_key=None):
        if path == PAGE:
            html = self.template.read_text("utf-8").replace("__STARTUP_GENERATION__", self.generation)
            return 200, "text/html; charset=utf-8", html.encode("utf-8"), False
        if path == STATUS:
            now = time.monotonic()
            reservation = None
            with self._lock:
                accepted_tab = self._accepts_tab(tab, now)
                connected = bool(self._clients - self._silent)
                if accepted_tab and not connected:
                    # Keep the reservation across the same tab's navigation to the room.
                    self._awaiting_client = now + 8
                reconnecting = not connected and now < self._reconnect_until
                active = connected or now < self._awaiting_client or reconnecting
                if reserve and not active:
                    reservation = self._reserve(now, reserve_key)
            failure = self.failure
            status = {
                "service": "aichat", "pid": os.getpid(), "generation": self.generation,
                "tab": active, "reconnecting": reconnecting,
                "state": "failed" if failure is not None else "ready" if self.ready() else "starting",
            }
            if reservation is not None:
                status["reservation"] = reservation
            if failure is not None:
                status["reason"] = failure
            # Only delivery of this exact failed response can release fail().
            acknowledge = accepted_tab and failure is not None
            return 200, "application/json", json.dumps(status).encode("utf-8"), acknowledge
        return 404, "text/plain", b"Not found", False

    def _accepts_tab(self, key, now):
        return bool(
            key and key.isascii() and self._tab_key and secrets.compare_digest(key, self._tab_key) and
            (self._clients or now < max(self._awaiting_client, self._reserved_until, self._reconnect_until))
        )

    @staticmethod
    def _is_reservation(headers):
        return headers.get(RESERVE_HEADER) == "1" and not headers.get("Origin") and not headers.get("Sec-Fetch-Site")

    def bind(self):
        startup = self

        class Handler(BaseHTTPRequestHandler):
            timeout = 2

            def do_GET(self):
                if not startup._valid(self.client_address[0], self.headers.get("Host"), self.headers.get("Origin")):
                    self._send(403, "text/plain", b"Forbidden")
                    return
                self._send(*startup._response(
                    self.path, self.headers.get(TAB_HEADER), startup._is_reservation(self.headers),
                    self.headers.get(RESERVE_KEY_HEADER),
                ))

            def _send(self, status, content_type, body, acknowledge=False):
                self.send_response(status)
                for name, value in PAGE_HEADERS.items():
                    self.send_header(name, value)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                if acknowledge:
                    self.wfile.flush()
                    startup._failure_seen.set()

            def log_message(self, format, *args):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", self.port), Handler, bind_and_activate=False)
        try:
            server.allow_reuse_address = False
            exclusive = getattr(socket, "SO_EXCLUSIVEADDRUSE", None)
            if exclusive is not None:
                server.socket.setsockopt(socket.SOL_SOCKET, exclusive, 1)
            server.server_bind()
            server.server_activate()
        except OSError:
            server.server_close()
            raise
        self._http = server
        self._thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.025}, daemon=True)
        self._thread.start()

    def detach(self):
        """Stop the startup accept loop and hand its still-bound socket to the room."""
        if self._http is None or self._thread is None:
            raise RuntimeError("Startup listener is not bound")
        self._http.shutdown()
        self._thread.join()
        self._thread = None
        return self._http.socket

    def fail(self):
        self.failure = "startup"
        if self._thread is not None:
            self._failure_seen.wait(5)

    def close(self):
        if self._thread is not None:
            self.detach()
        if self._http is not None:
            self._http.server_close()

    async def _probe_clients(self):
        import asyncio

        from starlette.websockets import WebSocketDisconnect

        clients = self._clients.copy()
        if not clients:
            return
        nonce = secrets.token_hex(12)
        self._challenge = "pong:" + nonce
        self._pong = asyncio.Event()

        async def ping(client):
            try:
                await client.send_text("ping:" + nonce)
            except (WebSocketDisconnect, OSError, RuntimeError):
                # The transport can close before the receive loop observes it.
                pass

        try:
            async with asyncio.timeout(TAB_PROBE_TIMEOUT):
                async with asyncio.TaskGroup() as group:
                    sends = [group.create_task(ping(client)) for client in clients]
                    await self._pong.wait()
                    for task in sends:
                        task.cancel()
        except TimeoutError:
            # Keep probing slow tabs on subsequent reads. A delayed disconnect
            # must not start a new grace period after the lease was released.
            self._silent.update(clients & self._clients)
        finally:
            self._challenge = self._pong = None

    async def _check_clients(self):
        import asyncio

        # All socket I/O runs on the ASGI loop, after the startup HTTP thread
        # has detached. Never hold the lease lock while awaiting a browser.
        if self._clients:
            if self._probe is None or self._probe.done():
                self._probe = asyncio.create_task(self._probe_clients())
            await asyncio.shield(self._probe)

    def wrap(self, app, *, hold):
        import asyncio

        from starlette.requests import Request
        from starlette.responses import Response
        from starlette.websockets import WebSocket

        async def startup_app(scope, receive, send):
            kind, path = scope["type"], scope.get("path")
            if kind == "websocket" and (path == CLIENT or hold and not self.ready()):
                websocket = WebSocket(scope, receive, send)
                if (path != CLIENT or not self.ready() or not websocket.client
                        or websocket.headers.get("origin") != self.origin
                        or not self._valid(
                            websocket.client.host, websocket.headers.get("host"), websocket.headers.get("origin"),
                        )):
                    await websocket.close(code=1008)
                    return
                await websocket.accept()
                try:
                    async with asyncio.timeout(2):
                        hello = await websocket.receive()
                except TimeoutError:
                    await websocket.close(code=1008)
                    return
                if hello["type"] != "websocket.receive":
                    return
                with self._lock:
                    accepted = self._accepts_tab(hello.get("text"), time.monotonic())
                    if accepted:
                        self._clients.add(websocket)
                        self._awaiting_client = self._reserved_until = self._reconnect_until = 0.0
                if not accepted:
                    await websocket.close(code=1008)
                    return
                try:
                    while (message := await websocket.receive())["type"] != "websocket.disconnect":
                        if self._pong is not None and message.get("text") == self._challenge:
                            self._silent.discard(websocket)
                            self._pong.set()
                finally:
                    with self._lock:
                        self._clients.remove(websocket)
                        silent = websocket in self._silent
                        self._silent.discard(websocket)
                        if not silent and not (self._clients - self._silent):
                            # pagehide also fires on reload. Let the same tab reclaim
                            # its lease briefly before treating the tab as closed.
                            self._reconnect_until = time.monotonic() + ROOM_RECONNECT_GRACE
                return
            if kind == "http" and (path in (PAGE, STATUS) or hold and not self.ready()):
                acknowledge = False
                request = Request(scope, receive)
                if not request.client or not self._valid(
                    request.client.host, request.headers.get("host"), request.headers.get("origin"),
                ):
                    response = Response("Forbidden", 403)
                elif request.method != "GET" or request.url.query:
                    response = Response("Not found", 404)
                else:
                    if path == STATUS:
                        await self._check_clients()
                    status, content_type, body, acknowledge = self._response(
                        path, request.headers.get(TAB_HEADER), self._is_reservation(request.headers),
                        request.headers.get(RESERVE_KEY_HEADER),
                    )
                    response = Response(body, status, PAGE_HEADERS | {"Content-Type": content_type})
                await response(scope, receive, send)
                if acknowledge:
                    self._failure_seen.set()
                return
            await app(scope, receive, send)

        return startup_app
