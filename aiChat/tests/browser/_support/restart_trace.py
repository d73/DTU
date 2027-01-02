"""Failure-only evidence for readiness requests around a UI restart."""

import json
import socket
import time
from contextlib import closing
from http.client import HTTPConnection, HTTPException
from urllib.error import HTTPError, URLError

from . import navigation


def initial_ready_request(fixture, loaded_ns, port, path, *, host):
    requested_ns = time.monotonic_ns()
    try:
        return fixture.request(port, path, host=host)
    except (TimeoutError, URLError) as error:
        if isinstance(error, URLError) and not isinstance(error.reason, TimeoutError):
            raise
        web_tcp = _accepts_tcp(port)
        mcp_tcp = _accepts_tcp(fixture.mcp)
        settle_ms = round((time.monotonic_ns() - requested_ns) / 1_000_000)
        settle = _settle_status(port, include_pending=True)
        elapsed = round((requested_ns - loaded_ns) / 1_000_000)
        error.add_note(
            f"page_load_to_request_ms={elapsed} web_tcp={web_tcp} mcp_tcp={mcp_tcp} "
            f"settle_request_ms={settle_ms} settle_status={settle} {navigation.snapshot(counts_only=True)}"
        )
        raise


class RestartTrace:
    def __init__(self, page):
        self.opened_ms = None
        page.on("framenavigated", self._navigation)
        page.on("console", self._console)

    def _navigation(self, frame):
        if frame.parent_frame is None:
            self.opened_ms = None

    def _console(self, message):
        # socket.js logs this in the active chat socket's onopen handler.
        if message.text == "WebSocket connected":
            self.opened_ms = getattr(message, "timestamp", None)

    def prove_running(self, fixture):
        requested_ms = time.time_ns() / 1_000_000
        try:
            fixture.prove_running(fixture.old)
        except HTTPError as error:
            if error.code == 503:
                accepted = _accepts_tcp(fixture.mcp)
                settle_ms = round(time.time_ns() / 1_000_000 - requested_ms)
                status = _settle_status(fixture.old)
                elapsed = "unknown" if self.opened_ms is None else round(requested_ms - self.opened_ms)
                with error:
                    reason = _reason(error)
                error.add_note(
                    f"ws_open_to_request_ms={elapsed} mcp_tcp={accepted} {reason} "
                    f"settle_status={status} settle_request_ms={settle_ms}"
                )
            raise


def _accepts_tcp(port):
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.5):
            return True
    except OSError:
        return False


def loopback_http(port):
    return closing(HTTPConnection("127.0.0.1", port, timeout=3))


def _settle_status(port, *, include_pending=False):
    # A single observation, never a substitute for the failed assertion.
    try:
        with loopback_http(port) as connection:
            connection.request("GET", "/api/ready")
            with connection.getresponse() as response:
                status = response.status
                if include_pending and status == 503:
                    return f"503 {_reason(response)}"
    except (OSError, HTTPException):
        status = "unknown"
    return f"{status} pending=n/a" if include_pending else status


def _reason(error):
    try:
        payload = json.loads(error.read(4096))
    except (OSError, HTTPException, ValueError, RecursionError):
        return "payload_valid=False"
    if not isinstance(payload, dict):
        return "payload_valid=False"
    ready = payload.get("ready")
    pending = payload.get("pending")
    if pending not in ("registration", "mcp_http", "job_waits"):
        pending = "unknown"
    return f"ready={ready if isinstance(ready, bool) else 'unknown'} pending={pending}"
