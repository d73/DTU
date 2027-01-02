"""Controlled failures for the browser restart readiness capture."""

import io
import json
import unittest
from unittest.mock import MagicMock, Mock, call, patch
from urllib.error import HTTPError, URLError

from browser._support import restart_trace as trace


class RestartTraceTests(unittest.TestCase):
    def setUp(self):
        page = Mock()
        self.trace = trace.RestartTrace(page)
        self.events = dict(call.args for call in page.on.call_args_list)
        self.fixture = Mock(old=1234, mcp=5678)
        self.tcp = self.enterContext(patch.object(trace.socket, "create_connection"))
        self.tcp_summary = self.enterContext(patch.object(trace.navigation, "tcp_summary", return_value={
            "IPv4": {"TIME_WAIT": 2, "LISTEN": 1}, "IPv6": {"TIME_WAIT": 1},
            "top5_name_pid_rows": [("private", 999, 10)],
        }))
        self.enterContext(patch.object(trace.navigation, "handle_totals", side_effect=lambda: {
            "chrome.exe": 15, "python.exe": 2, "inaccessible_or_exited": 3,
        }))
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

    def initial_request(self):
        return trace.initial_ready_request(self.fixture, 1_000_000_000, self.fixture.old, "/api/ready", host="private")

    def test_initial_timeout_reports_only_measurements(self):
        for failure in (TimeoutError("private"), URLError(TimeoutError("private"))):
            with self.subTest(kind=type(failure)):
                self.fixture.request.side_effect = failure
                self.tcp.reset_mock()
                self.tcp.side_effect = [MagicMock(), ConnectionRefusedError("private")]
                self.http.reset_mock()
                response = self.http.getresponse.return_value.__enter__.return_value
                response.status = 503
                response.read.return_value = b'{"ready":false,"pending":"job_waits","profile":"private"}'
                self.tcp_summary.reset_mock()
                with (
                    patch.object(trace.time, "monotonic_ns", side_effect=[1_034_000_000, 4_056_000_000]),
                    self.assertRaises(type(failure)) as caught,
                ):
                    self.initial_request()
                self.assertIs(caught.exception, failure)
                self.assertEqual(self.tcp.call_args_list, [
                    call(("127.0.0.1", self.fixture.old), timeout=0.5),
                    call(("127.0.0.1", self.fixture.mcp), timeout=0.5),
                ])
                self.http.request.assert_called_once_with("GET", "/api/ready")
                self.tcp_summary.assert_called_once_with()
                self.assertEqual(failure.__notes__, [
                    ("page_load_to_request_ms=34 web_tcp=True mcp_tcp=False settle_request_ms=3022 settle_status=503 "
                    "ready=False pending=job_waits tcp4=3 tcp6=1 time_wait=3 browser_python_handles=17 skipped=3")
                ])

    def test_initial_probe_failure_preserves_timeout(self):
        failure = TimeoutError("private")
        self.fixture.request.side_effect = failure
        self.tcp.side_effect = TimeoutError("private")
        self.http.request.side_effect = TimeoutError("private")
        with self.assertRaises(TimeoutError) as caught:
            self.initial_request()
        self.assertIs(caught.exception, failure)
        self.assertIn("settle_status=unknown", failure.__notes__[0])
        self.assertNotIn("private", failure.__notes__[0])

    def test_initial_success_and_non_timeout_skip_probes(self):
        self.assertIs(self.initial_request(), self.fixture.request.return_value)
        self.fixture.request.assert_called_once_with(self.fixture.old, "/api/ready", host="private")
        for failure in (URLError(ConnectionRefusedError()), HTTPError("", 503, "busy", {}, None)):
            self.fixture.request.side_effect = failure
            with self.assertRaises(type(failure)) as caught:
                self.initial_request()
            self.assertIs(caught.exception, failure)
            self.assertFalse(hasattr(failure, "__notes__"))
        self.tcp.assert_not_called()
        self.http.request.assert_not_called()
        self.tcp_summary.assert_not_called()

    def test_follow_up_status_redacts_unknown_gate(self):
        response = self.http.getresponse.return_value.__enter__.return_value
        response.status = 503
        response.read.return_value = b'{"pending":"private","ready":"private"}'
        self.assertEqual(trace._settle_status(1234, include_pending=True), "503 ready=unknown pending=unknown")
        response.status = 200
        self.assertEqual(trace._settle_status(1234, include_pending=True), "200 pending=n/a")
        response.read.assert_called_once_with(4096)
