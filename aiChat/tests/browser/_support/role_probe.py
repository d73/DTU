"""Bounded diagnostics for the disposable role-mentions server and browser."""

import json
import os
import re
import sys
import time
from collections import deque
from contextlib import suppress
from pathlib import Path
from threading import Condition, Event, Thread


def role_label(role):
    return role if role in ("", "QA", "Reviewer", "fischer") else "other"


class RoleProbe:
    def __init__(self, page):
        self.page = page
        self.events = deque(maxlen=16)
        self.started = time.monotonic()
        self.traceback = (0, None)
        self.received = "unknown"
        self.stack = Event()
        self.completed = deque(maxlen=16)
        self.changed = Condition()
        page.on("websocket", self.socket)

    def mark(self, stage):
        self.events.append(f"{time.monotonic() - self.started:.3f} {stage}")

    def socket(self, socket):
        self.mark("socket open")
        socket.on("close", lambda _: self.mark("socket close"))
        socket.on("framereceived", self.frame)

    def frame(self, frame):
        try:
            event = json.loads(frame)
        except (ValueError, TypeError):
            return
        if isinstance(event, dict) and event.get("type") == "status":
            role = event.get("data", {}).get("rev-a", {}).get("role")
            self.received = role_label(role)
            self.mark("status frame")

    def wait_for_dispatch(self, message_id, deadline):
        with self.changed:
            return self.changed.wait_for(lambda: message_id in self.completed, deadline - time.monotonic())

    def status_failure(self, error, url, headers, timing):
        if timing is None:
            return
        try:
            error.add_note(self._status_note(url, headers, timing))
        except Exception as exc:  # noqa: BLE001 - diagnostics must never mask the failed GET.
            with suppress(Exception):
                error.add_note(f"probe_error={type(exc).__name__}")

    def _status_note(self, url, headers, timing):
        echoed, requested = timing
        failed = time.monotonic()
        # This module also runs as the fixture server's standalone entry point.
        from urllib.parse import urlsplit

        from . import navigation

        port = urlsplit(url).port
        alive = navigation.measure(lambda: self.process.poll() is None)
        listening = navigation.measure(lambda: _listening(port))
        trace_time, kind = self.traceback
        traced = echoed <= trace_time
        delay = round((time.monotonic() - failed) * 1000)
        status = navigation.measure(lambda: _status_code(port, headers))
        totals = navigation.measure(lambda: navigation.snapshot(counts_only=True))
        return (
            f"server_alive={alive} listening={listening} echo_to_get_ms={round((requested - echoed) * 1000)} "
            f"followup_ms={delay} followup_status={status} traceback={traced} "
            f"exception={kind if traced else None} {totals}"
        )

    def observe(self, line):
        if line.strip() == "Traceback (most recent call last):":
            self.traceback = (time.monotonic(), None)
        elif self.traceback[0] and not self.traceback[1]:
            match = re.fullmatch(r"(?:[a-zA-Z_]\w*\.)*([A-Z]\w{0,72}(?:Error|Exception|Exit|Interrupt))",
                                 line.partition(":")[0].rstrip())
            if match:
                self.traceback = (self.traceback[0], match[1])
        if match := re.fullmatch(r"PROBE dispatched ([0-9]+)", line.strip()):
            with self.changed:
                self.completed.append(match[1])
                self.mark("dispatch completed")
                self.changed.notify_all()
        if line.strip() in ("PROBE status entered", "PROBE status completed"):
            self.mark(line.strip())
        elif re.fullmatch(r"PROBE stack [a-zA-Z0-9_<>|,]{1,1200}", line.strip()):
            self.mark(line.strip())
            self.stack.set()

    def report(self, process, error):
        code = process.poll()
        if code is None:
            try:
                process.stdin.write("stack\n")
                process.stdin.flush()
                self.stack.wait(1)
            except OSError:
                pass
        from playwright.sync_api import Error as PlaywrightError

        try:
            applied = role_label(self.page.locator("body").evaluate("() => _agentRoles['rev-a']", timeout=500))
        except PlaywrightError:
            applied = "unavailable"
        error.add_note(f"server exit={code} rev-a received={self.received!r} applied={applied!r} "
                       f"events={list(self.events)}")


def _listening(port):
    import psutil

    return any(
        sock.status == psutil.CONN_LISTEN and sock.laddr.port == port
        and sock.laddr.ip in ("127.0.0.1", "0.0.0.0")
        for sock in psutil.net_connections(kind="tcp4")
    )


def _status_code(port, headers):
    from .restart_trace import loopback_http

    with loopback_http(port) as connection:
        connection.request("GET", "/api/status", headers=headers)
        with connection.getresponse() as response:
            return response.status


def stack_on_request():
    if os.read(0, 1):
        stacks = []
        for frame in sys._current_frames().values():
            names = []
            while frame and len(names) < 10:
                names.append(frame.f_code.co_name)
                frame = frame.f_back
            stacks.append(",".join(names))
        print("PROBE stack", re.sub(r"[^a-zA-Z0-9_<>|,]", "_", "|".join(stacks))[:1200], flush=True)


def run():
    # Only the fixture copy is installed as scripts/run.py.
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from aichat.server.message_dispatch import MessageDispatcher
    from aichat.server.run import cli
    from aichat.server.web_routes.runtime import RuntimeHandlers

    original_dispatch = MessageDispatcher.dispatch

    async def dispatch(self, msg):
        await original_dispatch(self, msg)
        if msg.get("sender_kind") == "human":
            print("PROBE dispatched", msg["id"], flush=True)

    MessageDispatcher.dispatch = dispatch
    original_status = RuntimeHandlers.get_status

    watcher = Thread(target=stack_on_request, daemon=True)

    async def status(self):
        if watcher.ident is None:
            watcher.start()
        print("PROBE status entered", flush=True)
        result = await original_status(self)
        print("PROBE status completed", flush=True)
        return result

    RuntimeHandlers.get_status = status
    cli()


if __name__ == "__main__":
    run()
