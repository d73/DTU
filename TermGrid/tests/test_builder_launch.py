"""Exercise the actual Windows batch and VBS handoff without opening a window."""

import os
import shutil
import socket
import subprocess
import sys
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from backend import launch_entry
from tests._test_paths import ROOT, TEMP


def _batch_descendants(pid):
    """Snapshot only the timed-out launch chain, without command lines or environment."""
    script = f"""
        $all = Get-CimInstance Win32_Process -Property Name,ProcessId,ParentProcessId
        $parents = @({pid})
        while ($parents.Count) {{
            $children = @($all | Where-Object {{ $_.ParentProcessId -in $parents }})
            $children | ForEach-Object {{ "$($_.ParentProcessId) -> $($_.Name) $($_.ProcessId)" }}
            $parents = @($children.ProcessId | Where-Object {{ $_ }})
        }}
    """
    try:
        return subprocess.check_output(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
            creationflags=subprocess.CREATE_NO_WINDOW, timeout=5, text=True, errors="replace",
        ).strip() or "no descendants"
    except (OSError, subprocess.SubprocessError) as exc:
        return f"snapshot unavailable: {exc}"


class BuilderLaunchTests(unittest.TestCase):
    @unittest.skipUnless(os.name == "nt", "Windows exclusive sockets")
    def test_concurrent_builders_use_separate_origins(self):
        from backend.team_builder import bind_builder

        with socket.socket() as first, socket.socket() as second:
            for sock in (first, second):
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
                bind_builder(sock)
                sock.listen()
            self.assertGreater(second.getsockname()[1], first.getsockname()[1])

    def test_builder_skips_layout(self):
        with (
            patch.object(launch_entry, "select_layout", side_effect=AssertionError),
            patch("backend.team_builder.launch_builder", return_value=0) as launch,
        ):
            self.assertEqual(launch_entry.main(["--team-builder", "--validate"]), 0)
            launch.assert_not_called()
            self.assertEqual(launch_entry.main(["--team-builder"]), 0)
            launch.assert_called_once_with(ROOT)

    def test_batch_entry_points(self):
        import _winapi

        with TemporaryDirectory(dir=TEMP) as tmp:
            root = Path(tmp) / "test builder"
            shutil.copytree(ROOT / "backend", root / "backend", ignore=shutil.ignore_patterns("__pycache__"))
            shutil.copytree(ROOT / "scripts/setup", root / "scripts/setup")
            # This test exercises dispatch, not console detection. Avoid compiling C# via
            # Add-Type on the runner. test_start_entry covers the real console probe.
            (root / "scripts/setup/interactive-console.ps1").write_text("'0'\n")
            for name in ("start.bat", "team-builder.bat"):
                shutil.copyfile(ROOT / name, root / name)
            (root / "backend/team_builder.py").write_text(
                "import os\n"
                "def launch_builder(root):\n    (root / f'opened-{os.getpid()}').touch()\n    return 0\n"
            )
            pythonw = Path(sys.executable).with_name("pythonw.exe")
            self.assertTrue(pythonw.is_file(), f"Missing {pythonw}, would trigger first-run setup")
            env = {**os.environ, "TERMGRID_PYTHONW": str(pythonw)}
            env.pop("PYTHONPATH", None)
            for command in ([r".\team-builder.bat"], [r".\start.bat", "--team-builder"]):
                # Wait for cmd, not EOF from an asynchronous descendant. Keep failure output.
                log = root / f"{Path(command[0]).stem}.log"
                with log.open("wb") as output, subprocess.Popen(
                    [os.environ["COMSPEC"], "/d", "/c", *command], cwd=root, env=env,
                    creationflags=subprocess.CREATE_NO_WINDOW, stdin=subprocess.DEVNULL,
                    stdout=output, stderr=subprocess.STDOUT,
                ) as batch:
                    try:
                        batch.wait(timeout=20)
                    except subprocess.TimeoutExpired:
                        tree = _batch_descendants(batch.pid)
                        try:
                            # Descendants can hold the log and temp directory open on Windows.
                            if batch.poll() is None:
                                subprocess.run(
                                    ["taskkill.exe", "/T", "/F", "/PID", str(batch.pid)],
                                    creationflags=subprocess.CREATE_NO_WINDOW, timeout=5,
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True,
                                )
                        except (OSError, subprocess.SubprocessError) as exc:
                            tree += f"\nTree cleanup failed: {exc}"
                        finally:
                            batch.kill()
                        self.fail(f"{command} timed out, cmd PID {batch.pid}\n{tree}\n{log.read_bytes()!r}")
                self.assertEqual(batch.returncode, 0, (command, log.read_bytes()))
                deadline = time.monotonic() + 8
                while not (markers := list(root.glob("opened-*"))) and time.monotonic() < deadline:
                    time.sleep(0.05)
                self.assertEqual(len(markers), 1, command)
                marker = markers[0]
                # VBS starts pythonw asynchronously. The marker proves dispatch,
                # but the child still owns its working directory until exit.
                pid = int(marker.name.removeprefix("opened-"))
                try:
                    handle = _winapi.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE
                except OSError as exc:
                    if exc.winerror != 87:  # ERROR_INVALID_PARAMETER: PID already gone
                        raise
                else:
                    try:
                        remaining = max(0, int((deadline - time.monotonic()) * 1000))
                        self.assertEqual(_winapi.WaitForSingleObject(handle, remaining),
                                         _winapi.WAIT_OBJECT_0, (command, pid))
                    finally:
                        _winapi.CloseHandle(handle)
                marker.unlink()
