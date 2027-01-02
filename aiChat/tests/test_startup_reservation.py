"""Reservation replay and direct launcher retries over an isolated loopback listener."""

import json
import os
import time
import unittest
from unittest.mock import patch

from aichat.server.startup_page import (
    RESERVE_HEADER,
    RESERVE_KEY_HEADER,
    STATUS,
    StartupPage,
)


class ReservationTests(unittest.TestCase):
    def setUp(self):
        self.page = StartupPage(12345, None)

    def reserve(self, key=None):
        return json.loads(self.page._response(STATUS, None, True, key)[2]).get("reservation")

    def test_repeat_does_not_extend_window(self):
        key = "a" * 48
        with patch("aichat.server.startup_page.time.monotonic") as clock:
            clock.return_value = 10
            first = self.reserve(key)
            self.assertIsNotNone(first)
            clock.return_value = 14.99
            self.assertEqual(self.reserve(key), first)
            self.assertIsNone(self.reserve("b" * 48))
            self.assertIsNone(self.reserve())
            clock.return_value = 15
            second = self.reserve(key)
            self.assertIsNotNone(second)
            self.assertNotEqual(first, second)

    def test_legacy_and_malformed_keys_cannot_replay(self):
        for key in (None, "", "a" * 47, "a" * 49, "z" * 48, "é" * 48):
            with self.subTest(key=key):
                self.page = StartupPage(12345, None)
                self.assertIsNotNone(self.reserve(key))
                self.assertIsNone(self.reserve(key))


class RoomReservationTests(unittest.IsolatedAsyncioTestCase):
    async def test_reserve_requires_both_headers_to_replay(self):
        page = StartupPage(12345, None)
        app = page.wrap(None, hold=False)

        async def reserve(extra):
            sent = []

            async def send(message):
                sent.append(message)

            headers = {"host": page.host, RESERVE_KEY_HEADER: "a" * 48} | extra
            await app(
                {
                    "type": "http",
                    "method": "GET",
                    "path": STATUS,
                    "query_string": b"",
                    "client": ("127.0.0.1", 1234),
                    "headers": [(k.lower().encode(), v.encode()) for k, v in headers.items()],
                },
                None,
                send,
            )
            return json.loads(sent[-1]["body"]).get("reservation")

        self.assertIsNone(await reserve({}))
        headers = {RESERVE_HEADER: "1"}
        first = await reserve(headers)
        self.assertIsNotNone(first)
        self.assertEqual(await reserve(headers), first)
        self.assertIsNone(await reserve(headers | {"Origin": page.origin}))


@unittest.skipUnless(os.name == "nt", "Windows interactive launcher")
class LauncherRetryTests(unittest.TestCase):
    def setUp(self):
        from aichat.server import windows_start

        self.launch = windows_start
        self.page = StartupPage(0, None)
        self.page.ready = lambda: True
        self.page.bind()
        self.addCleanup(self.page.close)
        self.port = self.page._http.server_port
        self.page.host = f"127.0.0.1:{self.port}"
        self.activate = self.enterContext(patch.object(os, "startfile"))
        self.enterContext(patch.object(windows_start, "is_checkout_server", return_value=True))
        self.enterContext(patch.object(windows_start, "mcp_ready", return_value=True))
        self.enterContext(patch.object(windows_start, "wait_for_tab"))
        self.respond = self.page._response

    def reuse(self):
        self.launch.reuse(self.port, 0, os.getpid())

    def test_slow_status_and_lost_reservation(self):
        requests = []
        leases = []

        def respond(path, tab, reserve, key):
            result = self.respond(path, tab, reserve, key)
            requests.append(key)
            if reserve:
                leases.append(json.loads(result[2]).get("reservation"))
            return result

        handler = self.page._http.RequestHandlerClass
        send = handler._send

        def deliver(connection, *response):
            # Close without writing after the client times out, then lose the
            # first reservation reply after the server has issued its lease.
            if len(requests) == 1:
                time.sleep(0.6)
                return
            if len(leases) == 1:
                return
            send(connection, *response)

        self.page._response = respond
        with patch.object(handler, "_send", deliver):
            self.reuse()
        self.assertEqual(len(requests), 4)
        self.assertEqual(requests[:2], [None, None])
        self.assertRegex(requests[2], r"^[0-9a-f]{48}$")
        self.assertEqual(requests[2], requests[3])
        self.assertEqual(leases[0], leases[1])
        self.activate.assert_called_once_with(f"http://{self.page.host}/startup#{leases[0]}")

    def test_old_server_ignores_extra_header(self):
        with patch.object(self.page, "_response", side_effect=lambda p, t, r, k: self.respond(p, t, r)) as calls:
            self.reuse()
        self.assertEqual(calls.call_count, 2)
        self.activate.assert_called_once()

    def test_listener_replaced_before_retry(self):
        with (
            patch.object(self.launch, "recheck", side_effect=[True, False]),
            patch.object(self.launch, "status", return_value=None) as request,
            self.assertRaises(self.launch.LaunchError),
        ):
            self.reuse()
        request.assert_called_once()
        self.activate.assert_not_called()

    def test_unexpected_pid_or_state_is_not_retried(self):
        for response in ({"pid": 0}, {"pid": os.getpid(), "state": "starting"}):
            with (
                patch.object(self.launch, "status", return_value=response) as request,
                self.assertRaises(self.launch.LaunchError),
            ):
                self.reuse()
            request.assert_called_once()
        self.activate.assert_not_called()

    def test_retry_uses_remaining_budget_and_stops_at_deadline(self):
        from types import SimpleNamespace
        from unittest.mock import Mock

        clock = SimpleNamespace(monotonic=Mock(side_effect=[0, 0.2, 0.3, 0.5]), sleep=Mock())
        with (
            patch.object(self.launch, "time", clock),
            patch.object(self.launch, "recheck", return_value=True),
            patch.object(self.launch, "status", return_value=None) as request,
        ):
            self.assertIsNone(self.launch.verified_status(self.port, None, 0.5, loopback_only=True))
        self.assertEqual(request.call_count, 2)
        self.assertEqual(request.call_args_list[0].kwargs["timeout"], 0.35)
        self.assertAlmostEqual(request.call_args_list[1].kwargs["timeout"], 0.2)
        clock.sleep.assert_called_once_with(0.1)

    def test_changed_generation_during_reservation_is_not_retried(self):
        with (
            patch.object(
                self.launch,
                "status",
                side_effect=[
                    {"pid": os.getpid(), "generation": "a" * 48, "state": "ready", "tab": False},
                    {"pid": os.getpid(), "generation": "b" * 48, "tab": False},
                ],
            ) as request,
            self.assertRaisesRegex(self.launch.LaunchError, "during reservation"),
        ):
            self.reuse()
        self.assertEqual(request.call_count, 2)
        self.activate.assert_not_called()
