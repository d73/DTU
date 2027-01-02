"""Controlled failures for the browser restart readiness capture."""

import io
import json
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError

from browser._support import restart_trace as trace


class RestartTraceTests(unittest.TestCase):
    def setUp(self):
        page = Mock()
        self.trace = trace.RestartTrace(page)
        self.events = dict(call.args for call in page.on.call_args_list)
        self.fixture = Mock(old=1234, mcp=5678)
        self.tcp = self.enterContext(patch.object(trace.socket, "create_connection"))
        self.http = self.enterContext(patch.object(trace, "HTTPConnection")).return_value

    def test_missing_console_timestamp_clears_previous_sample(self):
        self.events["console"](Mock(text="WebSocket connected", timestamp=1200))
        self.events["console"](Mock(spec=["text"], text="WebSocket connected"))
        self.assertIsNone(self.trace.opened_ms)
        self.events["console"](Mock(text="WebSocket connected", timestamp=None))
        self.assertIsNone(self.trace.opened_ms)

    def test_only_503_probes_again(self):
        self.trace.prove_running(self.fixture)
        self.fixture.prove_running.assert_called_once_with(self.fixture.old)
        self.fixture.prove_running.side_effect = HTTPError("", 403, "Forbidden", {}, io.BytesIO())
        with self.assertRaises(HTTPError):
            self.trace.prove_running(self.fixture)
        self.tcp.assert_not_called()
        self.http.request.assert_not_called()

    def test_503_preserves_failure_and_only_reports_known_fields(self):
        for pending, status in (("mcp_http", 200), ("job_waits", 503), ("private", 503)):
            with self.subTest(pending=pending):
                self.events["console"](Mock(text="WebSocket connected", timestamp=100))
                self.events["framenavigated"](Mock(parent_frame=None))
                self.assertIsNone(self.trace.opened_ms)
                self.events["console"](Mock(text="WebSocket connected", timestamp=1200))
                body = json.dumps({"ready": False, "pending": pending, "profile": "private"}).encode()
                failure = HTTPError("", 503, "Unavailable", {}, io.BytesIO(body))
                self.fixture.prove_running.side_effect = failure
                self.http.getresponse.return_value.__enter__.return_value.status = status
                self.http.reset_mock()
                self.tcp.reset_mock()
                with (
                    patch.object(trace.time, "time_ns", side_effect=[1_234_000_000, 1_256_000_000]),
                    self.assertRaises(HTTPError) as caught,
                ):
                    self.trace.prove_running(self.fixture)
                self.assertIs(caught.exception, failure)
                self.tcp.assert_called_once_with(("127.0.0.1", self.fixture.mcp), timeout=0.5)
                self.http.request.assert_called_once_with("GET", "/api/ready")
                expected = "unknown" if pending == "private" else pending
                self.assertEqual(failure.__notes__, [(
                    f"ws_open_to_request_ms=34 mcp_tcp=True ready=False pending={expected} "
                    f"settle_status={status} settle_request_ms=22"
                )])

    def test_unavailable_probes_do_not_mask_503(self):
        failure = HTTPError("", 503, "Unavailable", {}, io.BytesIO(b"private"))
        self.fixture.prove_running.side_effect = failure
        self.tcp.side_effect = ConnectionRefusedError
        self.http.request.side_effect = TimeoutError
        with self.assertRaises(HTTPError) as caught:
            self.trace.prove_running(self.fixture)
        self.assertIs(caught.exception, failure)
        self.assertIn("mcp_tcp=False payload_valid=False settle_status=unknown", failure.__notes__[0])
