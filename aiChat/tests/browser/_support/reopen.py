"""Capture close-to-reopen timing without watching the controller on successful starts."""

from datetime import UTC, datetime
from time import monotonic, time

from _support.navigation import measure
from _support.windows import win32process


def utc(seconds):
    return datetime.fromtimestamp(seconds, UTC).isoformat(timespec="milliseconds")


def exit_time(process):
    # InteractiveLaunch exposes the shell handle. Popen retains its Windows handle
    # after exit, so no observer thread or PID lookup is required.
    handle = process.process if hasattr(process, "process") else process._handle
    return win32process.GetProcessTimes(int(handle))["ExitTime"].timestamp()


class ReopenTrace:
    def __init__(self, activations):
        self.activations = activations
        self.before = measure(self.mtime)
        self.closed = None
        self.close_wall = None

    def mtime(self):
        return self.activations.stat().st_mtime_ns

    def on_close(self, _page):
        self.closed = monotonic()
        self.close_wall = time()

    def activation_delay(self):
        current = self.mtime()
        if self.before == "unavailable":
            return "unavailable"
        if current == self.before:
            return "missing"
        return round((current / 1e9 - self.close_wall) * 1000)

    def timing(self, control_start, process, code):
        timeout = monotonic()
        wall = time()
        report = f"timeout_utc={utc(wall)}"
        if self.closed is None:
            return report + " close_utc=missing"
        delay = "pending" if code is None else measure(
            lambda: round((exit_time(process) - self.close_wall) * 1000)
        )
        return (f"{report} close_utc={utc(self.close_wall)} "
                f"close_age_ms={round((timeout - self.closed) * 1000)} "
                f"close_to_control_ms={round((control_start - self.closed) * 1000)} "
                f"close_to_activation_mtime_ms={measure(self.activation_delay)} "
                f"close_to_exit_ms={delay}")
