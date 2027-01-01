"""Pin the Chromium suite's launcher coverage independently of Playwright."""

import io
import runpy
import subprocess
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from threading import Event
from unittest.mock import patch

RUNNER = Path(__file__).resolve().parents[2] / "tools" / "check_chromium.py"


class ChromiumRunnerTests(unittest.TestCase):
    def setUp(self):
        with patch.object(sys, "path", sys.path.copy()), patch.dict(sys.modules):
            self.runner = runpy.run_path(str(RUNNER))

    def test_only_direct_launch_gets_one_cold_sample(self):
        for name, extra in (("windows_direct_launch", ["--runs", "1"]), ("windows_fast_launch", [])):
            with self.subTest(name=name), patch.object(subprocess, "run") as launch, \
                    patch.object(subprocess, "CREATE_NO_WINDOW", 0, create=True):
                launch.return_value.returncode = 0
                script = self.runner["BROWSER"] / f"{name}.py"
                self.assertTrue(self.runner["run"](script, "chromium"))
                launch.assert_called_once()
                work = Path(launch.call_args.kwargs["env"]["TEMP"])
                helper = self.runner["BROWSER"] / "_support/navigation.py"
                self.assertEqual(launch.call_args.args[0], [sys.executable, "-X", "utf8", helper, script, work, *extra])

    def test_hosted_summary_keeps_peak_and_omits_endpoints(self):
        sampled = Event()
        output = io.StringIO()

        def check(command, **kwargs):
            if command[0] == "netsh.exe":
                self.assertEqual(command[1:], ["int", "ipv4", "show", "dynamicport", "tcp"])
                return b"Start Port : 49152\r\nNumber of Ports : 16384\r\n"
            self.assertEqual(command, ["netstat.exe", "-an", "-p", "tcp"])
            if not sampled.is_set():
                sampled.set()
                return b" TCP 127.0.0.1:1000 127.0.0.1:2000 TIME_WAIT\r\n" * 3
            return b" TCP 127.0.0.1:1000 127.0.0.1:2000 ESTABLISHED\r\n TCP 0.0.0.0:3000 0.0.0.0:0 9999\r\n"

        with (patch.object(subprocess, "CREATE_NO_WINDOW", 0, create=True),
              patch.object(subprocess, "check_output", side_effect=check),
              redirect_stdout(output), self.runner["tcp_diagnostics"]()):
            self.assertTrue(sampled.wait(5))
        self.assertEqual(output.getvalue().splitlines(), [
            "IPv4 TCP final counts {'ESTABLISHED': 1}",
            "IPv4 TCP sampled peak TIME_WAIT 3",
            "IPv4 TCP dynamic start 49152 count 16384",
        ])

    def test_missing_tools_preserve_the_browser_failure(self):
        output = io.StringIO()
        with (patch.object(subprocess, "CREATE_NO_WINDOW", 0, create=True),
              patch.object(subprocess, "check_output", side_effect=OSError("private details")),
              redirect_stdout(output), self.assertRaisesRegex(RuntimeError, "browser failed"),
              self.runner["tcp_diagnostics"]()):
            raise RuntimeError("browser failed")
        self.assertEqual(output.getvalue().count("unavailable"), 3)
        self.assertNotIn("private details", output.getvalue())
