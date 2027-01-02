"""Failure-only evidence for the GET after a role mention echo."""

import unittest
from unittest.mock import MagicMock, Mock, patch

from browser._support import navigation, restart_trace, role_probe


class StatusFailureTests(unittest.TestCase):
    def setUp(self):
        self.probe = role_probe.RoleProbe(Mock())
        self.probe.process = Mock()
        self.probe.process.poll.return_value = None
        self.error = ConnectionResetError()
        self.headers = {"X-Session-Token": "private"}
        self.http = self.enterContext(patch.object(restart_trace, "HTTPConnection")).return_value
        self.listening = self.enterContext(patch.object(role_probe, "_listening", return_value=True))
        self.snapshot = self.enterContext(patch.object(navigation, "snapshot", return_value="tcp4=42"))

    def capture(self, timing):
        self.probe.status_failure(self.error, "http://127.0.0.1:1234", self.headers, timing)

    def test_invalid_port_preserves_original_error_and_redacts_probe_failure(self):
        with self.assertRaises(ConnectionResetError) as caught:
            try:
                raise self.error
            except ConnectionResetError as error:
                self.probe.status_failure(error, "http://127.0.0.1:private", self.headers, (1, 1.003))
                raise
        self.assertIs(caught.exception, self.error)
        self.assertEqual(self.error.__notes__, ["probe_error=ValueError"])
        self.http.request.assert_not_called()

    def test_no_capture_outside_get(self):
        self.capture(None)
        self.listening.assert_not_called()
        self.http.request.assert_not_called()
        self.snapshot.assert_not_called()
        self.assertFalse(hasattr(self.error, "__notes__"))

    def test_single_followup_and_redacted_trace(self):
        self.http.getresponse.return_value.__enter__.return_value = MagicMock(status=200)
        with patch.object(role_probe.time, "monotonic", side_effect=[1.004, 1.005, 1.012]):
            self.probe.observe("Traceback (most recent call last):")
            self.probe.observe('  File "private"')
            self.probe.observe("private.ConnectionResetError: private")
            self.capture((1, 1.003))
        self.http.request.assert_called_once_with("GET", "/api/status", headers=self.headers)
        self.snapshot.assert_called_once_with(counts_only=True)
        self.assertEqual(self.error.__notes__, [(
            "server_alive=True listening=True echo_to_get_ms=3 followup_ms=7 "
            "followup_status=200 traceback=True exception=ConnectionResetError tcp4=42"
        )])

    def test_old_trace_and_probe_errors_are_excluded(self):
        self.probe.process.poll.return_value = 1
        self.listening.return_value = False
        self.http.request.side_effect = OSError("private")
        self.snapshot.side_effect = RuntimeError("private")
        with patch.object(role_probe.time, "monotonic", side_effect=[0.5, 1.005, 1.012]):
            self.probe.observe("Traceback (most recent call last):")
            self.probe.observe("ValueError: private")
            self.capture((1, 1.003))
        self.assertEqual(self.error.__notes__, [(
            "server_alive=False listening=False echo_to_get_ms=3 followup_ms=7 "
            "followup_status=unavailable traceback=False exception=None unavailable"
        )])
