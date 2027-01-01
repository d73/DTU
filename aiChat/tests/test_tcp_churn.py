"""Check the hosted sampler without requiring Playwright or a live socket table."""
import io
import runpy
import subprocess
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

RUNNER = Path(__file__).resolve().parents[2] / "tools/check_chromium.py"
SUPPORT = Path(__file__).parent / "browser/_support/tcp_churn.py"
Churn = runpy.run_path(str(SUPPORT))["Churn"]
Monitor = runpy.run_path(str(SUPPORT))["Monitor"]


def row(local, remote, pid, state, host="127.0.0.1"):
    return SimpleNamespace(
        laddr=SimpleNamespace(ip="127.0.0.1", port=local),
        raddr=SimpleNamespace(ip=host, port=remote) if remote else (),
        pid=pid, status=state,
    )


class ChurnTests(unittest.TestCase):
    def test_close_and_listener_reuse_do_not_recount_pairs(self):
        sample = Churn()
        live = [row(50101, 20000, 11, "ESTABLISHED"), row(20000, 50101, 12, "ESTABLISHED")]
        closed = row(50101, 20000, 0, "TIME_WAIT")
        owners = {11: "first", 12: "first"}
        sample.observe(live, owners, {})
        sample.observe(live, owners, {})
        sample.observe([closed], owners, {})
        sample.observe([closed, row(20000, None, 22, "LISTEN")], {22: "second"}, {})
        self.assertEqual(sample.totals["first"], {"new": 1})
        self.assertEqual(sample.peaks["first"], {"ESTABLISHED": 1, "TIME_WAIT": 1})
        self.assertEqual(sample.pids["first"], {11, 12})
        self.assertFalse(sample.totals["second"])
        sample.observe([], {}, {})
        self.assertFalse(sample.previous)

    def test_short_connections_sibling_and_unrelated_traffic(self):
        sample = Churn()
        sample.observe([
            row(20000, None, 11, "LISTEN"), row(20002, None, 20, "LISTEN"),
            row(20000, 50102, 0, "TIME_WAIT"), row(50103, 20002, 0, "TIME_WAIT"),
            row(50104, 20004, 0, "TIME_WAIT"), row(50105, 20000, 11, "ESTABLISHED", "192.0.2.1"),
        ], {11: "launch", 30: "voice"}, {20002: "voice"})
        self.assertEqual(sample.unassigned, 1)
        for name in ("launch", "voice"):
            self.assertEqual(sample.totals[name], {"new": 1, "inferred": 1})
        output = io.StringIO()
        with redirect_stdout(output):
            sample.report()
        self.assertIn("owners=[20]", output.getvalue())
        self.assertNotIn("20002", output.getvalue())
        self.assertNotIn("127.0.", output.getvalue())

    def test_sample_cost_excludes_interval(self):
        monitor = Monitor()
        fake = SimpleNamespace(net_connections=lambda **kwargs: [])
        with (patch.dict(sys.modules, psutil=fake),
              patch.dict(Monitor.monitor.__globals__, perf_counter=iter([1, 1.01, 2, 2.03]).__next__),
              patch.object(monitor.stop, "is_set", side_effect=[False, False, True]),
              patch.object(monitor.stop, "wait")):
            monitor.monitor()
        self.assertEqual(monitor.samples, 2)
        self.assertAlmostEqual(monitor.total_ms / monitor.samples, 20)
        self.assertAlmostEqual(monitor.max_ms, 30)

    def test_hosted_launch_tracks_child_only_until_exit(self):
        with patch.object(sys, "path", sys.path.copy()), patch.dict(sys.modules):
            launch = runpy.run_path(str(RUNNER))["launch"]
        monitor = Monitor()

        def communicate():
            self.assertEqual(monitor.active, {"voice": (77, 20002)})
            return "output", None

        with patch.object(subprocess, "Popen") as popen:
            child = popen.return_value.__enter__.return_value
            child.pid, child.returncode = 77, 1
            child.communicate.side_effect = communicate
            result = launch(["example"], monitor, "voice", 20002)
        self.assertEqual((result.returncode, result.stdout), (1, "output"))
        self.assertFalse(monitor.active)
