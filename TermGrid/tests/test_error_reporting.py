import asyncio
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from backend import launch_entry
from backend import pane_autostart as startup
from backend.error_report import MAX_ERROR_LINE, format_error
from backend.pane_autostart import start_automatic
from backend.pane_start import start_pane
from backend.panes import Pane
from tests._test_paths import TEMP


class ErrorWrappingTests(unittest.TestCase):
    def test_absolute_paths_stay_copyable_even_beyond_the_margin(self):
        for root in ("C:\\", "\\\\server\\share\\", "/home/"):
            with self.subTest(root=root):
                separator = root[-1]
                path = root + ("long-directory" + separator) * 10 + "team.jsonc"
                location = path + ":12:34:"
                detail = "Layout: " + location + " " + "x" * 250
                lines = format_error("Failed", detail).splitlines()[1:]
                self.assertEqual([line for line in lines if len(line) > MAX_ERROR_LINE], ["\t" + location])
                self.assertEqual("".join(line.removeprefix("\t") for line in lines), detail)

    def test_timestamp_in_prose_is_not_a_source_location(self):
        for path in ("/var/log/app.log", r"C:\logs\app.log"):
            with self.subTest(path=path):
                detail = path + " was rotated " + "after cleanup " * 14 + "at 10:30:00"
                lines = format_error("Notice", detail).splitlines()[1:]
                self.assertTrue(all(len(line) <= MAX_ERROR_LINE for line in lines))
                self.assertEqual("".join(line.removeprefix("\t") for line in lines), detail)

    def test_quoted_paths_with_spaces_survive_in_one_message(self):
        path = "C:\\Team Files\\" + "a" * 120
        detail = f"Could not copy '{path}.txt' to \"{path}.bak\""
        message = format_error(detail)
        self.assertIn(f"'{path}.txt'", message)
        self.assertIn(f'"{path}.bak"', message)
        self.assertEqual(message.replace("\n\t", ""), detail)

    def test_path_that_fits_moves_to_next_line_intact(self):
        path = "C:\\" + "a" * 95 + "\\team.jsonc"
        self.assertEqual(format_error("Failed", "Selected layout: " + path),
                         "Failed\n\tSelected layout: \n\t" + path)


class ErrorReportingTests(unittest.IsolatedAsyncioTestCase):
    async def test_auto_start_failure_exposes_reason_and_working_directory(self):
        pane = Pane({"id": "demo", "title": "Demo", "role": "shell", "cwd": "C:\\missing", "autoStart": True},
            asyncio.get_running_loop())
        with patch.object(startup, "start_pane", side_effect=RuntimeError("Executable missing")):
            await start_automatic([pane])
        self.assertEqual(pane.status, "failed")
        self.assertIn("Executable missing", pane.snapshot()["startError"])
        self.assertIn("C:\\missing", pane.snapshot()["startError"])

    async def test_invalid_launch_config_reports_full_path(self):
        with tempfile.TemporaryDirectory(dir=TEMP) as directory:
            path = Path(directory) / "broken.json"
            path.write_text("{broken", encoding="utf-8")
            with (patch.dict(launch_entry.os.environ, {"TERMGRID_LAUNCH_CONFIG": str(path)}),
                  patch.object(launch_entry, "app_root", return_value=Path(directory)),
                  patch("backend.error_report.report") as report):
                self.assertEqual(launch_entry.main([]), 1)
            message = report.call_args.args[0]
            self.assertIn(f"{path.resolve()}:1:2", message)

    async def test_start_reports_executable_removed_after_preflight(self):
        with tempfile.TemporaryDirectory(dir=TEMP) as directory:
            missing = Path(directory) / "removed-shell.exe"
            pane = Pane({"id": "test", "title": "Test", "role": "shell", "command": [str(missing)],
                         "cwd": directory}, asyncio.get_running_loop())
            with (
                patch.object(pane, "start") as spawn,
                self.assertRaisesRegex(RuntimeError, "Executable does not exist"),
            ):
                await start_pane(pane)
            spawn.assert_not_called()
            self.assertIsNone(pane.process)
