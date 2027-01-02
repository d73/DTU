"""Disposable browser fixtures only. No raw socket or request fields leave the process."""

import hashlib
import os
import sys
import time
from functools import cache
from pathlib import Path

NAMES = {
    "/": "home", "/_internal/ready": "mcp-ready", "/startup/status": "status",
    "/startup": "startup", "/api/status": "state", "/mcp": "mcp",
}
API = {
    "ai-usage", "browser-clients", "build", "channel-work-folders", "decision-mail", "deregister",
    "export", "hat", "heartbeat", "history", "import", "inbox",
    "inspector", "jobs", "label", "launcher", "managed", "mention-receipts",
    "messages", "open-path", "platform", "plugins", "quota-pause", "ready",
    "register", "roles", "rules", "schedules", "send", "sessions",
    "settings", "status", "theme-packs", "upload",
}


def endpoint(path):
    path = path.partition("?")[0]
    if path in NAMES:
        return NAMES[path]
    if path.startswith("/static/"):
        return "static"
    if path.startswith("/api/"):
        family = path.split("/", 3)[2]
        return family if family in API else "api"
    return "other"


def fingerprint(service, client):
    # Short-lived join keys for the end snapshot. Never include them in the report.
    return hashlib.blake2s(f"{service}:{client}".encode(), digest_size=12).hexdigest()


@cache
def stream():
    return (Path(os.environ["DTU_CHURN"]) / f"{os.getpid()}.events").open("a", buffering=1, encoding="ascii")


def emit(*values):
    try:
        stream().write(f"{time.monotonic_ns()} " + " ".join(map(str, values)) + "\n")
    except OSError:
        pass  # A missing observer must not break a launch.


def launch(kind):
    if "DTU_CHURN" in os.environ:
        start = time.monotonic_ns()
        emit("launch", kind, start)
        return start
    return None


def request(server, client, path, headers, role):
    if path == "/api/settings/server":
        launch("ps-restart")
    name = endpoint(path)
    if name in ("mcp", "mcp-ready"):
        role = "mcp"
    if path.partition("?")[0] == "/startup/status":
        role = "startup-status"
        if b"x-aichat-startup-reserve" in headers:
            name = "reserve"
    ps = name in ("ready", "status", "reserve") and b"user-agent" not in headers
    emit("request", fingerprint(server, client), role, name, int(ps))


def watch_config(config):
    app = config.loaded_app
    mcp = getattr(config.app, "__name__", "") == "gated_app" or type(config.app).__name__ == "Starlette"
    role = "mcp" if mcp else "web"

    class Protocol(config.http_protocol_class):
        def connection_made(self, transport):
            peer = transport.get_extra_info("peername")
            local = transport.get_extra_info("sockname")
            if peer and local:
                emit("accept", fingerprint(local[1], peer[1]), role)
            return super().connection_made(transport)

    async def observed(scope, receive, send):
        if scope["type"] in ("http", "websocket") and scope.get("client") and scope.get("server"):
            server, client = scope["server"][1], scope["client"][1]
            if scope["type"] == "websocket":
                emit("request", fingerprint(server, client), role, "ws", 0)
            else:
                request(server, client, scope["path"], dict(scope["headers"]), role)
        return await app(scope, receive, send)

    config.http_protocol_class = Protocol
    config.loaded_app = observed


def http_requests():
    from http.server import BaseHTTPRequestHandler

    parse = BaseHTTPRequestHandler.parse_request

    def observed(handler):
        ok = parse(handler)
        if ok and handler.headers is not None:
            headers = {name.lower().encode("ascii", "ignore") for name in handler.headers}
            request(handler.server.server_address[1], handler.client_address[1], handler.path, headers, "web")
        return ok

    BaseHTTPRequestHandler.parse_request = observed


def server():
    http_requests()
    # Defer uvicorn instrumentation until the server imports it normally.
    from importlib.machinery import PathFinder

    class OnImport:
        def find_spec(self, fullname, path, target=None):
            if fullname != "uvicorn":
                return None
            sys.meta_path.remove(self)
            spec = PathFinder.find_spec(fullname, path)
            execute = spec.loader.exec_module

            def install(module):
                execute(module)
                hook(module)

            spec.loader.exec_module = install
            return spec

    def hook(module):
        load = module.Config.load

        def configure(config):
            load(config)
            watch_config(config)

        module.Config.load = configure

    if "uvicorn" in sys.modules:
        hook(sys.modules["uvicorn"])
    else:
        sys.meta_path.insert(0, OnImport())


def controller():
    import http.client

    emit("controller")
    original = http.client.HTTPConnection

    class Connection(original):
        def request(self, method, url, *args, **kwargs):
            frame = sys._getframe(1)
            if url == "/startup/status" and frame.f_code.co_name == "status":
                caller = frame.f_back
                parent = caller
                while parent and parent.f_code.co_name not in ("fresh_start", "reuse"):
                    parent = parent.f_back
                if parent:
                    self.kind = "py-fresh" if parent.f_code.co_name == "fresh_start" else "py-reuse"
                    self.poll = int(caller.f_code.co_name == "fresh_start")
                    self.started = time.monotonic_ns()
                    self.key = "-"
            return super().request(method, url, *args, **kwargs)

        def connect(self):
            super().connect()
            if hasattr(self, "started"):
                self.key = fingerprint(self.port, self.sock.getsockname()[1])

        def close(self):
            if hasattr(self, "started") and sys._getframe(1).f_code.co_name == "status":
                elapsed = time.monotonic_ns() - self.started
                emit("client", self.kind, self.key, self.poll, elapsed)
                del self.started
            return super().close()

    http.client.HTTPConnection = Connection
