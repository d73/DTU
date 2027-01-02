"""Failure-only evidence for the first readiness request after a UI restart."""

import json
import socket
import time
from contextlib import closing
from http.client import HTTPConnection, HTTPException
from urllib.error import HTTPError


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


def _settle_status(port):
    # A single observation, never a substitute for the failed assertion.
    try:
        with closing(HTTPConnection("127.0.0.1", port, timeout=3)) as connection:
            connection.request("GET", "/api/ready")
            with connection.getresponse() as response:
                return response.status
    except (OSError, HTTPException):
        return "unknown"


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
