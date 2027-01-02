import asyncio
import json
import os
import sys
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from aichat.server.startup_page import (
    CLIENT,
    RESERVE_HEADER,
    STATUS,
    TAB_HEADER,
    StartupPage,
)


class StartupLiveness(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.page = StartupPage(12345, None)
        self.page.ready = lambda: True
        self.app = self.page.wrap(None, hold=False)
        self.address = {"client": ("127.0.0.1", 1234), "headers": [
            (b"host", self.page.host.encode()), (b"origin", self.page.origin.encode()),
        ]}
        self.key = (await self.status(reserve=True))["reservation"]
        self.incoming, self.outgoing = await self.connect()

    async def connect(self):
        incoming, outgoing = asyncio.Queue(), asyncio.Queue()
        incoming.put_nowait({"type": "websocket.connect"})
        incoming.put_nowait({"type": "websocket.receive", "text": self.key})
        task = asyncio.create_task(self.app(
            dict(self.address, type="websocket", path=CLIENT), incoming.get, outgoing.put,
        ))
        self.addAsyncCleanup(self.disconnect, incoming, task)
        self.assertEqual((await asyncio.wait_for(outgoing.get(), 1))["type"], "websocket.accept")
        return incoming, outgoing

    async def disconnect(self, incoming, task):
        await incoming.put({"type": "websocket.disconnect", "code": 1000})
        await asyncio.wait_for(task, 1)

    async def status(self, *, reserve=False):
        scope = dict(self.address, type="http", method="GET", path=STATUS, query_string=b"")
        if reserve:
            scope["headers"] = [(b"host", self.page.host.encode()), (RESERVE_HEADER.lower().encode(), b"1")]
        response = asyncio.Queue()
        await asyncio.wait_for(self.app(scope, None, response.put), 1)
        self.assertEqual(response.get_nowait()["status"], 200)
        return json.loads(response.get_nowait()["body"])

    async def test_failed_send_does_not_acknowledge(self):
        self.page.fail()
        self.assertEqual((await self.status())["state"], "failed")
        self.assertFalse(self.page._failure_seen.is_set())
        self.address["headers"].append((TAB_HEADER.lower().encode(), self.key.encode()))
        scope = dict(self.address, type="http", method="GET", path=STATUS, query_string=b"")

        async def broken_send(message):
            if message["type"] == "http.response.body":
                raise BrokenPipeError

        with self.assertRaises(BrokenPipeError):
            await self.app(scope, None, broken_send)
        self.assertFalse(self.page._failure_seen.is_set())
        self.assertEqual((await self.status())["state"], "failed")
        self.assertTrue(self.page._failure_seen.is_set())

    def test_no_poll_shutdown_is_bounded(self):
        page = StartupPage(0, None)
        page.bind()
        start = time.monotonic()
        try:
            page.fail()
        finally:
            page.close()
        self.assertFalse(page._failure_seen.is_set())
        self.assertLess(time.monotonic() - start, 6)

    @unittest.skipUnless(sys.platform == "win32", "Windows launcher")
    async def test_closed_tab_reopens_before_disconnect_delivery(self):
        from aichat.server import windows_start

        # Withhold disconnect until cleanup. The closed tab can no longer answer.
        loop = asyncio.get_running_loop()

        def status(_port, *, reserve=None, timeout=0.35):
            return asyncio.run_coroutine_threadsafe(self.status(reserve=reserve), loop).result(timeout=2)

        with patch.object(windows_start, "status", status), patch.object(windows_start, "recheck", return_value=True), \
                patch.object(os, "startfile") as activate:
            await asyncio.to_thread(
                windows_start.use_tab, self.page.port, SimpleNamespace(pid=os.getpid()), await self.status(),
                loopback_only=True,
            )
        self.assertEqual(activate.call_count, 1)
        self.assertTrue(activate.call_args.args[0].startswith(self.page.origin + "/startup#"))
        self.assertFalse(activate.call_args.args[0].endswith(self.key))

    async def test_shared_probe_survives_cancel_and_one_silent_client(self):
        other, replies = await self.connect()
        first = asyncio.create_task(self.status())
        second = asyncio.create_task(self.status(reserve=True))
        ping = (await asyncio.wait_for(replies.get(), 1))["text"]
        self.assertEqual(self.outgoing.get_nowait()["text"], ping)
        first.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await first
        await other.put({"type": "websocket.receive", "text": ping.replace("ping:", "pong:")})
        result = await second
        self.assertTrue(result["tab"])
        self.assertNotIn("reservation", result)
        self.assertTrue(replies.empty())

    async def test_late_pong_ignored_and_slow_tab_can_recover(self):
        self.assertFalse((await self.status())["tab"])
        stale = self.outgoing.get_nowait()["text"].replace("ping:", "pong:")
        pending = asyncio.create_task(self.status())
        await asyncio.wait_for(self.outgoing.get(), 1)
        await self.incoming.put({"type": "websocket.receive", "text": stale})
        self.assertFalse((await pending)["tab"])
        pending = asyncio.create_task(self.status(reserve=True))
        ping = (await asyncio.wait_for(self.outgoing.get(), 1))["text"]
        await self.incoming.put({"type": "websocket.receive", "text": ping.replace("ping:", "pong:")})
        self.assertTrue((await pending)["tab"])
