"""Bounded observations for a timed-out unconfirmed restart."""

import json
import time
from collections import Counter

from .navigation import measure

# Never include arbitrary strings from the wire in a test failure.
_FRAME_TYPES = {
    "restart_countdown", "mention_receipts", "log_status", "settings", "history", "history_complete",
    "history_earlier", "message_update", "message", "agent_renamed", "agents", "base_colors", "todos",
    "todo_update", "status", "typing", "agent_colors_saved", "decision_mail", "delete", "rules", "decisions",
    "rule", "decision", "hats", "schedules", "schedule", "pending_instance", "channel_renamed", "edit", "clear",
    "reload", "jobs", "channels",
}


def _listening_ports():
    import psutil

    return {row.laddr.port for row in psutil.net_connections(kind="tcp4")
            if row.status == psutil.CONN_LISTEN and row.laddr.ip in ("127.0.0.1", "0.0.0.0")}


def _alive(pid):
    import psutil

    return psutil.pid_exists(pid)


def _children():
    import psutil

    names = Counter()
    for child in psutil.Process().children(recursive=True):
        try:
            if child.is_running():
                names[child.name()] += 1
        except psutil.NoSuchProcess:
            continue
        except psutil.AccessDenied:
            names["unavailable"] += 1
    return dict(names)


def _lock_available(log):
    try:
        with (log.parent / "server-control.lock").open("rb"):
            return True
    except (PermissionError, FileNotFoundError):
        return False


class StopTrace:
    def __init__(self, page):
        self.started = None
        self.frames = Counter()
        self.sockets = 0
        # Subscribe before navigation so the original socket is also covered.
        page.on("websocket", self._socket)

    def _socket(self, socket):
        if self.started is not None:
            self.sockets += 1
        socket.on("framereceived", self._frame)

    def _frame(self, frame):
        if self.started is None:
            return
        try:
            event = json.loads(frame)
            name = event.get("type") if isinstance(event, dict) else None
            self.frames[name if name in _FRAME_TYPES else "other"] += 1
        except (ValueError, TypeError, RecursionError):
            self.frames["other"] += 1

    def click(self, get_pid):
        self.pid = measure(get_pid)
        self.started = time.monotonic()

    def wait(self, page, predicate, log, web, mcp):
        from playwright.sync_api import TimeoutError as PlaywrightTimeout

        before = self.sockets
        try:
            page.wait_for_event("websocket", predicate=predicate)
        except PlaywrightTimeout as error:
            self.report(error, before, log, web, mcp)
            raise

    def report(self, error, before, log, web, mcp):
        elapsed = round((time.monotonic() - self.started) * 1000)
        alive = measure(lambda: _alive(self.pid))
        unlocked = measure(lambda: _lock_available(log))
        failed = measure(lambda: "SettingsReadError" in log.read_text("utf-8", errors="replace"))
        ports = measure(_listening_ports)
        web_listen = web in ports if isinstance(ports, set) else "unavailable"
        mcp_listen = mcp in ports if isinstance(ports, set) else "unavailable"
        error.add_note(
            f"click_to_timeout_ms={elapsed} sockets_before_wait={before} "
            f"sockets_during_wait={self.sockets - before} frames={dict(self.frames)} "
            f"old_pid_alive={alive} web_listen={web_listen} "
            f"mcp_listen={mcp_listen} "
            f"lock_available={unlocked} settings_read_error={failed} children={measure(_children)}"
        )
