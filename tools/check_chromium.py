"""Run every standalone aiChat Chromium script from the DTU checkout on Windows.

Run python -X utf8 tools/check_chromium.py with the aiChat dependencies and
Playwright in a Python 3.13 virtual environment, after playwright install chromium.
"""

import os
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CHAT = ROOT / "aiChat"
BROWSER = CHAT / "tests" / "browser"
sys.path.insert(0, str(BROWSER))

from agent_pill_order import free_ports, server


def run(script, chromium):
    name = script.stem
    with tempfile.TemporaryDirectory(prefix=f"{name}-") as folder, ExitStack() as stack:
        work = Path(folder)
        args = [sys.executable, "-X", "utf8", BROWSER / "_support/navigation.py", script]
        if name in {"decision_job_closure", "chat_composer", "chat_timeline", "system_channel", "system_row_layout"}:
            args.extend(["--scratch", work])
        if name in {"web_port_settings", "configured_role_picker", "wrapper_startup_role", "help_guide", "role_mentions"}:
            args.extend(["--work-dir", work])
        if name == "help_guide":
            args.extend(["--screenshots", work])
        if name in {"markdown_render", "system_channel"}:
            args.extend(["--browser", chromium])
        if name in {"windows_fast_launch", "windows_direct_launch"}:
            args.append(work)
        if name == "windows_direct_launch":
            # Exercise cold paint once. Standalone acceptance still measures five starts.
            args.extend(["--runs", "1"])
        if name == "termgrid_inbox":
            args.append(ROOT / "TermGrid")
        if name == "voice_typing":
            args.append(stack.enter_context(server(work, free_ports())))

        env = os.environ.copy()
        env.update(TEMP=folder, TMP=folder, AICHAT_WEB_PORT_TEST_TEMP=folder)
        env["PYTHONPATH"] = os.pathsep.join(filter(None, [str(CHAT), env.get("PYTHONPATH")]))
        result = subprocess.run(
            args, cwd=CHAT, env=env, creationflags=subprocess.CREATE_NO_WINDOW,
            check=False,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, encoding="utf-8", errors="replace",
        )
        if result.returncode:
            print(f"FAIL {name} ({result.returncode})\n{result.stdout}", flush=True)
            return False
        print(f"PASS {name}", flush=True)
        return True


def main():
    if sys.platform != "win32" or sys.prefix == sys.base_prefix:
        raise SystemExit("The Windows launcher and port restart tests require a Windows virtual environment.")
    from _support.ports import owner_report
    from playwright.sync_api import sync_playwright

    print("TCP 49903 (outside fixture range):", owner_report(49903, all_states=True), flush=True)

    scripts = sorted(BROWSER.glob("*.py"))
    if len(scripts) < 49:
        raise SystemExit(f"Incomplete browser suite ({len(scripts)} scripts)")
    with sync_playwright() as playwright:
        chromium = playwright.chromium.executable_path
    # Start the longer launcher fixtures early. Each test owns its process and scratch directory.
    scripts.sort(key=lambda path: not path.stem.startswith("windows_"))
    with ThreadPoolExecutor(max_workers=4) as pool:
        passed = sum(pool.map(lambda script: run(script, chromium), scripts))
    if os.environ.get("GITHUB_ACTIONS") == "true":
        from _support.navigation import dynamic_range, excluded_ranges, measure

        print("IPv4 TCP excluded", measure(excluded_ranges), "dynamic", measure(dynamic_range))
    print(f"Chromium: {passed}/{len(scripts)} passed")
    return int(passed != len(scripts))


if __name__ == "__main__":
    sys.exit(main())
