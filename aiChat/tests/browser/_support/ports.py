"""Windows TCP pair claims shared by the launch and server test fixtures."""

import json
import os
import socket
import subprocess
import sys
import time
import traceback
import uuid
from contextlib import contextmanager
from functools import cache

from .windows import win32api, win32event, win32job, win32process, winerror

HIDDEN = subprocess.CREATE_NO_WINDOW
CANDIDATES = range(20000, 49000, 2)

TCP_QUERY = r"""
import json
import sys
import win32api
import win32job

# The venv redirector can own Popen.pid. Put the actual WMI client in the
# parent's job before connecting so a timeout also terminates this process.
job = win32job.OpenJobObject(win32job.JOB_OBJECT_ASSIGN_PROCESS, False, sys.argv[1])
win32job.AssignProcessToJobObject(job, win32api.GetCurrentProcess())

import pythoncom
from win32com.client.dynamic import Dispatch

pythoncom.CoInitialize()
try:
    service = Dispatch("WbemScripting.SWbemLocator").ConnectServer(".", r"root\StandardCimv2")
    rows = service.ExecQuery(
        "SELECT DynamicPortRangeStartPort, DynamicPortRangeNumberOfPorts "
        "FROM MSFT_NetTCPSetting WHERE SettingName='Internet'"
    )
    print(json.dumps({"rows": [[row.DynamicPortRangeStartPort, row.DynamicPortRangeNumberOfPorts] for row in rows]}))
finally:
    pythoncom.CoUninitialize()
"""


@cache
def dynamic_ports():
    # Exclude the actual range used by other Chromium workers binding port 0.
    started = time.monotonic()
    name = f"aichat-test-tcp-{uuid.uuid4().hex}"
    job = win32job.CreateJobObject(None, name)
    with cleanup(job.Close), subprocess.Popen(
        [sys.executable, "-I", "-c", TCP_QUERY, name], creationflags=HIDDEN,
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, errors="replace",
    ) as child:
        try:
            output, stderr = child.communicate(timeout=15)
        except subprocess.TimeoutExpired as error:
            with cleanup(child.kill), cleanup(lambda: win32job.TerminateJobObject(job, 1)):
                raise TimeoutError("WMI TCP range query timed out after 15s") from error
        if child.returncode:
            elapsed = time.monotonic() - started
            raise RuntimeError(f"WMI TCP range query exited {child.returncode} after {elapsed:.3f}s: {stderr}")
    try:
        rows = json.loads(output)["rows"]
        if not isinstance(rows, list) or len(rows) != 1 or not isinstance(rows[0], list):
            raise ValueError("Expected one row")
        row = rows[0]
        start, count = row
    except (KeyError, TypeError, ValueError) as error:
        raise ValueError(f"Expected one WMI TCP range row, got {output!r}") from error
    if type(start) is not int or type(count) is not int or not 0 < start < start + count <= 65536:
        raise ValueError(f"Invalid WMI TCP range: {row!r}")
    return range(start, start + count)


def claim_pair(web):
    # Object existence is the claim. Never wait for or take ownership of the
    # mutex. NULL security attributes make the handle non-inheritable.
    try:
        handle = win32event.CreateMutex(None, False, rf"Global\aichat-test-launch-{web}")
        status = win32api.GetLastError()
    except win32api.error as error:
        if error.winerror == winerror.ERROR_ACCESS_DENIED:
            return None
        raise
    if status == winerror.ERROR_ALREADY_EXISTS:
        handle.Close()
        return None
    return handle


def _process_name(pid):
    try:
        handle = win32api.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        try:
            return os.path.basename(win32process.GetModuleFileNameEx(handle, 0))
        finally:
            handle.Close()
    except win32api.error:
        return "unknown or exited"


def owners(*ports, all_states=False):
    # -q includes sockets that have bound but have not started listening.
    table = subprocess.check_output(["netstat.exe", "-anoq", "-p", "tcp"], creationflags=HIDDEN, timeout=5)
    for line in table.splitlines():
        fields = line.split()
        if len(fields) < 5 or fields[0] != b"TCP":
            continue
        host, number = fields[1].rsplit(b":", 1)
        if not all_states and (fields[2] != b"0.0.0.0:0" or host not in (b"127.0.0.1", b"0.0.0.0")):
            continue
        port = int(number)
        if port in ports:
            yield port, int(fields[-1])


def owner_report(*ports, all_states=False):
    try:
        return ", ".join(f"port {port} taken by PID {pid} ({_process_name(pid)})"
                         for port, pid in owners(*ports, all_states=all_states)) or "no TCP owner observed"
    except Exception as exc:  # noqa: BLE001 - diagnostics must preserve the original failure
        return f"listener lookup failed ({type(exc).__name__})"


@contextmanager
def observe_ports(*ports):
    try:
        yield
    except Exception as exc:
        exc.add_note(f"Fixture ports {ports}: {owner_report(*ports)}")
        raise


def available(web, mcp):
    with socket.socket() as first, socket.socket() as second:
        for listener in (first, second):
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        try:
            first.bind(("0.0.0.0", web))
            second.bind(("127.0.0.1", mcp))
        except OSError as error:
            if error.winerror not in (10013, 10048):  # excluded or in use
                raise
            return False
        return True


def free_ports(candidates=CANDIDATES, *, dynamic=None):
    if dynamic is None:
        dynamic = dynamic_ports()
    for web in candidates:
        mcp = web + 1
        if web in dynamic or mcp in dynamic:
            continue
        handle = claim_pair(web)
        if handle is None:
            continue
        try:
            if available(web, mcp):
                return web, mcp, handle
        except BaseException:
            with cleanup(handle.Close):
                raise
        handle.Close()
    raise AssertionError("No available non-dynamic launch port pair")


@contextmanager
def cleanup(callback, process=None):
    """Run teardown normally, retaining any earlier exception as primary."""
    args = () if process is None else (process,)
    try:
        yield
    except BaseException as original:
        try:
            output = callback(*args)
        except BaseException as secondary:  # noqa: BLE001 - retain any teardown failure on the original
            original.add_note("Cleanup failed:\n" + "".join(traceback.format_exception(secondary, chain=False)))
        else:
            if process is not None:
                original.add_note(f"Controller returncode={process.returncode}, output={output!r}")
        raise
    else:
        callback(*args)
