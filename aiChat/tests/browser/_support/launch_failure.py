"""Report only allowlisted facts from a failed interactive PowerShell start."""

import re
import subprocess

from .ports import owners


def excluded_ranges():
    output = subprocess.check_output(
        ["netsh.exe", "int", "ipv4", "show", "excludedportrange", "protocol=tcp"],
        creationflags=subprocess.CREATE_NO_WINDOW, stderr=subprocess.DEVNULL, timeout=5,
    )
    if not re.search(rb"^-+[ \t]+-+[ \t]*\r?$", output, re.MULTILINE):
        raise ValueError("Unknown range format")
    ranges = re.findall(rb"^[ \t]*(\d+)[ \t]+(\d+)[ \t]*\*?[ \t]*\r?$", output, re.MULTILINE)
    return [(int(start), int(end)) for start, end in ranges]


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


def measure(probe):
    try:
        return probe()
    except Exception:  # noqa: BLE001 - diagnostics must never replace the original failure or leak command output.
        return "unavailable"


def report(root, web, mcp, controller_exit, output, offset):
    marker = re.search(r"(?m)^fixture child=(not-spawned|running|-?[0-9]+)$", output)
    child = marker[1] if marker else "unknown"
    records = re.findall(
        r"(?m)^fixture (line=[0-9]+ function=[A-Za-z][A-Za-z0-9_-]{0,63} type=[A-Za-z][A-Za-z0-9_]{0,63})$", output,
    )
    trace = " | ".join(records[:5]) or "unavailable"
    ports = (web, mcp)
    held = measure(lambda: sorted(set(owners(*ports))))
    excluded = measure(lambda: [p for start, end in excluded_ranges() for p in ports if start <= p <= end])
    stderr = "not-applicable" if child == "not-spawned" else measure(lambda: stderr_summary(root, offset))
    return (f"The local aiChat server could not be started. controller={controller_exit} trace(newest-first)=[{trace}] "
            f"child={child} startup-stderr={stderr} web={web} mcp={mcp} held(port,pid)={held} excluded={excluded}")
