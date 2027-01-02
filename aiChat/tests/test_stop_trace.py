"""Check the unconfirmed-restart timeout evidence without launching Windows."""

import unittest
from unittest.mock import Mock, patch

from browser._support import stop_trace


class StopTraceTests(unittest.TestCase):
    def setUp(self):
        page = Mock()
        self.trace = stop_trace.StopTrace(page)
        self.connect = page.on.call_args.args[1]
        self.clock = self.enterContext(patch.object(stop_trace.time, "monotonic", return_value=100))
        self.alive = self.enterContext(patch.object(stop_trace, "_alive", return_value=False))
        self.ports = self.enterContext(patch.object(stop_trace, "_listening_ports", return_value={1234}))
        self.children = self.enterContext(patch.object(stop_trace, "_children", return_value={"python.exe": 2}))
        self.lock = self.enterContext(patch.object(stop_trace, "_lock_available", return_value=True))

    def test_original_and_reconnecting_sockets_only_report_known_types_after_click(self):
        original = Mock()
        self.connect(original)
        receive = original.on.call_args.args[1]
        receive('{"type":"history"}')
        self.trace.click(lambda: 1001)
        receive('{"type":"restart_countdown","data":"private"}')
        self.connect(Mock())
        before = self.trace.sockets
        reconnect = Mock()
        self.connect(reconnect)
        for frame in (b"private", '{"type":"private"}', '{"type":[]}', '{"type":"status"}'):
            reconnect.on.call_args.args[1](frame)
        self.children.assert_not_called()
        self.ports.assert_not_called()
        self.alive.assert_not_called()
        self.clock.return_value = 130.25
        error = TimeoutError()
        log = Mock()
        log.read_text.return_value = "private SettingsReadError"
        self.trace.report(error, before, log, 1234, 5678)
        self.alive.assert_called_once_with(1001)
        self.assertEqual(error.__notes__[0], (
            "click_to_timeout_ms=30250 sockets_before_wait=1 sockets_during_wait=1 "
            "frames={'restart_countdown': 1, 'other': 3, 'status': 1} old_pid_alive=False "
            "web_listen=True mcp_listen=False lock_available=True settings_read_error=True "
            "children={'python.exe': 2}"
        ))

    def test_failed_probes_do_not_leak_details_or_claim_ports_are_closed(self):
        self.trace.click(lambda: 1001)
        log = Mock()
        for probe in (log.read_text, self.alive, self.ports, self.lock, self.children):
            probe.side_effect = OSError("private")
        error = TimeoutError()
        self.trace.report(error, 0, log, 1234, 5678)
        note, = error.__notes__
        self.assertNotIn("private", note)
        self.assertEqual(note.count("unavailable"), 6)
