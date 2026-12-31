"""Regression tests for Windows Job Object teardown in agent_pill_order.server()."""

import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows server Job Object teardown")

BROWSER_MODULE = Path(__file__).resolve().parent / "browser" / "agent_pill_order.py"


def _load_agent_pill_order():
    spec = importlib.util.spec_from_file_location("agent_pill_order_teardown_test", BROWSER_MODULE)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    browser = BROWSER_MODULE.parent
    support = sys.modules.get("_support")
    if support is not None and str(browser / "_support") not in getattr(support, "__path__", ()):
        raise ImportError("Another _support package shadows browser test helpers")
    original = sys.path.copy()
    try:
        sys.path.insert(0, str(browser))
        spec.loader.exec_module(module)
    finally:
        sys.path[:] = original
    return module


def _write_minimal_server(root: Path, extra_startup: str = "") -> None:
    scripts = root / "scripts"
    scripts.mkdir(parents=True, exist_ok=True)
    (scripts / "run.py").write_text(
        f"""
import argparse
from http.server import BaseHTTPRequestHandler, HTTPServer

parser = argparse.ArgumentParser()
parser.add_argument("--port", type=int, required=True)
args, _ = parser.parse_known_args()

{extra_startup}

class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"ok")

    def log_message(self, format, *args):
        pass

HTTPServer(("127.0.0.1", args.port), Handler).serve_forever()
""".lstrip(),
        encoding="utf-8",
    )


def test_server_reselects_before_first_bind_and_restarts_on_same_origin(tmp_path):
    import socket

    fixture = _load_agent_pill_order()
    root = tmp_path / "fixture"
    _write_minimal_server(root, """
import socket
with socket.socket() as probe:
    probe.bind(("0.0.0.0", args.port))
""")
    ports = fixture.free_ports()
    assert type(ports) is list
    initial = ports.copy()
    with socket.socket() as blocker:
        blocker.bind(("0.0.0.0", initial[0]))
        with fixture.server(tmp_path, ports, root=root) as origin:
            assert set(ports).isdisjoint(initial)
            assert origin == f"http://127.0.0.1:{ports[0]}"
    with fixture.server(tmp_path, ports, root=root) as restarted:
        assert restarted == origin


def test_fixture_pairs_exclude_runner_port():
    fixture = _load_agent_pill_order()
    candidates = fixture.windows_ports.CANDIDATES
    assert 49903 not in candidates and 49902 not in candidates


def test_missing_pywin32_has_install_hint():
    result = subprocess.run(
        [sys.executable, "-E", "-S", "-c", "from _support import ports"],
        cwd=BROWSER_MODULE.parent, check=False, capture_output=True, text=True, creationflags=subprocess.CREATE_NO_WINDOW,
    )
    assert result.returncode != 0
    assert "pywin32" in result.stderr and "pip install" in result.stderr, result.stderr


@pytest.mark.parametrize("index", [0, 1])
def test_restart_reports_outside_binder(tmp_path, index):
    fixture = _load_agent_pill_order()
    root = tmp_path / "fixture"
    _write_minimal_server(root)
    pair = fixture.free_ports()
    with fixture.server(tmp_path, pair, root=root):
        pass
    port = pair[index]
    # A non-cooperating child can still bind even while the fixture holds a mutex.
    script = """
import os, socket, sys
with socket.socket() as listener:
    listener.bind(("127.0.0.1", int(sys.argv[1])))
    listener.listen()
    print(os.getpid(), flush=True)
    sys.stdin.read()
"""
    with subprocess.Popen(
        [sys.executable, "-c", script, str(port)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
        creationflags=subprocess.CREATE_NO_WINDOW, text=True,
    ) as child:
        try:
            pid = int(child.stdout.readline())
            with (
                pytest.raises(RuntimeError, match=rf"port {port} taken by PID {pid} \(python\.exe\)"),
                fixture.server(tmp_path, pair, root=root),
            ):
                pytest.fail("Dispatched onto a port owned by another process")
            if index == 1:
                # Simulate an MCP binder arriving after preflight. The minimal web
                # server still answers readiness, but the other PID isn't in its job.
                with (
                    patch.object(fixture.windows_ports, "available", return_value=True),
                    pytest.raises(RuntimeError, match=rf"Outside listener on port {port} \(PID {pid}\)"),
                    fixture.server(tmp_path, pair, root=root),
                ):
                    pytest.fail("Accepted a foreign MCP owner after preflight")
        finally:
            child.communicate(timeout=5)


def test_server_and_launchers_share_cross_process_claims():
    fixture = _load_agent_pill_order()
    server_pair = fixture.free_ports()
    web, mcp, handle = fixture.windows_ports.free_ports(range(20000, 49000, 4))
    try:
        assert set(server_pair).isdisjoint((web, mcp))
        # The child sees both claims before either owner binds its sockets.
        script = """
import sys
import agent_pill_order
from _support.ports import claim_pair, free_ports

reserved = set(map(int, sys.argv[1:]))
for port in reserved:
    if port % 2 == 0:
        assert claim_pair(port) is None
server_pair = agent_pill_order.free_ports()
web, mcp, handle = free_ports(range(20002, 49000, 4))
assert reserved.isdisjoint(server_pair)
assert reserved.isdisjoint((web, mcp))
assert set(server_pair).isdisjoint((web, mcp))
"""
        subprocess.run(
            [sys.executable, "-B", "-c", script, *map(str, [*server_pair, web, mcp])],
            cwd=BROWSER_MODULE.parent, creationflags=subprocess.CREATE_NO_WINDOW,
            check=True, timeout=30,
        )
    finally:
        handle.Close()


def test_server_teardown_drains_orphaned_node_compile_cache_writer(tmp_path):
    """An orphaned descendant writing into TEMP/node-compile-cache must not survive server() teardown."""
    agent_pill_order = _load_agent_pill_order()
    fixture_root = tmp_path / "fixture"
    meta_dir = tmp_path / "meta"
    meta_dir.mkdir()
    parent_done = meta_dir / "parent.done"
    writer_ready = meta_dir / "writer.ready"
    writer_pid_file = meta_dir / "writer.pid"

    node_exe = shutil.which("node")
    if node_exe:
        writer_script = meta_dir / "writer.js"
        writer_script.write_text(
            f"""
const fs = require("fs");
const path = require("path");
const cacheDir = path.join(process.env.TEMP, "node-compile-cache", "v26-repro");
fs.mkdirSync(cacheDir, {{ recursive: true }});
fs.writeFileSync({str(writer_pid_file)!r}, String(process.pid), "utf8");
fs.writeFileSync(path.join(cacheDir, "seed.cache"), "x");
fs.writeFileSync({str(writer_ready)!r}, "ready", "utf8");
let i = 0;
setInterval(() => {{
  fs.mkdirSync(cacheDir, {{ recursive: true }});
  fs.writeFileSync(path.join(cacheDir, `entry-${{i++}}.cache`), "x".repeat(128));
}}, 1);
""".lstrip(),
            encoding="utf-8",
        )
        writer_cmd = [node_exe, str(writer_script)]
    else:
        writer_script = meta_dir / "writer.py"
        writer_script.write_text(
            f"""
import os, pathlib, time
cache_dir = pathlib.Path(os.environ["TEMP"]) / "node-compile-cache" / "v26-repro"
cache_dir.mkdir(parents=True, exist_ok=True)
pathlib.Path({str(writer_pid_file)!r}).write_text(str(os.getpid()), encoding="utf-8")
(cache_dir / "seed.cache").write_bytes(b"x")
pathlib.Path({str(writer_ready)!r}).write_text("ready", encoding="utf-8")
i = 0
while True:
    cache_dir.mkdir(parents=True, exist_ok=True)
    (cache_dir / f"entry-{{i}}.cache").write_bytes(b"x" * 128)
    i += 1
    time.sleep(0.001)
""".lstrip(),
            encoding="utf-8",
        )
        writer_cmd = [sys.executable, str(writer_script)]

    intermediate = meta_dir / "intermediate.py"
    intermediate.write_text(
        f"""
import pathlib, subprocess
subprocess.Popen(
    {writer_cmd!r},
    stdin=subprocess.DEVNULL,
    stdout=subprocess.DEVNULL,
    stderr=subprocess.DEVNULL,
    creationflags=subprocess.CREATE_NO_WINDOW,
)
pathlib.Path({str(parent_done)!r}).write_text("done", encoding="utf-8")
""".lstrip(),
        encoding="utf-8",
    )

    _write_minimal_server(
        fixture_root,
        extra_startup=(
            "import subprocess, sys\n"
            f"subprocess.run([sys.executable, {str(intermediate)!r}], check=True, "
            "stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, "
            "creationflags=subprocess.CREATE_NO_WINDOW)\n"
        ),
    )

    import _winapi

    writer_pid = None
    writer_handle = None
    try:
        with (
            tempfile.TemporaryDirectory(prefix="wrapper-startup-role-", dir=tmp_path) as temporary,
            patch.dict(os.environ, {"TEMP": temporary, "TMP": temporary, "TMPDIR": temporary}),
        ):
            directory = Path(temporary) / "role-check"
            directory.mkdir()
            with agent_pill_order.server(directory, agent_pill_order.free_ports(), root=fixture_root):
                deadline = time.monotonic() + 8
                while time.monotonic() < deadline and not (parent_done.exists() and writer_ready.exists()):
                    time.sleep(0.02)
                assert parent_done.exists(), "Intermediate parent did not exit"
                assert writer_ready.exists(), "Orphaned writer did not start writing into node-compile-cache"
                writer_pid = int(writer_pid_file.read_text(encoding="utf-8").strip())
                writer_handle = _winapi.OpenProcess(_winapi.SYNCHRONIZE, False, writer_pid)
                assert _winapi.WaitForSingleObject(writer_handle, 0) != _winapi.WAIT_OBJECT_0, (
                    "Orphaned writer was not alive before teardown"
                )

        assert writer_handle is not None
        assert _winapi.WaitForSingleObject(writer_handle, 0) == _winapi.WAIT_OBJECT_0, (
            f"Orphaned writer PID {writer_pid} survived server() teardown"
        )
    finally:
        if writer_handle is not None:
            still_alive = _winapi.WaitForSingleObject(writer_handle, 0) != _winapi.WAIT_OBJECT_0
            _winapi.CloseHandle(writer_handle)
            if still_alive and writer_pid is not None:
                subprocess.run(
                    ["taskkill", "/PID", str(writer_pid), "/T", "/F"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    creationflags=subprocess.CREATE_NO_WINDOW,
                    check=False,
                )


def test_server_teardown_preserves_primary_exception_when_teardown_fails(tmp_path):
    """A teardown timeout must attach as a note instead of replacing the body's exception."""
    agent_pill_order = _load_agent_pill_order()
    fixture_root = tmp_path / "fixture"
    _write_minimal_server(fixture_root)
    directory = tmp_path / "work"
    directory.mkdir()

    real_terminate = agent_pill_order._WindowsServerJob.terminate_and_wait
    created_jobs = []
    real_init = agent_pill_order._WindowsServerJob.__init__

    def track_init(self):
        real_init(self)
        created_jobs.append(self)

    def failing_terminate(self, timeout=8):
        real_terminate(self, timeout=timeout)
        raise TimeoutError("Server job processes still active after teardown: 4242 (node.exe)")

    with (
        patch.object(agent_pill_order._WindowsServerJob, "__init__", track_init),
        patch.object(agent_pill_order._WindowsServerJob, "terminate_and_wait", failing_terminate),
        pytest.raises(RuntimeError, match="primary body failure") as exc_info,
        agent_pill_order.server(directory, agent_pill_order.free_ports(), root=fixture_root),
    ):
        raise RuntimeError("primary body failure")

    notes = "\n".join(getattr(exc_info.value, "__notes__", ()))
    assert "4242 (node.exe)" in notes, notes
    assert len(created_jobs) == 1
    assert created_jobs[0].job is None and created_jobs[0].port is None


def test_server_teardown_raises_timeout_with_pid_and_name_on_clean_body(tmp_path):
    """On a clean body, a teardown timeout raises with remaining PIDs and process names only."""
    agent_pill_order = _load_agent_pill_order()
    fixture_root = tmp_path / "fixture"
    _write_minimal_server(fixture_root)
    directory = tmp_path / "work"
    directory.mkdir()

    real_terminate = agent_pill_order._WindowsServerJob.terminate_and_wait
    created_jobs = []
    real_init = agent_pill_order._WindowsServerJob.__init__

    def track_init(self):
        real_init(self)
        created_jobs.append(self)

    def timeout_after_real_cleanup(self, timeout=8):
        # Capture the real _timeout_message format while the server is still active, then clean up.
        message = self._timeout_message()
        real_terminate(self, timeout=timeout)
        raise TimeoutError(message)

    with (
        patch.object(agent_pill_order._WindowsServerJob, "__init__", track_init),
        patch.object(agent_pill_order._WindowsServerJob, "terminate_and_wait", timeout_after_real_cleanup),
        pytest.raises(TimeoutError, match=r"Server job processes still active after teardown: \d+ \(python\.exe\)") as exc_info,
        agent_pill_order.server(directory, agent_pill_order.free_ports(), root=fixture_root),
    ):
        pass

    # Verify names-only output (no command-line flags or script paths).
    assert "scripts/run.py" not in str(exc_info.value)
    assert "--port" not in str(exc_info.value)
    assert len(created_jobs) == 1
    assert created_jobs[0].job is None and created_jobs[0].port is None


def test_server_assign_failure_terminates_without_resuming(tmp_path):
    """If AssignProcessToJobObject fails, never resume the process and close all handles."""
    agent_pill_order = _load_agent_pill_order()
    fixture_root = tmp_path / "fixture"
    _write_minimal_server(fixture_root)
    directory = tmp_path / "work"
    directory.mkdir()

    created_jobs = []
    resumed_calls = []
    real_init = agent_pill_order._WindowsServerJob.__init__

    def track_init(self):
        real_init(self)

        def fail_assign(_job, _proc):
            self._ctypes.set_last_error(5)  # ERROR_ACCESS_DENIED
            return 0

        self._k32.AssignProcessToJobObject = fail_assign
        created_jobs.append(self)

    with (
        patch.object(agent_pill_order._WindowsServerJob, "__init__", track_init),
        patch.object(agent_pill_order._WindowsServerJob, "_resume_threads", side_effect=lambda *a: resumed_calls.append(a)),
        pytest.raises(PermissionError),
        agent_pill_order.server(directory, agent_pill_order.free_ports(), root=fixture_root),
    ):
        pass

    assert resumed_calls == []
    assert len(created_jobs) == 1
    assert created_jobs[0].job is None and created_jobs[0].port is None


def test_server_teardown_skips_stale_reused_pids_outside_job(tmp_path):
    """A stale NEW_PROCESS or _process_ids PID reused outside the job must never be waited on."""
    import ctypes
    from ctypes import wintypes as wt

    agent_pill_order = _load_agent_pill_order()
    fixture_root = tmp_path / "fixture"
    _write_minimal_server(fixture_root)
    directory = tmp_path / "work"
    directory.mkdir()

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.PostQueuedCompletionStatus.argtypes = [wt.HANDLE, wt.DWORD, ctypes.c_void_p, ctypes.c_void_p]
    k32.PostQueuedCompletionStatus.restype = wt.BOOL

    created_jobs = []
    seen_pids = []
    pinned_pids = []
    real_init = agent_pill_order._WindowsServerJob.__init__
    real_pin = agent_pill_order._WindowsServerJob._pin_process
    real_process_ids = agent_pill_order._WindowsServerJob._process_ids
    outside_pid = os.getpid()

    def track_init(self):
        real_init(self)
        created_jobs.append(self)

    def track_pin(self, stack, handles, pid):
        seen_pids.append(pid)
        before = set(handles)
        real_pin(self, stack, handles, pid)
        pinned_pids.extend(set(handles) - before)

    def process_ids_with_reused(self):
        return [outside_pid, *real_process_ids(self)]

    t0 = time.monotonic()
    with (
        patch.object(agent_pill_order._WindowsServerJob, "__init__", track_init),
        patch.object(agent_pill_order._WindowsServerJob, "_pin_process", track_pin),
        patch.object(agent_pill_order._WindowsServerJob, "_process_ids", process_ids_with_reused),
        agent_pill_order.server(directory, agent_pill_order.free_ports(), root=fixture_root),
    ):
        assert len(created_jobs) == 1
        assert k32.PostQueuedCompletionStatus(
            created_jobs[0].port,
            agent_pill_order._JOB_OBJECT_MSG_NEW_PROCESS,
            1,
            ctypes.c_void_p(outside_pid),
        )
        t0 = time.monotonic()

    teardown_elapsed = time.monotonic() - t0
    assert teardown_elapsed < 4.0, f"Teardown waited on an outside PID ({teardown_elapsed:.2f}s)"
    assert seen_pids.count(outside_pid) >= 3, f"Expected outside PID from both _process_ids and NEW_PROCESS: {seen_pids}"
    assert outside_pid not in pinned_pids
    assert created_jobs[0].job is None and created_jobs[0].port is None



def test_server_preserves_entry_point(tmp_path, monkeypatch):
    fixture = _load_agent_pill_order()
    root = tmp_path / "fixture"
    monkeypatch.setenv("FIXTURE_ENTRY_CHECK", "inherited")
    _write_minimal_server(root, """
import json, os, sys
from pathlib import Path
Path("entry.json").write_text(json.dumps([
    sys.argv, sys.path[0], os.getcwd(), sys.executable, os.environ["FIXTURE_ENTRY_CHECK"],
]), encoding="utf-8")
""")
    ports = fixture.free_ports()
    with fixture.server(tmp_path, ports, root=root):
        entry = json.loads((root / "entry.json").read_text("utf-8"))
        assert entry == [
            [str(root / "scripts/run.py"), "--port", str(ports[0]), "--mcp-http-port", str(ports[1]),
             "--data-dir", str(tmp_path / "data"), "--upload-dir", str(tmp_path / "uploads")],
            str(root / "scripts"), str(root), sys.executable, "inherited",
        ]


def test_usage_guard_records_before_io(tmp_path):
    # Audit hooks cannot be uninstalled. Keep the controlled calls in a child.
    fixture = _load_agent_pill_order()
    script = r"""
import sys
from pathlib import Path
from _support import usage

root = Path.cwd().parents[1]
sys.path.insert(0, str(root))
from aichat.server import ai_usage_probes, ai_usage_dlbd
store = ai_usage_dlbd.UsageStore(Path(sys.argv[1]))
usage.install(root, Path(sys.argv[1]))
assert ai_usage_dlbd.UsageStore() is None
for call in (
    lambda: store.read(0),
    lambda: store.report("codex", {}),
    lambda: ai_usage_probes._run("codex", (), None),
    lambda: sys.audit("open", r"C:\temp\ai-usage-data\Claude.json", "r", 0),
    lambda: sys.audit("subprocess.Popen", ai_usage_dlbd._EXE, ["daemon.exe", "set-ai-usage"], None, None),
):
    try:
        call()
    except AssertionError:
        pass
    else:
        raise AssertionError("Missing usage guard")
"""
    with pytest.raises(AssertionError, match="Forbidden usage operations"), fixture.usage.checked(tmp_path):
        subprocess.run([sys.executable, "-c", script, str(tmp_path)], cwd=BROWSER_MODULE.parent,
                       creationflags=subprocess.CREATE_NO_WINDOW, check=True)
    marker = tmp_path / fixture.usage.MARKER
    assert marker.read_text("ascii").splitlines() == ["read", "report", "_run", "cache.open", "daemon.set-ai-usage"]
    with pytest.raises(ValueError, match="body") as result, fixture.usage.checked(tmp_path):
        raise ValueError("body")
    assert "Forbidden usage operations" in result.value.__notes__[0]
