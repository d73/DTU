"""Run the loopback status regression in the Windows Python test job."""

import subprocess
import sys
import unittest
from pathlib import Path


@unittest.skipUnless(sys.platform == "win32", "Windows PowerShell controller")
class StartupStatusTests(unittest.TestCase):
    def test_interactive_status(self):
        script = Path(__file__).resolve().parents[1] / "windows" / "test_startup_status.ps1"
        result = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(script)],
            check=False, creationflags=subprocess.CREATE_NO_WINDOW,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace", timeout=60,
        )
        self.assertEqual(result.returncode, 0, result.stdout)
        for case in ("standalone", "delayed", "expired", "silent", "lost", "reserveChanged", "old", "denied", "keyless"):
            self.assertIn(f"PASS {case} (", result.stdout, result.stdout)
