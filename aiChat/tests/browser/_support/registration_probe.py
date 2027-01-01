"""On a fixture timeout, sample the web loop from outside that loop."""

import asyncio
import os
import sys
import time
from pathlib import Path
from threading import Event, Lock, Thread, get_ident


class RegistrationProbe:
    runner = __file__

    def __init__(self):
        self.process = None
        self.lock = Lock()
        self.received = Event()
        self.snapshot = "web loop snapshot unavailable"

    def observe(self, line):
        if line.startswith("PROBE web loop "):
            self.snapshot = line.strip()
            self.received.set()

    def capture(self):
        # Either the heartbeat worker or the foreground request can fail first.
        with self.lock:
            process, self.process = self.process, None
            if process is not None:
                try:
                    process.stdin.write("s")
                    process.stdin.flush()
                except (OSError, ValueError):
                    self.received.set()

    def report(self, process, error):
        self.capture()
        self.received.wait(1)
        error.add_note(self.snapshot)


def watch_loop():
    loop = asyncio.get_running_loop()
    ident = get_ident()
    due = time.monotonic() + 0.05
    peak = 0.0

    def tick():
        nonlocal due, peak
        now = time.monotonic()
        peak = max(peak, now - due)
        due = now + 0.05
        loop.call_later(0.05, tick)

    def sample():
        if os.read(0, 1) != b"s":
            return
        lag = max(0, time.monotonic() - due)
        frame = sys._current_frames().get(ident)
        stack = []
        while frame and len(stack) < 32:
            code = frame.f_code
            stack.append(f"{Path(code.co_filename).name}:{frame.f_lineno}:{code.co_name}")
            frame = frame.f_back
        print(f"PROBE web loop lag={lag*1000:.0f}ms peak={max(peak, lag)*1000:.0f}ms",
              " <- ".join(stack), flush=True)

    loop.call_later(0.05, tick)
    Thread(target=sample, daemon=True).start()


if __name__ == "__main__":
    import usage

    directory = Path(sys.argv.pop(1))
    sys.argv.pop(0)
    root = Path(sys.argv[0]).parents[1]
    usage.install(root, directory)
    sys.path.insert(0, str(root))
    from aichat.server.run import cli
    from aichat.server.security import SecurityMiddleware

    original = SecurityMiddleware.dispatch

    async def first_request(self, request, call_next):
        # The fixture readiness GET runs on the web loop, distinct from MCP.
        if not getattr(self, "_watching", False):
            self._watching = True
            watch_loop()
        return await original(self, request, call_next)

    SecurityMiddleware.dispatch = first_request
    cli()
