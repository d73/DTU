"""Focused checks for the diagnostic Chromium run."""

import io
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "aiChat/tests/browser"))

import churn_report as report
from _support import churn


class ChurnTests(unittest.TestCase):
    def test_privacy(self):
        with patch.object(churn, "emit") as emit:
            churn.request(23456, 54321, "/api/heartbeat/private?token=hidden",
                          {b"authorization": b"credential"}, "web")
        values = emit.call_args.args
        self.assertEqual(values[2:], ("web", "heartbeat", 0))
        self.assertEqual(churn.endpoint("/private/path?token=hidden"), "other")
        self.assertEqual(churn.endpoint("/startup/status?secret"), "status")
        for private in ("private", "hidden", "credential", "/api/", "token"):
            self.assertNotIn(private, str(values))

    def test_pair_direction_and_later_role(self):
        def row(left, right, status, ip="127.0.0.1"):
            return SimpleNamespace(family=2, status=status, laddr=SimpleNamespace(port=left, ip=ip),
                                   raddr=SimpleNamespace(port=right, ip=ip))

        pairs = report.snapshot([
            row(20000, 51000, "ESTABLISHED"), row(51000, 20000, "ESTABLISHED"),
            row(51001, 20000, "TIME_WAIT"), row(51002, 20000, "TIME_WAIT", "192.0.2.1"),
            row(30000, 53000, "TIME_WAIT"),
        ])
        counts = report.classify(pairs, {churn.fingerprint(20000, 51000): "web",
                                         churn.fingerprint(20000, 51001): "startup-status"})
        self.assertEqual(counts.total(), 3)
        self.assertEqual(counts["ESTABLISHED", "web"], 1)
        self.assertEqual(counts["TIME_WAIT", "startup-status"], 1)
        self.assertEqual(counts["TIME_WAIT", "other"], 1)

    def test_launch_and_request_boundaries(self):
        rows = [
            (1, "controller", "a", []),
            (2, "accept", "server", ["k", "web"]),
            (3, "request", "server", ["k", "startup-status", "status", "1"]),
            (4, "client", "a", ["py-fresh", "k", "1", "2000000"]),
            (5, "client", "a", ["py-fresh", "-", "1", "400000000"]),
            (6, "launch", "b", ["ps-interactive", "1"]),
            (7, "launch", "b", ["ps-interactive", "2"]),
            (8, "request", "server", ["z", "startup-status", "reserve", "1"]),
            (9, "busy", "b", ["2"]),
            (10, "controller", "c", []),
            (11, "client", "c", ["py-reuse", "j", "0", "350000001"]),
            (12, "request", "server", ["j", "startup-status", "status", "1"]),
        ]
        connections, requests, received = report.aggregate(rows)
        self.assertEqual(len(connections), 3)
        self.assertEqual(connections["k"], "startup-status")
        self.assertEqual(requests["reserve"], 1)
        launches = report.launcher_counts(rows, received)
        self.assertEqual([len(item[1]) for item in launches], [1, 1, 0, 1])
        with redirect_stdout(io.StringIO()) as out:
            self.assertEqual(report.summarize_launches("fixture", launches), 1)
        self.assertIn("over350 1", out.getvalue())
        self.assertIn("(2, 1)", out.getvalue())

    def test_end_only_and_signed_delta(self):
        with patch.object(report.psutil, "net_connections", return_value=[]) as query, \
                patch.object(report, "records", return_value=[]), redirect_stdout(io.StringIO()) as out:
            results = report.Report()
            results.finish("one", None)
            results.finish("two", None)
            results.snapshots[0][1].append(("TIME_WAIT", "a", "b"))
            results.known["a"] = "mcp"
            results.report()
        self.assertEqual(query.call_count, 2)
        self.assertIn("0,-1,0,0,0", out.getvalue())


if __name__ == "__main__":
    unittest.main()
