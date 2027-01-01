"""Bounded, payload-free events from the disposable launcher's startup socket."""

import time
from collections import deque
from pathlib import Path

import win32event


def event_name(port):
    return f"Local\\aiChat-fallback-{port}"


def _record(events, event):
    events.append(f"{time.monotonic():.3f} {event}")
    if event.endswith((" ping", " pong", " send returned")):
        return  # Keep file I/O outside the timed liveness exchange.
    try:
        Path(__file__).with_name("lease.txt").write_text(" | ".join(events), "ascii")
    except OSError:
        pass


def install():
    from aichat.server import startup_page

    class LeaseProbe(startup_page.StartupPage):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self.events = deque(maxlen=24)
            self.sequence = 0

        def mark(self, event):
            _record(self.events, event)

        def wrap(self, app, *, hold):
            wrapped = super().wrap(app, hold=hold)

            async def traced(scope, receive, send):
                if (scope["type"] == "http" and scope.get("path") == startup_page.STATUS
                        and (startup_page.RESERVE_HEADER.lower().encode(), b"1") in scope["headers"]):
                    self.mark("reservation requested")
                if scope["type"] != "websocket" or scope.get("path") != startup_page.CLIENT:
                    return await wrapped(scope, receive, send)
                self.sequence += 1
                number = self.sequence
                challenge = scope["query_string"] == b"fixture-fallback"
                hello = authenticated = challenged = False
                self.mark(f"{number} handshake")

                async def incoming():
                    nonlocal hello, authenticated, challenged
                    if challenge and hello and not authenticated:
                        authenticated = True
                        self.mark(f"{number} authenticated")
                    message = await receive()
                    if message["type"] == "websocket.receive":
                        # The server only requests a second frame after authenticating hello.
                        if authenticated and not challenged and message.get("text") == "fixture-ready":
                            challenged = True
                            self.mark(f"{number} room ready")
                            self.mark(f"{number} fixture ping sent")
                            await send({"type": "websocket.send", "text": "ping:fixture"})
                            return await incoming()
                        self.mark(f"{number} {'pong' if hello else 'hello'}")
                        if challenged and message.get("text") == "pong:fixture":
                            self.mark(f"{number} fixture pong received")
                            event = win32event.OpenEvent(win32event.EVENT_MODIFY_STATE, False, event_name(self.port))
                            try:
                                win32event.SetEvent(event)
                            finally:
                                event.Close()
                        hello = True
                    return message

                async def outgoing(message):
                    event = {"websocket.accept": "open", "websocket.close": "rejected",
                             "websocket.send": "ping"}[message["type"]]
                    self.mark(f"{number} {event}")
                    await send(message)
                    if event == "ping":
                        self.mark(f"{number} send returned")

                try:
                    await wrapped(scope, incoming, outgoing)
                finally:
                    self.mark(f"{number} ended")

            return traced

        async def _probe_clients(self):
            await super()._probe_clients()
            self.mark(f"probe clients={len(self._clients)} silent={len(self._silent)}")

    startup_page.StartupPage = LeaseProbe
