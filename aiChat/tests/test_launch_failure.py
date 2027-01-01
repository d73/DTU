"""Failure diagnostics for the Windows interactive launch harness."""

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch


@unittest.skipUnless(sys.platform == "win32", "Windows startup fixture")
class LaunchFailureTests(unittest.TestCase):
    def test_warm_failure_has_no_new_child_or_stale_stderr(self):
        from browser._support import launch_failure as probe

        with (patch.object(probe, "owners", return_value=[(20008, 123), (20009, 123)]),
              patch.object(probe, "excluded_ranges", return_value=[(20009, 20012)]),
              patch.object(probe, "stderr_summary") as stderr):
            result = probe.report(None, 20008, 20009, 1, "fixture child=not-spawned\n", 0)
        stderr.assert_not_called()
        self.assertIn("child=not-spawned", result)
        self.assertIn("held(port,pid)=[(20008, 123), (20009, 123)] excluded=[20009]", result)

    def test_child_failure_uses_only_safe_fields(self):
        from browser._support import launch_failure as probe

        with (tempfile.TemporaryDirectory() as folder,
              patch.object(probe, "owners", side_effect=OSError("private")),
              patch.object(probe, "excluded_ranges", side_effect=ValueError("private"))):
            root = Path(folder)
            (root / "logs").mkdir()
            private = "https://127.0.0.1:20008/private#secret"
            (root / "logs/server-startup.stderr.log").write_text(f"OSError: [WinError 10048] {private}")
            result = probe.report(root, 20008, 20009, 1, f"{private}\nfixture child=7\n", 0)
        self.assertIn("child=7 startup-stderr=OSError code=10048", result)
        self.assertIn("held(port,pid)=unavailable excluded=unavailable", result)
        self.assertNotIn("private", result)
        self.assertNotIn("127.0.0.1", result)

    def test_silent_child_does_not_inherit_prior_startup_error(self):
        from browser._support import launch_failure as probe

        with (tempfile.TemporaryDirectory() as folder,
              patch.object(probe, "owners", return_value=[]),
              patch.object(probe, "excluded_ranges", return_value=[])):
            root = Path(folder)
            self.assertEqual(probe.stderr_offset(root), 0)
            (root / "logs").mkdir()
            log = root / "logs/server-startup.stderr.log"
            log.write_bytes(b"OSError: [WinError 10048]\n")
            offset = probe.stderr_offset(root)
            result = probe.report(root, 20008, 20009, 1, "fixture child=1\n", offset)
            self.assertIn("startup-stderr=empty", result)
            self.assertNotIn("10048", result)
            with log.open("ab") as stream:
                stream.write(b"RuntimeError: test\n")
            self.assertEqual(probe.stderr_summary(root, offset), "RuntimeError code=unknown")

    def test_caught_error_visible_only_on_failed_controller(self):
        from browser._support import launch_failure as probe

        helper = Path(probe.__file__).with_name("record-activations.ps1")
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "windows").mkdir()
            for code in (0, 1):
                (root / "windows/server_ctl.ps1").write_text(
                    "function Test-Warm {\n"
                    "    throw 'C:\\private\\test https://127.0.0.1:20008/private#secret'\n"
                    "}\n"
                    "try { Test-Warm } catch { exit " + str(code) + " }\n",
                    encoding="ascii",
                )
                result = subprocess.run(
                    ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                     "-File", helper, root, "start", root / "activations.txt"],
                    creationflags=subprocess.CREATE_NO_WINDOW, capture_output=True, text=True, timeout=90, check=False,
                )
                self.assertEqual(result.returncode, code)
                self.assertEqual(result.stdout, "")
                expected = "fixture child=not-spawned\nfixture line=2 function=Test-Warm type=RuntimeException\n"
                self.assertEqual(result.stderr, expected if code else "")
                if code:
                    with (patch.object(probe, "owners", return_value=[]),
                          patch.object(probe, "excluded_ranges", return_value=[])):
                        report = probe.report(root, 20008, 20009, code, result.stderr, 0)
                    self.assertIn("line=2 function=Test-Warm type=RuntimeException", report)
                    self.assertNotRegex(report, r"private|127\.0\.0\.1|https:|[/\\]")

    def test_nested_controller_errors_report_only_types_and_socket_code(self):
        from browser._support import launch_failure as probe

        helper = Path(probe.__file__).with_name("record-activations.ps1")
        script = r"""
Add-Type -AssemblyName System.Net.Http
$private = 'C:\private\test https://127.0.0.1/private'
$socket = [Net.Sockets.SocketException]::new(10061)
$http = [Net.Http.HttpRequestException]::new($private, $socket)
$many = [AggregateException]::new($private, [Exception[]]@($http, [TimeoutException]::new($private)))
foreach ($cause in @($http, $many)) {
    try { throw [System.Management.Automation.MethodInvocationException]::new($private, $cause) } catch {}
}
exit 1
"""
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "windows").mkdir()
            (root / "windows/server_ctl.ps1").write_text(script, encoding="ascii")
            result = subprocess.run(
                ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                 "-File", helper, root, "start", root / "activations.txt"],
                creationflags=subprocess.CREATE_NO_WINDOW, capture_output=True, text=True, timeout=90, check=False,
            )
            self.assertEqual(result.returncode, 1)
            self.assertEqual(result.stdout, "")
            with (patch.object(probe, "owners", return_value=[]),
                  patch.object(probe, "excluded_ranges", return_value=[])):
                report = probe.report(root, 20008, 20009, 1, result.stderr, 0)
            chain = "HttpRequestException>SocketException(ConnectionRefused)"
            self.assertIn(f"type=MethodInvocationException inner={chain}", report)
            self.assertIn(f"inner=AggregateException>{chain},AggregateException>TimeoutException", report)
            self.assertNotRegex(result.stderr + report, r"private|127\.0\.0\.1|https:|[/\\]")

    def test_direct_controller_exposes_caught_chain_without_messages(self):
        from browser._support import launch_failure as probe

        script = """
import sys
from unittest.mock import patch
from aichat.server import windows_start

def nested():
    raise OSError("https://127.0.0.1/private")

def reuse():
    try:
        nested()
    except OSError as error:
        raise windows_start.LaunchError("C:/private") from error

with patch.object(sys.stdin, "isatty", return_value=True), patch.object(sys.stdout, "isatty", return_value=True):
    windows_start.launch_interactive = reuse
    raise SystemExit(windows_start.main())
"""
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            diagnostic = root / "console.txt"
            shutil.copyfile(Path(probe.__file__).with_name("direct_console.py"), root / "sitecustomize.py")
            result = subprocess.run(
                [sys.executable, "-c", script], cwd=Path(__file__).resolve().parents[1],
                env=os.environ | {"PYTHONPATH": folder, "AICHAT_TEST_CONSOLE": str(diagnostic)},
                creationflags=subprocess.CREATE_NO_WINDOW, capture_output=True, text=True, timeout=10, check=False,
            )
            self.assertEqual(result.returncode, 1)
            output = diagnostic.read_text("utf-8")
            self.assertIn("fixture child=not-spawned", output)
            self.assertRegex(output, r"fixture line=\d+ function=reuse type=LaunchError")
            self.assertRegex(output, r"fixture line=\d+ function=nested type=OSError")
            self.assertNotRegex(output, r"private|127\.0\.0\.1|https:|[/\\]")
            self.assertEqual(result.stderr.strip(), "The local aiChat server could not be started.")

    def test_completed_hold_does_not_time_later_warm_failure(self):
        from browser._support import launch_failure as probe

        fixture = SimpleNamespace()
        held = AssertionError()
        with (
            patch.object(probe.time, "monotonic", return_value=1.0),
            self.assertRaises(AssertionError),
            probe.tab_action(fixture, "busy hold"),
        ):
            probe.add_timing(held, SimpleNamespace(control_started=1.125), fixture.last_tab_action, 1.25)
            raise held
        self.assertEqual(held.__notes__, [
            "control start to observed controller exit: 125.0 ms",
            "busy hold to observed controller exit: 250.0 ms",
        ])
        warm = AssertionError()
        probe.add_timing(warm, SimpleNamespace(control_started=20.0), fixture.last_tab_action, 20.5)
        self.assertEqual(warm.__notes__, ["control start to observed controller exit: 500.0 ms"])
