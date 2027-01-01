"""The fallback socket can authenticate while the room is still loading."""
import sys
import time
import unittest
from unittest.mock import AsyncMock, patch


@unittest.skipUnless(sys.platform == "win32", "Windows startup fixture")
class FallbackProbeTests(unittest.IsolatedAsyncioTestCase):
    async def test_challenge_requires_rendered_room_on_authenticated_socket(self):
        from aichat.server import startup_page
        from browser._support import lease_probe

        with patch.object(startup_page, "StartupPage", startup_page.StartupPage):
            lease_probe.install()
            server = startup_page.StartupPage(1234, None)
        server.ready = lambda: True
        server._tab_key = "fixture"
        server._awaiting_client = time.monotonic() + 5
        scope = {
            "type": "websocket", "path": startup_page.CLIENT, "query_string": b"fixture-fallback",
            "client": ("127.0.0.1", 1235),
            "headers": [(b"origin", server.origin.encode()), (b"host", server.host.encode())],
        }
        send = AsyncMock()
        messages = iter(["fixture", "fixture-ready"])

        async def receive():
            if not send.await_count:
                return {"type": "websocket.connect"}
            text = next(messages, None)
            if text is None:
                return {"type": "websocket.disconnect", "code": 1000}
            if text == "fixture-ready":
                self.assertEqual(send.await_count, 1, "ping before room readiness")
            return {"type": "websocket.receive", "text": text}

        with patch.object(server, "mark"):
            await server.wrap(None, hold=False)(scope, receive, send)
        self.assertEqual(send.await_count, 2)
        send.assert_awaited_with({"type": "websocket.send", "text": "ping:fixture"})
