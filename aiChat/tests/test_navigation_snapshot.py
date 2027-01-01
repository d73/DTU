"""Only buffer-space navigation errors should collect aggregate Windows diagnostics."""

import runpy
import socket
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

MODULE = Path(__file__).parent / "browser/_support/navigation.py"
nav = runpy.run_path(str(MODULE))
GLOBALS = nav["snapshot"].__globals__


class NavigationSnapshotTests(unittest.TestCase):
    def test_only_buffer_space_failure_attaches_once_and_reraises(self):
        other = RuntimeError("Page.goto: net::ERR_CONNECTION_REFUSED at http://test/net::ERR_NO_BUFFER_SPACE")
        error = RuntimeError("Page.goto: net::ERR_NO_BUFFER_SPACE at http://127.0.0.1:20002/")
        goto = Mock(side_effect=[42, other, error])
        wrapped = nav["diagnose"](goto)
        snapshot = Mock(return_value="diagnostics")
        with patch.dict(GLOBALS, snapshot=snapshot):
            self.assertEqual(wrapped("url", timeout=1), 42)
            goto.assert_called_once_with("url", timeout=1)
            with self.assertRaises(RuntimeError) as caught:
                wrapped("url")
            self.assertIs(caught.exception, other)
            snapshot.assert_not_called()
            with self.assertRaises(RuntimeError) as caught:
                wrapped("url")
            self.assertIs(caught.exception, error)
            self.assertEqual(error.__notes__, ["diagnostics"])
            snapshot.assert_called_once_with()
            self.assertEqual(goto.call_count, 3)

    def test_child_entry_point_preserves_arguments_and_attaches_before_teardown(self):
        error = RuntimeError("Page.goto: net::ERR_NO_BUFFER_SPACE at http://private.example/")
        page = type("Page", (), {"goto": Mock(side_effect=error)})
        api = SimpleNamespace(Page=page)
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp) / "example.py"
            script.write_text(
                "import sys\nfrom playwright.sync_api import Page\n"
                "assert sys.argv[1:] == ['--runs', '1']\n"
                "try:\n    Page().goto()\nexcept RuntimeError as exc:\n"
                "    assert exc.__notes__ == ['captured']\n    raise\n",
                encoding="utf-8",
            )
            with (patch.dict(sys.modules, {"playwright.sync_api": api}),
                  patch.object(sys, "argv", [str(MODULE), str(script), "--runs", "1"]),
                  patch.object(sys, "path", sys.path.copy()),
                  patch.dict(GLOBALS, snapshot=lambda: "captured"),
                  self.assertRaises(RuntimeError) as caught):
                nav["main"]()
        self.assertIs(caught.exception, error)
        self.assertEqual(error.__notes__, ["captured"])

    def test_aggregate_only_ipv4_ipv6_owners_handles_and_port_ranges(self):
        secret = "http://192.0.2.1:50123/private"
        rows = [SimpleNamespace(family=socket.AF_INET, status="TIME_WAIT", pid=0, laddr=secret)]
        for pid in range(1, 7):
            rows += [SimpleNamespace(family=socket.AF_INET6, status="ESTABLISHED", pid=pid, raddr=secret)] * pid
        processes = [Mock() for _ in range(4)]
        for process, name in zip(processes, ["chrome.exe", "CHROME.EXE", "python.exe", secret], strict=True):
            process.name.return_value = name
            process.num_handles.return_value = 15
        psutil = SimpleNamespace(net_connections=Mock(return_value=rows), process_iter=lambda: processes)
        psutil.Process = lambda pid: SimpleNamespace(name=lambda: f"app{pid}.exe")
        netsh = Mock(side_effect=[
            b"----------    --------\r\n  20000   20009 *\r\n 50000 50059\r\n" + secret.encode(),
            b"Start Port : 49152\r\nNumber of Ports : 16384\r\n" + secret.encode(),
        ])
        with patch.dict(sys.modules, psutil=psutil), patch.dict(GLOBALS, netsh=netsh):
            report = nav["snapshot"]()
        psutil.net_connections.assert_called_once_with(kind="tcp")
        for value in ("'IPv4': {'TIME_WAIT': 1}", "'IPv6': {'ESTABLISHED': 21}",
                      ("[('app6.exe', 6, 6), ('app5.exe', 5, 5), ('app4.exe', 4, 4), "
                      "('app3.exe', 3, 3), ('app2.exe', 2, 2)]"),
                      "'chrome.exe': 30", "'python.exe': 15", "[(20000, 20009), (50000, 50059)]",
                      "'start': 49152", "'count': 16384"):
            self.assertIn(value, report)
        for value in ("http", "192.0.2.1", "50123", "private"):
            self.assertNotIn(value, report)

    def test_missing_tools_and_unexpected_output_are_private(self):
        failure = Mock(side_effect=OSError("http://private.example"))
        with patch.dict(GLOBALS, tcp_summary=failure, handle_totals=failure, netsh=lambda *_: b"192.0.2.1"):
            report = nav["snapshot"]()
        self.assertEqual(report.count("unavailable"), 4)
        self.assertNotIn("private", report)
        self.assertNotIn("192.0.2.1", report)
