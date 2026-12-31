"""Exercise the agent-pill order in Chromium against a disposable aiChat server."""

import argparse
import json
import os
import re
import socket
import subprocess
import sys
import time
from collections import deque
from contextlib import ExitStack, closing, contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from urllib.error import URLError
from urllib.request import Request, urlopen

from _support import usage

if os.name == "nt":
    from _support import ports as windows_ports

try:
    from playwright.sync_api import expect, sync_playwright
except ModuleNotFoundError:  # Allow server() teardown unit tests without Playwright.
    expect = sync_playwright = None

ROOT = Path(__file__).resolve().parents[2]

_CREATE_SUSPENDED = 0x00000004
_JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000
_JOB_OBJECT_BASIC_ACCOUNTING_INFORMATION = 1
_JOB_OBJECT_BASIC_PROCESS_ID_LIST = 3
_JOB_OBJECT_ASSOCIATE_COMPLETION_PORT_INFORMATION = 7
_JOB_OBJECT_EXTENDED_LIMIT_INFORMATION = 9
_JOB_OBJECT_MSG_ACTIVE_PROCESS_ZERO = 4
_JOB_OBJECT_MSG_NEW_PROCESS = 6
_TH32CS_SNAPPROCESS = 0x00000002
_TH32CS_SNAPTHREAD = 0x00000004
_THREAD_SUSPEND_RESUME = 0x0002
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_ERROR_ACCESS_DENIED = 5
_ERROR_INVALID_PARAMETER = 87
_ERROR_MORE_DATA = 234
_ERROR_WAIT_TIMEOUT = 258
_MAX_PATH = 260


def _win32_job_api():
    import ctypes
    from ctypes import wintypes as wt

    class _IO_COUNTERS(ctypes.Structure):
        _fields_ = [
            ("ReadOperationCount", ctypes.c_ulonglong),
            ("WriteOperationCount", ctypes.c_ulonglong),
            ("OtherOperationCount", ctypes.c_ulonglong),
            ("ReadTransferCount", ctypes.c_ulonglong),
            ("WriteTransferCount", ctypes.c_ulonglong),
            ("OtherTransferCount", ctypes.c_ulonglong),
        ]

    class _JOBOBJECT_BASIC_ACCOUNTING_INFORMATION(ctypes.Structure):
        _fields_ = [
            ("TotalUserTime", wt.LARGE_INTEGER),
            ("TotalKernelTime", wt.LARGE_INTEGER),
            ("ThisPeriodTotalUserTime", wt.LARGE_INTEGER),
            ("ThisPeriodTotalKernelTime", wt.LARGE_INTEGER),
            ("TotalPageFaultCount", wt.DWORD),
            ("TotalProcesses", wt.DWORD),
            ("ActiveProcesses", wt.DWORD),
            ("TotalTerminatedProcesses", wt.DWORD),
        ]

    class _JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
        _fields_ = [
            ("PerProcessUserTimeLimit", wt.LARGE_INTEGER),
            ("PerJobUserTimeLimit", wt.LARGE_INTEGER),
            ("LimitFlags", wt.DWORD),
            ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t),
            ("ActiveProcessLimit", wt.DWORD),
            ("Affinity", ctypes.c_size_t),
            ("PriorityClass", wt.DWORD),
            ("SchedulingClass", wt.DWORD),
        ]

    class _JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
        _fields_ = [
            ("BasicLimitInformation", _JOBOBJECT_BASIC_LIMIT_INFORMATION),
            ("IoInfo", _IO_COUNTERS),
            ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        ]

    class _JOBOBJECT_ASSOCIATE_COMPLETION_PORT(ctypes.Structure):
        _fields_ = [
            ("CompletionKey", ctypes.c_void_p),
            ("CompletionPort", wt.HANDLE),
        ]

    class _THREADENTRY32(ctypes.Structure):
        _fields_ = [
            ("dwSize", wt.DWORD),
            ("cntUsage", wt.DWORD),
            ("th32ThreadID", wt.DWORD),
            ("th32OwnerProcessID", wt.DWORD),
            ("tpBasePri", wt.LONG),
            ("tpDeltaPri", wt.LONG),
            ("dwFlags", wt.DWORD),
        ]

    class _PROCESSENTRY32W(ctypes.Structure):
        _fields_ = [
            ("dwSize", wt.DWORD),
            ("cntUsage", wt.DWORD),
            ("th32ProcessID", wt.DWORD),
            ("th32DefaultHeapID", ctypes.c_size_t),
            ("th32ModuleID", wt.DWORD),
            ("cntThreads", wt.DWORD),
            ("th32ParentProcessID", wt.DWORD),
            ("pcPriClassBase", wt.LONG),
            ("dwFlags", wt.DWORD),
            ("szExeFile", ctypes.c_wchar * _MAX_PATH),
        ]

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateJobObjectW.argtypes = [wt.LPVOID, wt.LPCWSTR]
    kernel32.CreateJobObjectW.restype = wt.HANDLE
    kernel32.SetInformationJobObject.argtypes = [wt.HANDLE, ctypes.c_int, wt.LPVOID, wt.DWORD]
    kernel32.SetInformationJobObject.restype = wt.BOOL
    kernel32.QueryInformationJobObject.argtypes = [wt.HANDLE, ctypes.c_int, wt.LPVOID, wt.DWORD, ctypes.POINTER(wt.DWORD)]
    kernel32.QueryInformationJobObject.restype = wt.BOOL
    kernel32.AssignProcessToJobObject.argtypes = [wt.HANDLE, wt.HANDLE]
    kernel32.AssignProcessToJobObject.restype = wt.BOOL
    kernel32.IsProcessInJob.argtypes = [wt.HANDLE, wt.HANDLE, ctypes.POINTER(wt.BOOL)]
    kernel32.IsProcessInJob.restype = wt.BOOL
    kernel32.TerminateJobObject.argtypes = [wt.HANDLE, wt.UINT]
    kernel32.TerminateJobObject.restype = wt.BOOL
    kernel32.CreateIoCompletionPort.argtypes = [wt.HANDLE, wt.HANDLE, ctypes.c_void_p, wt.DWORD]
    kernel32.CreateIoCompletionPort.restype = wt.HANDLE
    kernel32.GetQueuedCompletionStatus.argtypes = [
        wt.HANDLE, ctypes.POINTER(wt.DWORD), ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(ctypes.c_void_p), wt.DWORD,
    ]
    kernel32.GetQueuedCompletionStatus.restype = wt.BOOL
    kernel32.CreateToolhelp32Snapshot.argtypes = [wt.DWORD, wt.DWORD]
    kernel32.CreateToolhelp32Snapshot.restype = wt.HANDLE
    kernel32.Thread32First.argtypes = [wt.HANDLE, ctypes.POINTER(_THREADENTRY32)]
    kernel32.Thread32First.restype = wt.BOOL
    kernel32.Thread32Next.argtypes = [wt.HANDLE, ctypes.POINTER(_THREADENTRY32)]
    kernel32.Thread32Next.restype = wt.BOOL
    kernel32.OpenThread.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
    kernel32.OpenThread.restype = wt.HANDLE
    kernel32.ResumeThread.argtypes = [wt.HANDLE]
    kernel32.ResumeThread.restype = wt.DWORD
    kernel32.Process32FirstW.argtypes = [wt.HANDLE, ctypes.POINTER(_PROCESSENTRY32W)]
    kernel32.Process32FirstW.restype = wt.BOOL
    kernel32.Process32NextW.argtypes = [wt.HANDLE, ctypes.POINTER(_PROCESSENTRY32W)]
    kernel32.Process32NextW.restype = wt.BOOL
    return (
        ctypes,
        wt,
        kernel32,
        _JOBOBJECT_BASIC_ACCOUNTING_INFORMATION,
        _JOBOBJECT_EXTENDED_LIMIT_INFORMATION,
        _JOBOBJECT_ASSOCIATE_COMPLETION_PORT,
        _THREADENTRY32,
        _PROCESSENTRY32W,
    )


class _WindowsServerJob:
    """Contain a Windows server process tree in a private job and wait via IOCP."""

    def __init__(self):
        import _winapi

        (
            self._ctypes,
            self._wt,
            self._k32,
            self._basic_accounting_cls,
            extended_limit_cls,
            assoc_port_cls,
            self._thread_entry_cls,
            self._process_entry_cls,
        ) = _win32_job_api()
        self._winapi = _winapi
        self.job = None
        self.port = None
        self._invalid_handle = self._ctypes.c_void_p(-1).value
        try:
            job = self._k32.CreateJobObjectW(None, None)
            if not job:
                raise self._ctypes.WinError(self._ctypes.get_last_error())
            self.job = job
            limits = extended_limit_cls()
            # Keep nested jobs strict (no breakaway) so every orphaned descendant stays contained.
            limits.BasicLimitInformation.LimitFlags = _JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            if not self._k32.SetInformationJobObject(
                self.job, _JOB_OBJECT_EXTENDED_LIMIT_INFORMATION, self._ctypes.byref(limits), self._ctypes.sizeof(limits),
            ):
                raise self._ctypes.WinError(self._ctypes.get_last_error())
            port = self._k32.CreateIoCompletionPort(self._wt.HANDLE(-1), None, 0, 1)
            if not port:
                raise self._ctypes.WinError(self._ctypes.get_last_error())
            self.port = port
            assoc = assoc_port_cls(CompletionKey=1, CompletionPort=self.port)
            if not self._k32.SetInformationJobObject(
                self.job, _JOB_OBJECT_ASSOCIATE_COMPLETION_PORT_INFORMATION,
                self._ctypes.byref(assoc), self._ctypes.sizeof(assoc),
            ):
                raise self._ctypes.WinError(self._ctypes.get_last_error())
        except BaseException:
            self.close()
            raise

    def assign_and_resume(self, process):
        if not self._k32.AssignProcessToJobObject(self.job, int(process._handle)):
            raise self._ctypes.WinError(self._ctypes.get_last_error())
        self._resume_threads(process.pid)

    def _resume_threads(self, pid):
        snap = self._k32.CreateToolhelp32Snapshot(_TH32CS_SNAPTHREAD, 0)
        if snap == self._invalid_handle:
            raise self._ctypes.WinError(self._ctypes.get_last_error())
        resumed = 0
        try:
            entry = self._thread_entry_cls()
            entry.dwSize = self._ctypes.sizeof(entry)
            if not self._k32.Thread32First(snap, self._ctypes.byref(entry)):
                raise self._ctypes.WinError(self._ctypes.get_last_error())
            while True:
                if entry.th32OwnerProcessID == pid:
                    thread = self._k32.OpenThread(_THREAD_SUSPEND_RESUME, False, entry.th32ThreadID)
                    if not thread:
                        raise self._ctypes.WinError(self._ctypes.get_last_error())
                    try:
                        if self._k32.ResumeThread(thread) == 0xFFFFFFFF:
                            raise self._ctypes.WinError(self._ctypes.get_last_error())
                        resumed += 1
                    finally:
                        self._winapi.CloseHandle(thread)
                if not self._k32.Thread32Next(snap, self._ctypes.byref(entry)):
                    break
        finally:
            self._winapi.CloseHandle(snap)
        if resumed == 0:
            raise RuntimeError(f"No suspended thread found for server PID {pid}")

    def active_processes(self):
        info = self._basic_accounting_cls()
        if not self._k32.QueryInformationJobObject(
            self.job, _JOB_OBJECT_BASIC_ACCOUNTING_INFORMATION,
            self._ctypes.byref(info), self._ctypes.sizeof(info), None,
        ):
            raise self._ctypes.WinError(self._ctypes.get_last_error())
        return int(info.ActiveProcesses)

    def _process_ids(self):
        capacity = 64
        while True:
            class _ProcessIdList(self._ctypes.Structure):
                _fields_ = (
                    ("NumberOfAssignedProcesses", self._wt.DWORD),
                    ("NumberOfProcessIdsInList", self._wt.DWORD),
                    ("ProcessIdList", self._ctypes.c_size_t * capacity),
                )

            buf = _ProcessIdList()
            ok = self._k32.QueryInformationJobObject(
                self.job, _JOB_OBJECT_BASIC_PROCESS_ID_LIST,
                self._ctypes.byref(buf), self._ctypes.sizeof(buf), None,
            )
            if ok:
                return [int(buf.ProcessIdList[i]) for i in range(buf.NumberOfProcessIdsInList)]
            err = self._ctypes.get_last_error()
            if err == _ERROR_MORE_DATA and capacity < 65536:
                capacity = max(capacity * 2, int(buf.NumberOfAssignedProcesses))
                continue
            raise self._ctypes.WinError(err)

    def _process_names(self):
        snap = self._k32.CreateToolhelp32Snapshot(_TH32CS_SNAPPROCESS, 0)
        if snap == self._invalid_handle:
            return {}
        names = {}
        try:
            entry = self._process_entry_cls()
            entry.dwSize = self._ctypes.sizeof(entry)
            if self._k32.Process32FirstW(snap, self._ctypes.byref(entry)):
                while True:
                    names[int(entry.th32ProcessID)] = entry.szExeFile
                    if not self._k32.Process32NextW(snap, self._ctypes.byref(entry)):
                        break
        finally:
            self._winapi.CloseHandle(snap)
        return names

    def _pin_process(self, stack, handles, pid):
        if pid in handles or pid <= 0:
            return
        try:
            handle = self._winapi.OpenProcess(
                _PROCESS_QUERY_LIMITED_INFORMATION | self._winapi.SYNCHRONIZE, False, pid,
            )
        except OSError as error:
            # 87: PID already exited. 5: PID reused by a higher-privilege process outside this job.
            if error.winerror in (_ERROR_INVALID_PARAMETER, _ERROR_ACCESS_DENIED):
                return
            raise
        try:
            in_job = self._wt.BOOL()
            if not self._k32.IsProcessInJob(handle, self.job, self._ctypes.byref(in_job)):
                raise self._ctypes.WinError(self._ctypes.get_last_error())
            if not in_job.value:
                self._winapi.CloseHandle(handle)
                return
        except BaseException:
            self._winapi.CloseHandle(handle)
            raise
        stack.callback(self._winapi.CloseHandle, handle)
        handles[pid] = handle

    def _timeout_message(self, pids=None):
        pids = self._process_ids() if pids is None else list(pids)
        if pids:
            names = self._process_names()
            summary = ", ".join(f"{pid} ({names.get(pid, 'unknown')})" for pid in pids)
            return f"Server job processes still active after teardown: {summary}"
        return f"Server job still reports {self.active_processes()} active processes after teardown"

    def terminate_and_wait(self, timeout=8):
        deadline = time.monotonic() + timeout
        with ExitStack() as stack:
            handles = {}
            # Pin every process before TerminateJobObject: on Windows, TerminateJobObject
            # can drop ActiveProcesses to 0 before terminated processes finish kernel
            # teardown and release open file/directory handles.
            for pid in self._process_ids():
                self._pin_process(stack, handles, pid)
            if not self._k32.TerminateJobObject(self.job, 1):
                raise self._ctypes.WinError(self._ctypes.get_last_error())
            for pid in self._process_ids():
                self._pin_process(stack, handles, pid)

            msg_id = self._wt.DWORD()
            key = self._ctypes.c_void_p()
            overlapped = self._ctypes.c_void_p()
            while self.active_processes() > 0:
                remaining_ms = max(0, int((deadline - time.monotonic()) * 1000))
                if remaining_ms == 0:
                    raise TimeoutError(self._timeout_message())
                ok = self._k32.GetQueuedCompletionStatus(
                    self.port, self._ctypes.byref(msg_id), self._ctypes.byref(key),
                    self._ctypes.byref(overlapped), remaining_ms,
                )
                if not ok:
                    err = self._ctypes.get_last_error()
                    if err == _ERROR_WAIT_TIMEOUT:
                        if self.active_processes() == 0:
                            break
                        raise TimeoutError(self._timeout_message())
                    raise self._ctypes.WinError(err)
                if msg_id.value == _JOB_OBJECT_MSG_NEW_PROCESS and overlapped.value:
                    self._pin_process(stack, handles, int(overlapped.value))
                elif msg_id.value == _JOB_OBJECT_MSG_ACTIVE_PROCESS_ZERO and self.active_processes() == 0:
                    break

            # Drain any already-queued NEW_PROCESS notices without blocking so late
            # spawns right before TerminateJobObject are waited on too.
            while self._k32.GetQueuedCompletionStatus(
                self.port, self._ctypes.byref(msg_id), self._ctypes.byref(key),
                self._ctypes.byref(overlapped), 0,
            ):
                if msg_id.value == _JOB_OBJECT_MSG_NEW_PROCESS and overlapped.value:
                    self._pin_process(stack, handles, int(overlapped.value))
            err = self._ctypes.get_last_error()
            if err != _ERROR_WAIT_TIMEOUT:
                raise self._ctypes.WinError(err)

            for handle in handles.values():
                remaining_ms = max(0, int((deadline - time.monotonic()) * 1000))
                self._winapi.WaitForSingleObject(handle, remaining_ms)
            alive = [
                pid for pid, handle in handles.items()
                if self._winapi.WaitForSingleObject(handle, 0) != self._winapi.WAIT_OBJECT_0
            ]
            if alive:
                raise TimeoutError(self._timeout_message(alive))

    def close(self):
        port, self.port = self.port, None
        job, self.job = self.job, None
        try:
            if port is not None:
                self._winapi.CloseHandle(port)
        finally:
            if job is not None:
                self._winapi.CloseHandle(job)


# A script can restart the server with the same list after the server context
# exits. Hold claims for the process lifetime, including those gaps.
_claims = {}
_pending = {}


def _reserve(pair):
    web, mcp, handle = windows_ports.free_ports()
    pair[:] = [web, mcp]
    _claims[web] = handle


def free_ports():
    if os.name == "nt":
        pair = []
        _reserve(pair)
        _pending[pair[0]] = pair
        return pair
    with ExitStack() as stack:
        listeners = [stack.enter_context(closing(socket.socket())) for _ in range(2)]
        for listener in listeners:
            listener.bind(("127.0.0.1", 0))
        return [listener.getsockname()[1] for listener in listeners]


@contextmanager
def server(directory, ports, *, root=None, access_log=None):
    root = ROOT if root is None else root
    # Only reselect before the first dispatch. Changing origin at restart
    # would invalidate browser storage and reconnection tests.
    if os.name == "nt" and _pending.get(ports[0]) is ports:
        web, http = ports
        del _pending[web]
        if not windows_ports.available(web, http):
            _claims.pop(web).Close()
            _reserve(ports)
    web, http = ports
    url = f"http://127.0.0.1:{web}"
    # A Windows venv launches a child interpreter, and the server can spawn
    # descendants that outlive their immediate parent. Drain both the job and
    # stdout to EOF before removing the fixture.
    output = deque(maxlen=200)
    env = None if access_log is None else {**os.environ, "AICHAT_LOG_LEVEL": "info"}
    job = _WindowsServerJob() if os.name == "nt" else None
    creationflags = (subprocess.CREATE_NO_WINDOW | _CREATE_SUSPENDED) if job is not None else 0
    try:
        with usage.checked(directory), subprocess.Popen([
            sys.executable, usage.__file__, str(directory.resolve()), str(root / "scripts/run.py"), "--port", str(web),
            "--mcp-http-port", str(http),
            "--data-dir", str(directory / "data"), "--upload-dir", str(directory / "uploads"),
        ], cwd=root, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                encoding="utf-8", errors="replace", creationflags=creationflags) as process:
            if job is not None:
                try:
                    job.assign_and_resume(process)
                except BaseException as exc:
                    process.kill()
                    try:
                        job.terminate_and_wait(timeout=8)
                    except OSError as cleanup_exc:
                        exc.add_note(f"Server job cleanup after launch failure: {cleanup_exc}")
                    raise

            def drain():
                for line in process.stdout:
                    output.append(line)
                    if access_log is not None:
                        match = re.search(r'"GET (/static/[^? ]+\.js)(?:\?[^ ]*)? HTTP/[^"]+" (\d{3})', line)
                        if match:
                            access_log.append(match.groups())

            reader = Thread(target=drain, daemon=True)
            reader.start()
            primary_error = None
            try:
                deadline = time.monotonic() + 15
                while time.monotonic() < deadline and process.poll() is None:
                    try:
                        with urlopen(url, timeout=1):
                            break
                    except (URLError, TimeoutError):
                        time.sleep(0.1)
                else:
                    raise RuntimeError("Server startup failed: " + "".join(tuple(output)))
                yield url
            except BaseException as exc:
                primary_error = exc
                raise
            finally:
                teardown_deadline = time.monotonic() + 8
                teardown_errors = []
                try:
                    if job is not None:
                        job.terminate_and_wait(timeout=max(0.0, teardown_deadline - time.monotonic()))
                    elif process.poll() is None:
                        process.terminate()
                except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
                    teardown_errors.append(exc)
                try:
                    try:
                        process.wait(timeout=max(0.0, teardown_deadline - time.monotonic()))
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait(timeout=1)
                except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
                    teardown_errors.append(exc)
                try:
                    reader.join(timeout=max(0.0, teardown_deadline - time.monotonic()))
                    if reader.is_alive():
                        raise RuntimeError("Server output stream remained open after shutdown")
                except (OSError, RuntimeError) as exc:
                    teardown_errors.append(exc)
                if teardown_errors:
                    if primary_error is not None:
                        for exc in teardown_errors:
                            primary_error.add_note(f"Server teardown failed: {exc}")
                    else:
                        first, *rest = teardown_errors
                        for extra in rest:
                            first.add_note(f"Additional server teardown failure: {extra}")
                        raise first
    finally:
        if job is not None:
            job.close()


def post(url, route, payload, headers=None):
    headers = {"Content-Type": "application/json", **(headers or {})}
    with urlopen(Request(url + route, data=json.dumps(payload).encode(), headers=headers), timeout=5) as response:
        return json.load(response)


def register(url, name, label):
    return post(url, "/api/register", {"base": "codex", "name": name, "label": label})


def heartbeat(url, agent, name=None):
    post(url, f"/api/heartbeat/{name or agent['name']}", {},
         {"Authorization": f"Bearer {agent['token']}"})


def check_order(page, lower, upper=None):
    page.wait_for_function("""([lower, upper]) => {
        const ids = selector => [...document.querySelectorAll(selector)].map(pill => pill.dataset.agent);
        const names = ids('#mention-toggles .mention-toggle');
        return JSON.stringify(names) === JSON.stringify(lower)
            && JSON.stringify(ids('#agent-status .status-pill')) === JSON.stringify(upper);
    }""", arg=[lower, lower if upper is None else upper])


def wait_for_preview_grip(page, source_box, down, pointer):
    page.wait_for_function("""([source, down, pointer]) => {
        const preview = document.querySelector('.reorder-preview')?.getBoundingClientRect();
        if (!preview) return false;
        return Math.abs(preview.left - (source.x + pointer[0] - down[0])) < 1.1
            && Math.abs(preview.top - (source.y + pointer[1] - down[1])) < 1.1
            && Math.abs(preview.width - source.width) < 1.1
            && Math.abs(preview.height - source.height) < 1.1;
    }""", arg=[source_box, down, pointer])


def drag_before(page, source, target, screenshot=None, cancel=False, row="#agent-status"):
    pill = lambda agent: page.locator(f"{row} [data-agent='{agent}']")
    start = pill(source).bounding_box()
    end = pill(target).bounding_box()
    assert start and end
    # Exercise a corner grab on the cancellation path and a center grab on a drop.
    x = start["x"] + (5 if cancel else start["width"] / 2)
    y = start["y"] + (3 if cancel else start["height"] / 2)
    target_x = end["x"] + 4
    threshold_x = x + (8 if target_x > x else -8)
    page.mouse.move(x, y)
    page.mouse.down()
    page.mouse.move(threshold_x, y)
    wait_for_preview_grip(page, start, (x, y), (threshold_x, y))
    page.mouse.move(target_x, y, steps=12)
    wait_for_preview_grip(page, start, (x, y), (target_x, y))
    expect(page.locator(".reorder-origin")).to_have_count(1)
    expect(page.locator(".reorder-preview")).to_be_visible()
    marker = page.locator(".reorder-drop-indicator")
    expect(marker).to_be_visible()
    marker_box = marker.bounding_box()
    target_box = pill(target).bounding_box()
    assert marker_box and target_box
    assert abs(marker_box["y"] - target_box["y"]) < 1
    assert abs(marker_box["height"] - target_box["height"]) < 1
    if screenshot:
        left = max(0, min(start["x"], end["x"]) - 105)
        top = max(0, y - 60)
        page.screenshot(path=screenshot, clip={
            "x": left, "y": top,
            "width": min(560, page.viewport_size["width"] - left),
            "height": min(126, page.viewport_size["height"] - top),
        })
    if cancel:
        page.keyboard.press("Escape")
    page.mouse.up()
    expect(page.locator(".reorder-preview")).to_have_count(0)


def check_usage_refresh(page, url):
    # Exercise the real page startup and bypass freshness with an operator refresh.
    with page.expect_response(url + "/api/ai-usage/refresh") as automatic:
        page.goto(url)
    manual, providers = page.evaluate("""async () => {
        const headers = window.sessionHeaders();
        const refresh = await fetch('/api/ai-usage/refresh', {
            method: 'POST', headers: {...headers, 'X-Usage-Refresh': 'manual'},
        });
        const view = await fetch('/api/ai-usage', {headers});
        return [refresh.ok && (await refresh.json()).status, (await view.json()).providers];
    }""")
    assert automatic.value.ok and automatic.value.json()["status"] == "refreshed"
    assert manual == "refreshed"
    assert set(providers) == set(usage.PROVIDERS)
    for reading in providers.values():
        assert reading["model"] == "Fixture" and reading["state"] == "fresh"
        assert reading["fiveHour"]["usedPercent"] == 25 and reading["weekly"]["usedPercent"] == 50


def check_browser(page, directory, screenshot):
    errors = []
    sockets = []
    held = []
    roster = {}
    discard_save = False
    delay_ack = False

    page.on("pageerror", lambda error: errors.append(str(error)))
    page.route("https://cdn.jsdelivr.net/**", lambda route: route.fulfill(
        body="window.marked = {setOptions() {}, parse: text => text};",
    ))

    def connect(client):
        upstream = client.connect_to_server()
        sockets.append((client, upstream))
        order_requests = set()

        def send(frame):
            event = json.loads(frame)
            if "agent_pill_order" in event.get("data", {}):
                order_requests.add(event["typography_request_id"])
                if discard_save:
                    return
            upstream.send(frame)

        def receive(frame):
            nonlocal roster
            event = json.loads(frame)
            if event["type"] == "agents":
                roster = event["data"]
            request_id = event.get("typography_request_id")
            if request_id in order_requests:
                order_requests.remove(request_id)
                if delay_ack:
                    held.append(frame)
                    return
            client.send(frame)

        client.on_message(send)
        upstream.on_message(receive)

    page.route_web_socket(re.compile(r"/ws[?]"), connect)
    ports = free_ports()
    names = ["alpha", "bravo", "charlie", "delta", "echo"]
    pill = lambda name: page.locator(f"#agent-status [data-agent='{name}']")
    settings_path = directory / "config" / "settings.json"

    with server(directory, ports) as url:
        agents = {name: register(url, name, name.capitalize()) for name in reversed(names)}
        check_usage_refresh(page, url)
        check_order(page, names)
        poll = lambda condition: page.wait_for_function(condition)

        page.locator("#recipient-trigger").click()
        page.locator("#mention-all-toggle").click()
        page.locator('#recipient-picker [data-agent="bravo"]').click()
        page.keyboard.press("Escape")
        expect(page.locator("#input")).to_have_value("@bravo ")
        expect(page.locator("#mention-all-toggle")).to_have_attribute("aria-pressed", "mixed")
        top_bravo = page.locator("#status-bravo")
        top_bravo.press("Enter")
        expect(page.locator('.pill-popover[data-agent="bravo"]')).to_be_visible()
        top_bravo.click()

        drag_before(page, "echo", "bravo", row="#agent-status", screenshot=screenshot)
        check_order(page, ["alpha", "echo", "bravo", "charlie", "delta"])
        expect(page.locator(".pill-popover")).to_have_count(0)
        top_echo = page.locator("#status-echo")
        top_echo.press("Alt+Shift+ArrowRight")
        top_echo.press("Alt+Shift+ArrowRight")
        top_echo.press("Alt+Shift+ArrowRight")
        check_order(page, names)
        expect(top_echo).to_be_focused()
        expect(page.locator("#agent-pill-order-status")).to_contain_text("position 5 of 5")
        poll("!pendingAppearanceSettings.has('agent_pill_order')")

        drag_before(page, "echo", "bravo", cancel=True)
        check_order(page, names)
        expect(page.locator("#mention-all-toggle")).to_have_attribute("aria-pressed", "mixed")

        delay_ack = True
        drag_before(page, "echo", "bravo")
        check_order(page, ["alpha", "echo", "bravo", "charlie", "delta"])
        expect(page.locator("#input")).to_have_value("@bravo ")
        expect(page.locator("#mention-all-toggle")).to_have_attribute("aria-pressed", "mixed")
        pill("echo").press("Alt+Shift+ArrowRight")
        check_order(page, ["alpha", "bravo", "echo", "charlie", "delta"])
        expect(pill("echo")).to_be_focused()
        expect(page.locator("#agent-pill-order-status")).to_contain_text("position 3 of 5")
        deadline = time.monotonic() + 5
        while len(held) < 2 and time.monotonic() < deadline:
            page.wait_for_timeout(30)
        assert len(held) == 2
        page.evaluate("""() => {
            ws.addEventListener('message', ({data}) => {
                const frame = JSON.parse(data);
                if (frame.typography_request_id) window.orderReply = frame.typography_request_id;
            });
        }""")
        first, last = held
        sockets[-1][0].send(first)
        page.wait_for_function("id => window.orderReply === id", arg=json.loads(first)["typography_request_id"])
        check_order(page, ["alpha", "bravo", "echo", "charlie", "delta"])
        sockets[-1][0].send(last)
        poll("!pendingAppearanceSettings.has('agent_pill_order')")
        delay_ack = False

        for agent in agents.values():
            heartbeat(url, agent)
        # A pending instance is visible in the top row only, and a missing identity stays saved.
        simulated = {name: cfg for name, cfg in roster.items() if name != "bravo"}
        simulated["pending"] = {"identity_id": "0" * 32, "label": "Pending", "state": "pending"}
        sockets[-1][0].send(json.dumps({"type": "agents", "data": simulated}))
        check_order(page, ["alpha", "echo", "charlie", "delta"], ["alpha", "echo", "charlie", "delta", "pending"])
        sockets[-1][0].send(json.dumps({"type": "agents", "data": roster}))
        check_order(page, ["alpha", "bravo", "echo", "charlie", "delta"])

        token = page.evaluate("window.__SESSION_TOKEN__")
        result = post(url, "/api/label/echo", {"label": "Zulu"}, {"X-Session-Token": token})
        assert result["new_name"] == "zulu"
        agents["zulu"] = agents.pop("echo")
        agents["new"] = register(url, "new", "A New Agent")
        check_order(page, ["alpha", "bravo", "zulu", "charlie", "delta", "new"])

        # Drop a local save before closing the socket to exercise retransmission.
        discard_save = True
        page.locator("#status-delta").press("Alt+Shift+ArrowLeft")
        order = ["alpha", "bravo", "zulu", "delta", "charlie", "new"]
        check_order(page, order)
        current_client, current_upstream = sockets[-1]
        current_client.close(code=1011)
        current_upstream.close(code=1011)
        discard_save = False
        poll("ws.readyState === WebSocket.OPEN && !pendingAppearanceSettings.has('agent_pill_order')")
        check_order(page, order)
        # A lost send would leave the old order on disk and after reload.
        assert json.loads(settings_path.read_text("utf-8"))["agent_pill_order"] == [
            agents[name]["identity_id"] for name in order
        ]
        page.reload()
        check_order(page, order)

        page.set_viewport_size({"width": 380, "height": 800})
        row = page.locator("#agent-status")
        assert row.evaluate("el => el.scrollWidth > el.clientWidth")
        row.hover()
        page.mouse.wheel(200, 0)
        poll("document.getElementById('agent-status').scrollLeft > 0")
        row.evaluate("el => { el.scrollLeft = 0; }")
        start = pill("alpha").bounding_box()
        bounds = row.bounding_box()
        page.mouse.move(start["x"] + start["width"] / 2, start["y"] + start["height"] / 2)
        page.mouse.down()
        page.mouse.move(bounds["x"] + bounds["width"] - 3, start["y"] + start["height"] / 2, steps=8)
        poll("""() => {
            const row = document.getElementById('agent-status');
            return row.scrollLeft + row.clientWidth >= row.scrollWidth - 1;
        }""")
        page.mouse.up()
        order = ["bravo", "zulu", "delta", "charlie", "new", "alpha"]
        check_order(page, order)
        page.locator("#status-alpha").press("Alt+Shift+ArrowLeft")
        order = ["bravo", "zulu", "delta", "charlie", "alpha", "new"]
        check_order(page, order)
        poll("!pendingAppearanceSettings.has('agent_pill_order')")
        assert json.loads(settings_path.read_text("utf-8"))["agent_pill_order"] == [
            agents[name]["identity_id"] for name in order
        ]
        page.goto("about:blank")

    # Restart the actual server. Reclaim by token, returning agents in reverse order.
    with server(directory, ports) as url:
        for name in reversed(order):
            if name != "bravo":
                heartbeat(url, agents[name], name)
        page.goto(url)
        check_order(page, [name for name in order if name != "bravo"])
        heartbeat(url, agents["bravo"])
        check_order(page, order)

    assert not errors, errors



def check_fresh_registrations(page, directory, screenshot):
    ports = free_ports()
    saved_order = ["charlie", "alpha", "delta", "bravo"]
    late = "alpha"
    settings_path = directory / "config" / "settings.json"
    registry_path = directory / "data" / "registry.json"
    journal_path = directory / "data" / "messages.jsonl"

    with server(directory, ports) as url:
        old = {name: register(url, name, name.capitalize())["identity_id"] for name in saved_order}
    # Reproduce an older settings file after those registration records have been retired.
    registry_path.unlink()
    legacy_order = [old[name] for name in saved_order]
    settings_path.write_text(json.dumps({"agent_pill_order": legacy_order}), "utf-8")

    with server(directory, ports) as url:
        fresh = {name: register(url, name, name.capitalize())["identity_id"]
                 for name in reversed(saved_order) if name != late}
        assert set(old.values()).isdisjoint(fresh.values())
        page.goto(url)
        check_order(page, [name for name in saved_order if name != late])
        focused = page.locator("#agent-status [data-agent='charlie']")
        focused.focus()
        fresh[late] = register(url, late, late.capitalize())["identity_id"]
        assert set(old.values()).isdisjoint(fresh.values())
        check_order(page, saved_order)
        expect(focused).to_be_focused()
        expect(page.locator("#agent-pill-order-status")).to_be_empty()
        assert json.loads(settings_path.read_text("utf-8"))["agent_pill_order"] == legacy_order
        if screenshot:
            page.screenshot(path=screenshot.with_stem(screenshot.stem + "-legacy-restored"))

        focused.press("Alt+Shift+ArrowRight")
        new_order = ["alpha", "charlie", "delta", "bravo"]
        check_order(page, new_order)
        page.wait_for_function("!pendingAppearanceSettings.has('agent_pill_order')")
        page.goto("about:blank")

    # The order ACK does not exclude other settings writes. Read after the server exits.
    saved = json.loads(settings_path.read_text("utf-8"))
    assert saved["agent_pill_order"] == [fresh[name] for name in new_order]
    assert saved["agent_pill_order_names"] == {identity: name for name, identity in fresh.items()}

    # A later restart can rely on the saved hints even without the journal.
    registry_path.unlink()
    journal_path.unlink()
    with server(directory, ports) as url:
        replacement = {name: register(url, name, name.capitalize())["identity_id"]
                       for name in reversed(new_order) if name != "delta"}
        page.goto(url)
        check_order(page, [name for name in new_order if name != "delta"])
        if screenshot:
            page.screenshot(path=screenshot.with_stem(screenshot.stem + "-late-pane-absent"))
        replacement["delta"] = register(url, "delta", "Delta")["identity_id"]
        assert set(fresh.values()).isdisjoint(replacement.values())
        check_order(page, new_order)
        expect(page.locator("#agent-pill-order-status")).to_be_empty()
        if screenshot:
            page.screenshot(path=screenshot.with_stem(screenshot.stem + "-late-pane-restored"))
        drag_before(page, "bravo", "charlie")
        check_order(page, ["alpha", "bravo", "charlie", "delta"])


def check_mixed_generations(page, directory, screenshot):
    ports = free_ports()
    old_order = ["alpha", "bravo", "charlie"]
    saved_order = ["charlie", "alpha", "bravo"]
    late = "alpha"
    settings_path = directory / "config" / "settings.json"
    registry_path = directory / "data" / "registry.json"

    with server(directory, ports) as url:
        old = {name: register(url, name, name.capitalize()) for name in old_order}
    registry_path.unlink()

    with server(directory, ports) as url:
        current = {name: register(url, name, name.capitalize()) for name in old_order}
    assert all(old[name]["identity_id"] != current[name]["identity_id"] for name in old_order)
    saved_ids = [old[name]["identity_id"] for name in old_order]
    saved_ids.extend(current[name]["identity_id"] for name in saved_order)
    settings_path.write_text(json.dumps({"agent_pill_order": saved_ids}), "utf-8")

    with server(directory, ports) as url:
        for name in reversed(saved_order):
            if name != late:
                heartbeat(url, current[name])
        page.goto(url)
        check_order(page, [name for name in saved_order if name != late])
        heartbeat(url, current[late])
        check_order(page, saved_order)
        # A valid hint saved when the newer registration was absent can
        # coexist with the exact ID that has now returned.
        page.evaluate("data => applySettings(data)", {
            "agent_pill_order": saved_ids,
            "agent_pill_order_names": {old[name]["identity_id"]: name for name in old_order},
        })
        check_order(page, saved_order)
        if screenshot:
            page.screenshot(path=screenshot.with_stem(screenshot.stem + "-mixed-current"))
        page.goto("about:blank")

    # Both saved generations are gone. The newer journal event must still select
    # the position the user saved most recently for each returning pane.
    registry_path.unlink()
    with server(directory, ports) as url:
        newest = {name: register(url, name, name.capitalize())
                  for name in reversed(saved_order) if name != late}
        page.goto(url)
        check_order(page, [name for name in saved_order if name != late])
        newest[late] = register(url, late, late.capitalize())
        assert all(newest[name]["identity_id"] not in saved_ids for name in old_order)
        check_order(page, saved_order)
        expect(page.locator("#agent-pill-order-status")).to_be_empty()
        assert json.loads(settings_path.read_text("utf-8"))["agent_pill_order"] == saved_ids
        if screenshot:
            page.screenshot(path=screenshot.with_stem(screenshot.stem + "-mixed-replaced"))


def check_previous_release_save(page, directory, previous_release, screenshot):
    ports = free_ports()
    names = ["alpha", "bravo", "charlie"]
    latest_order = ["alpha", "charlie", "bravo"]
    settings_path = directory / "config" / "settings.json"

    with server(directory, ports) as url:
        first = {name: register(url, name, name.capitalize())["identity_id"] for name in names}
        page.goto(url)
        check_order(page, names)
        page.locator("#status-bravo").press("Alt+Shift+ArrowLeft")
        check_order(page, ["bravo", "alpha", "charlie"])
        page.wait_for_function("!pendingAppearanceSettings.has('agent_pill_order')")
        first_hints = json.loads(settings_path.read_text("utf-8"))["agent_pill_order_names"]
        assert first_hints == {identity: name for name, identity in first.items()}
        page.goto("about:blank")

    with server(directory, ports, root=previous_release) as url:
        second = {name: register(url, name, name.capitalize())["identity_id"] for name in names}
        assert set(first.values()).isdisjoint(second.values())
        page.goto(url)
        check_order(page, names)
        page.locator("#status-charlie").press("Alt+Shift+ArrowLeft")
        check_order(page, latest_order)
        page.wait_for_function("!pendingAppearanceSettings.has('agent_pill_order')")
        saved = json.loads(settings_path.read_text("utf-8"))
        assert saved["agent_pill_order_names"] == first_hints
        assert saved["agent_pill_order"] == [
            first["bravo"], first["alpha"], first["charlie"], *(second[name] for name in latest_order),
        ]
        before_restart = settings_path.read_bytes()
        page.goto("about:blank")

    with server(directory, ports) as url:
        third = {name: register(url, name, name.capitalize())["identity_id"]
                 for name in reversed(latest_order) if name != "alpha"}
        page.goto(url)
        check_order(page, ["charlie", "bravo"])
        third["alpha"] = register(url, "alpha", "Alpha")["identity_id"]
        assert set(third.values()).isdisjoint(set(saved["agent_pill_order"]))
        check_order(page, latest_order)
        expect(page.locator("#agent-pill-order-status")).to_be_empty()
        assert settings_path.read_bytes() == before_restart
        if screenshot:
            page.screenshot(path=screenshot.with_stem(screenshot.stem + "-previous-release"))

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--work-dir", type=Path)
    parser.add_argument("--screenshot", type=Path)
    parser.add_argument("--previous-release", type=Path,
                        help="Source tree of the release without saved pane-name hints")
    args = parser.parse_args()
    if args.previous_release:
        args.previous_release = args.previous_release.resolve()
        if not (args.previous_release / "scripts/run.py").is_file():
            parser.error("--previous-release must contain run.py")
    with TemporaryDirectory(prefix="agent-pill-order-", dir=args.work_dir) as temporary, sync_playwright() as playwright:
        browser = playwright.chromium.launch(
            headless=True, executable_path=os.environ.get("AICHAT_TEST_BROWSER"),
        )
        page = browser.new_page(viewport={"width": 1400, "height": 900})
        check_browser(page, Path(temporary), args.screenshot)
        page.close()
        for scenario, check in (("fresh", check_fresh_registrations), ("mixed", check_mixed_generations)):
            directory = Path(temporary) / scenario
            directory.mkdir()
            page = browser.new_page(viewport={"width": 1400, "height": 900})
            page.route("https://cdn.jsdelivr.net/**", lambda route: route.fulfill(
                body="window.marked = {setOptions() {}, parse: text => text};",
            ))
            check(page, directory, args.screenshot)
            page.close()
        if args.previous_release:
            directory = Path(temporary) / "previous-release"
            directory.mkdir()
            page = browser.new_page(viewport={"width": 1400, "height": 900})
            page.route("https://cdn.jsdelivr.net/**", lambda route: route.fulfill(
                body="window.marked = {setOptions() {}, parse: text => text};",
            ))
            check_previous_release_save(page, directory, args.previous_release, args.screenshot)
            print("PASS: the previous release's newer save survives fresh registrations after upgrading")
        browser.close()
    print("PASS: shared pill order, drag and keyboard controls, token reconnect, legacy recovery, fresh restart, and mixed generations")


if __name__ == "__main__":
    main()
