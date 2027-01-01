"""CI smoke for the opt-in harness. No latency thresholds on shared runners."""

import json
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from perf_dtu import summarize


class PerfTests(unittest.TestCase):
    def test_nearest_rank(self):
        self.assertEqual(
            summarize(list(range(20, 0, -1))),
            {"n": 20, "p50": 10, "p95": 19, "max": 20},
        )

    def test_reject_unbounded_work(self):
        result = subprocess.run(
            [
                sys.executable,
                "-B",
                str(Path(__file__).with_name("perf_dtu.py")),
                "--scratch",
                ".",
                "--seconds",
                "601",
            ],
            check=False,
            capture_output=True,
            text=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        self.assertEqual(result.returncode, 2)
        self.assertIn("between 2 and 600", result.stderr)

    def test_short_session(self):
        with TemporaryDirectory() as scratch:
            output = subprocess.check_output(
                [
                    sys.executable,
                    "-B",
                    str(Path(__file__).with_name("perf_dtu.py")),
                    "--component",
                    "chat",
                    "--scratch",
                    scratch,
                    "--history",
                    "8",
                    "--agents",
                    "2",
                    "--clients",
                    "2",
                    "--seconds",
                    "2",
                ],
                text=True,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            self.assertEqual(list(Path(scratch).iterdir()), [])
        header = json.loads(output)
        metrics = header["metrics"]
        self.assertTrue(header["commit"])
        self.assertGreater(min(header["rss_first_last"]), 0)
        for name in (
            "post_plain",
            "post_mention",
            "post_all",
            "delivery_mention",
            "delivery_all",
            "broadcast",
            "history",
            "status",
            "lag",
            "rss_mib",
        ):
            row = metrics[name]
            self.assertEqual(row["over"], row["p95"] > row["budget"])
            self.assertGreaterEqual(row["n"], 1)
            self.assertLessEqual(0, row["p50"])
            self.assertLessEqual(row["p50"], row["p95"])
            self.assertLessEqual(row["p95"], row["max"])


if __name__ == "__main__":
    unittest.main()
