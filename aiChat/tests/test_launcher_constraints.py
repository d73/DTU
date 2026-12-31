"""Windows setup and CI must install with the same runtime constraints."""

import unittest
from pathlib import Path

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

    def check_release_inputs(self, args):
        for index, arg in enumerate(args):
            if arg in ("-r", "-c"):
                target = args[index + 1]
                self.assertTrue(target in build_release.DISTRIBUTION, f"Not shipped: {target}")
                self.assertTrue((ROOT / target).is_file(), target)
