"""Launchers, repair and CI must install with the same runtime constraints."""

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from aichat.server import run

from tools import build_release

ROOT = Path(__file__).resolve().parents[1]


class LauncherConstraintsTests(unittest.TestCase):
    def test_runtime_installs_share_constraints(self):
        installs = [
            (ROOT / "windows" / name, "tools/")
            for name in ("launcher.bat", "start_team.bat", "server_ctl.ps1")
        ]
        installs.append((ROOT / ".github/workflows/checks.yml", "tools/"))
        if (ROOT.parent / "TermGrid").is_dir():
            workflow = ROOT.parent / ".github/workflows/dtu.yml"
            installs.extend([(workflow, "tools/"), (workflow, "aiChat/tools/")])

        for path, prefix in installs:
            with self.subTest(path=path, prefix=prefix):
                commands = [
                    line.split() for line in path.read_text("utf-8").splitlines()
                    if "pip install" in line and f"-r {prefix}requirements.txt" in line
                ]
                self.assertTrue(commands, "Missing runtime install command")
                for args in commands:
                    if path.parent == ROOT / "windows":
                        self.check_release_inputs(args)
                    self.assertIn("-c", args)
                    self.assertEqual(args[args.index("-c") + 1], f"{prefix}constraints.txt")
        self.assertTrue((ROOT / "tools/constraints.txt").is_file())
        self.assertFalse((ROOT / "tests/constraints.txt").exists())

    def test_unix_bootstrap_and_repair_share_constraints(self):
        scripts = sorted((ROOT / "macos-linux").glob("*.sh"))
        self.assertTrue(scripts)
        for script in scripts:
            commands = [
                line.split() for line in script.read_text("utf-8").splitlines()
                if line.strip().startswith(".venv/bin/python -m pip install ")
            ]
            with self.subTest(script=script.name):
                self.assertIn(script.relative_to(ROOT).as_posix(), build_release.DISTRIBUTION)
                self.assertEqual(len(commands), 2)
            for index, args in enumerate(commands):
                with self.subTest(script=script.name, install=index):
                    self.assertEqual(args[args.index("-r") + 1], "tools/requirements.txt")
                    self.assertIn("-c", args)
                    self.assertEqual(args[args.index("-c") + 1], "tools/constraints.txt")
                    self.check_release_inputs(args)

    def test_interactive_repair_uses_shipped_constraints(self):
        self.assertIn("aichat/server/run.py", build_release.DISTRIBUTION)
        results = [subprocess.CompletedProcess([], code, stdout=b"") for code in (1, 0, 0)]
        with tempfile.TemporaryDirectory() as scratch, patch(
            "aichat.common.subprocess_helpers.run_hidden", side_effect=results
        ) as invoke:
            run.check_interactive_dependencies(Path(scratch))
        probe, repair, recheck = invoke.call_args_list
        self.assertEqual(probe.args, recheck.args)
        args = repair.args[0]
        self.assertEqual(args, [
            sys.executable, "-m", "pip", "install", "--no-input", "--quiet",
            "-r", str(ROOT / "tools/requirements.txt"), "-c", str(ROOT / "tools/constraints.txt"),
        ])
        self.check_release_inputs(args)

    def check_release_inputs(self, args):
        for index, arg in enumerate(args):
            if arg in ("-r", "-c"):
                target = (ROOT / args[index + 1]).relative_to(ROOT).as_posix()
                self.assertTrue(target in build_release.DISTRIBUTION, f"Not shipped: {target}")
                self.assertTrue((ROOT / target).is_file(), target)
