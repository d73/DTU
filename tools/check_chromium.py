"""Run every standalone aiChat Chromium script from the DTU checkout on Windows.

Run python -X utf8 tools/check_chromium.py with the aiChat dependencies and
Playwright in a Python 3.13 virtual environment, after playwright install chromium.
"""

import os
import re
import subprocess
import sys
import tempfile
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, contextmanager
from pathlib import Path
from threading import Event, Thread

ROOT = Path(__file__).resolve().parents[1]
CHAT = ROOT / "aiChat"
BROWSER = CHAT / "tests" / "browser"
sys.path.insert(0, str(BROWSER))

from agent_pill_order import free_ports, server


def launch(args, monitor, name, port, **options):
    if monitor is None:
        return subprocess.run(args, check=False, **options)
    with subprocess.Popen(args, **options) as child, monitor.track(name, child.pid, port):
        output, _ = child.communicate()
        return subprocess.CompletedProcess(args, child.returncode, output)


def run(script, chromium, monitor=None):
    name = script.stem
    with tempfile.TemporaryDirectory(prefix=f"{name}-") as folder, ExitStack() as stack:
        work = Path(folder)
        args = [sys.executable, "-X", "utf8", script]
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
        port = None
        if name == "voice_typing":
            # This server is a sibling of the script, not its descendant.
            ports = free_ports()
            args.append(stack.enter_context(server(work, ports)))
            port = ports[0]

        env = os.environ.copy()
        env.update(TEMP=folder, TMP=folder, AICHAT_WEB_PORT_TEST_TEMP=folder)
        env["PYTHONPATH"] = os.pathsep.join(filter(None, [str(CHAT), env.get("PYTHONPATH")]))
        result = launch(
            args, monitor, name, port, cwd=CHAT, env=env, creationflags=subprocess.CREATE_NO_WINDOW,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, encoding="utf-8", errors="replace",
        )
        if monitor and name == "windows_direct_launch":
            monitor.report_controller(work)
        if result.returncode:
            print(f"FAIL {name} ({result.returncode})\n{result.stdout}", flush=True)
            return False
        print(f"PASS {name}", flush=True)
        return True


def tcp_states():
    table = subprocess.check_output(
        ["netstat.exe", "-an", "-p", "tcp"], creationflags=subprocess.CREATE_NO_WINDOW, timeout=5,
    )
    # Strictly allow state names, never endpoints or process identifiers.
    return Counter(fields[3].decode("ascii") for line in table.splitlines()
                   if len(fields := line.split()) == 4 and fields[0] == b"TCP"
                   and re.fullmatch(rb"[A-Z_]+[12]?", fields[3]))


@contextmanager
def tcp_diagnostics():
    stop = Event()
    peak = None

    def sample():
        nonlocal peak
        try:
            counts = tcp_states()
        except (OSError, subprocess.SubprocessError):
            return None
        if counts and (peak is None or counts["TIME_WAIT"] > peak["TIME_WAIT"]):
            peak = counts
        return counts

    def monitor():
        while not stop.is_set():
            sample()
            stop.wait(5)

    thread = Thread(target=monitor, daemon=True)
    thread.start()
    try:
        yield
    finally:
        stop.set()
        thread.join()
        final = sample()
        print("IPv4 TCP final counts", dict(final) if final else "unavailable")
        print("IPv4 TCP sampled peak TIME_WAIT", peak["TIME_WAIT"] if peak else "unavailable")
        try:
            ports = subprocess.check_output(
                ["netsh.exe", "int", "ipv4", "show", "dynamicport", "tcp"],
                creationflags=subprocess.CREATE_NO_WINDOW, timeout=5,
            )
            start, count = re.findall(rb":\s*(\d+)\s*$", ports, re.MULTILINE)
            print("IPv4 TCP dynamic start", int(start), "count", int(count))
        except (OSError, subprocess.SubprocessError, ValueError):
            print("IPv4 TCP dynamic range unavailable")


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
    with ExitStack() as stack:
        monitor = None
        if os.environ.get("GITHUB_ACTIONS") == "true":
            from _support.tcp_churn import Monitor

            monitor = stack.enter_context(Monitor().running())
            stack.enter_context(tcp_diagnostics())
        pool = stack.enter_context(ThreadPoolExecutor(max_workers=4))
        passed = sum(pool.map(lambda script: run(script, chromium, monitor), scripts))
    print(f"Chromium: {passed}/{len(scripts)} passed")
    return int(passed != len(scripts))


if __name__ == "__main__":
    sys.exit(main())
