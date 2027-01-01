"""Pin the Chromium suite's launcher coverage independently of Playwright."""

import runpy
import subprocess
import sys
import unittest
from pathlib import Path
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
