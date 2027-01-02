"""Attach one address-free Windows TCP snapshot to a failed Chromium navigation."""

import os
import re
import runpy
import socket
import subprocess
import sys
from collections import Counter
from functools import wraps
from pathlib import Path


def netsh(*args):
    return subprocess.check_output(
        ["netsh.exe", "int", "ipv4", "show", *args],
        creationflags=subprocess.CREATE_NO_WINDOW, stderr=subprocess.DEVNULL, timeout=5,
    )


def excluded_ranges():
    output = netsh("excludedportrange", "protocol=tcp")
    # Never forward command output. Parse only complete numeric range rows.
    if not re.search(rb"^-+[ \t]+-+[ \t]*\r?$", output, re.MULTILINE):
        raise ValueError("Unknown range format")
    ranges = re.findall(rb"^[ \t]*(\d+)[ \t]+(\d+)[ \t]*\*?[ \t]*\r?$", output, re.MULTILINE)
    return [(int(start), int(end)) for start, end in ranges]


def dynamic_range():
    start, count = re.findall(rb":[ \t]*(\d+)[ \t]*\r?$", netsh("dynamicport", "tcp"), re.MULTILINE)
    return {"start": int(start), "count": int(count)}


def tcp_summary():
    import psutil

    states = {socket.AF_INET: Counter(), socket.AF_INET6: Counter()}
    owners = Counter()
    for row in psutil.net_connections(kind="tcp"):
        states[row.family][row.status] += 1
        # PID zero is common for TIME_WAIT, not an owning application.
        if row.pid:
            owners[row.pid] += 1
    top = []
    for pid, count in owners.most_common(5):
        try:
            name = psutil.Process(pid).name()
        except psutil.Error:
            name = "unavailable"
        top.append((name, pid, count))
    return {"IPv4": dict(states[socket.AF_INET]), "IPv6": dict(states[socket.AF_INET6]),
            "top5_name_pid_rows": top}


def handle_totals():
    import psutil

    counts = {"chrome.exe": 0, "python.exe": 0, "chrome-headless-shell.exe": 0, "headless_shell.exe": 0}
    skipped = 0
    for process in psutil.process_iter():
        try:
            name = process.name().lower()
            if name in counts:
                counts[name] += process.num_handles()
        except psutil.Error:
            skipped += 1
    return {**counts, "inaccessible_or_exited": skipped}


def measure(probe):
    try:
        return probe()
    except Exception:  # noqa: BLE001 - preserve the navigation error and omit private tool output.
        return "unavailable"


def snapshot(label="ERR_NO_BUFFER_SPACE", *, counts_only=False):
    if counts_only:
        def counts():
            tcp = tcp_summary()
            ipv4, ipv6 = tcp["IPv4"], tcp["IPv6"]
            handles = handle_totals()
            skipped = handles.pop("inaccessible_or_exited")
            return (f"tcp4={sum(ipv4.values())} tcp6={sum(ipv6.values())} "
                    f"time_wait={ipv4.get('TIME_WAIT', 0) + ipv6.get('TIME_WAIT', 0)} "
                    f"browser_python_handles={sum(handles.values())} skipped={skipped}")

        return measure(counts)

    return (f"{label} TCP {measure(tcp_summary)} handles {measure(handle_totals)} "
            f"IPv4 excluded {measure(excluded_ranges)} dynamic {measure(dynamic_range)}")


def diagnose(goto):
    @wraps(goto)
    def navigate(*args, **kwargs):
        try:
            return goto(*args, **kwargs)
        except Exception as exc:
            if re.match(r"^(?:Page\.goto: )?net::ERR_NO_BUFFER_SPACE\b", str(exc)):
                exc.add_note(measure(snapshot))
            raise

    return navigate


def main():
    # Keep the original script's argv and sibling imports. Patch this child only.
    sys.argv.pop(0)
    script = Path(sys.argv[0])
    sys.path[0] = str(script.parent)
    from playwright.sync_api import Page

    if "DTU_CHURN" in os.environ:
        from _support.churn import http_requests

        http_requests()
    Page.goto = diagnose(Page.goto)
    runpy.run_path(str(script), run_name="__main__")


if __name__ == "__main__":
    main()
