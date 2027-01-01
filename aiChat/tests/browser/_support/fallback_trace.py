"""Timestamp the tagged fallback socket without recording payloads or URLs."""

import time
from collections import deque

from playwright.sync_api import Error


class FallbackTrace:
    def __init__(self, page):
        self.page = page
        self.events = deque(maxlen=32)
        self.socket = None
        self.offset = None
        self.wall_offset = time.time() - time.monotonic()
        self.cdp = page.context.new_cdp_session(page)
        self.cdp.on("Network.webSocketCreated", self.created)
        self.cdp.on("Network.webSocketWillSendHandshakeRequest", self.handshake)
        self.cdp.on("Network.webSocketFrameReceived", lambda e: self.frame(e, "ping"))
        self.cdp.on("Network.webSocketFrameSent", lambda e: self.frame(e, "pong"))
        self.cdp.send("Network.enable")

    def mark(self, label):
        self.events.append((time.monotonic(), label))

    def created(self, event):
        if event["url"].endswith("/startup/client?fixture-fallback"):
            self.socket = event["requestId"]
            self.offset = None
            self.mark("socket callback")

    def handshake(self, event):
        if event["requestId"] == self.socket:
            # Convert CDP monotonic seconds via its own wall-clock anchor.
            self.offset = event["wallTime"] - event["timestamp"] - self.wall_offset

    def frame(self, event, kind):
        if event["requestId"] != self.socket or self.offset is None:
            return
        data = event["response"]["payloadData"]
        if data.startswith(kind + ":"):
            phase = "fixture" if data == kind + ":fixture" else "regular"
            self.events.append((event["timestamp"] + self.offset, f"CDP {phase} {kind}"))
            self.mark(f"{kind} callback")

    def snapshot(self):
        # Pump queued CDP notifications only after the status result is known.
        try:
            for stamp, label in self.page.evaluate("window.fallbackTiming || []"):
                self.events.append((stamp / 1000 - self.wall_offset, label))
        except Error:
            self.mark("page trace unavailable")
        return " | ".join(f"{stamp:.4f} {label}" for stamp, label in sorted(self.events))
