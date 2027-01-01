"""Report only allowlisted facts from a failed interactive Windows start."""

import re
import time
from contextlib import contextmanager

from .navigation import excluded_ranges, measure
from .ports import owners


@contextmanager
def tab_action(fixture, label):
    fixture.last_tab_action = (label, time.monotonic())
    try:
        yield
    finally:
        fixture.last_tab_action = None


def add_timing(error, process, action, exited):
    started = getattr(process, "control_started", None)
    if isinstance(started, (int, float)):
        error.add_note(f"control start to observed controller exit: {(exited - started) * 1000:.1f} ms")
    if action:
        label, started = action
        error.add_note(f"{label} to observed controller exit: {(exited - started) * 1000:.1f} ms")


def stderr_offset(root):
    try:
        return (root / "logs/server-startup.stderr.log").stat().st_size
    except FileNotFoundError:
        return 0
    except OSError:
        return None


def stderr_summary(root, offset):
    if offset is None:
        return "unavailable"
    path = root / "logs/server-startup.stderr.log"
    with path.open("rb") as stream:
        stream.seek(max(offset, path.stat().st_size - 8192))
        tail = stream.read(8192).decode("utf-8", "replace")
    if not tail.strip():
        return "empty"
    errors = re.findall(
        r"(?m)^(RuntimeError|OSError|PermissionError|TimeoutError|ModuleNotFoundError|ImportError|ValueError):", tail,
    )
    codes = re.findall(r"\[(?:WinError|Errno) (\d{1,5})\]", tail)
    return f"{errors[-1] if errors else 'other'} code={codes[-1] if codes else 'unknown'}"


def report(root, web, mcp, controller_exit, output, offset):
    marker = re.search(r"(?m)^fixture child=(not-spawned|running|-?[0-9]+)$", output)
    child = marker[1] if marker else "unknown"
    name = r"[A-Za-z][A-Za-z0-9_]{0,63}"
    cause = rf"(?:SocketException\([A-Za-z]{{1,64}}\)|{name})"
    chain = rf"{cause}(?:>{cause}){{0,4}}"
    records = re.findall(
        rf"(?m)^fixture (line=[0-9]+ function=[A-Za-z][A-Za-z0-9_-]{{0,63}} type={name}"
        rf"(?: inner={chain}(?:,{chain}){{0,4}})?)$", output,
    )
    trace = " | ".join(records[:5]) or "unavailable"
    ports = (web, mcp)
    held = measure(lambda: sorted(set(owners(*ports))))
    excluded = measure(lambda: [p for start, end in excluded_ranges() for p in ports if start <= p <= end])
    stderr = "not-applicable" if child == "not-spawned" else measure(lambda: stderr_summary(root, offset))
    return (f"The local aiChat server could not be started. controller={controller_exit} trace(newest-first)=[{trace}] "
            f"child={child} startup-stderr={stderr} web={web} mcp={mcp} held(port,pid)={held} excluded={excluded}")
