"""Hidden Windows controller and headless browser test for the startup tab."""

import json
import os
import shutil
import socket
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, closing, contextmanager
from http.client import HTTPException
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from threading import Event
from unittest.mock import Mock, patch
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener

from _support import launch_failure, lease_probe, usage
from _support.fallback_trace import FallbackTrace
from _support.navigation import measure, snapshot
from _support.ports import (
    CANDIDATES,
    available,
    claim_pair,
    cleanup,
    dynamic_ports,
    free_ports,
    owner_report,
)
from _support.reopen import ReopenTrace
from _support.windows import win32api, win32event, winerror
from playwright.sync_api import expect, sync_playwright

PROJECT = Path(__file__).resolve().parents[2]
HIDDEN = subprocess.CREATE_NO_WINDOW
STARTUP_TIMEOUT = 35
HTTP = build_opener(ProxyHandler({}))


def wait_for(predicate, description, timeout=STARTUP_TIMEOUT):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        result = predicate()
        if result:
            return result
        time.sleep(0.025)
    raise AssertionError(description)


class LaunchFixture:
    # Two disjoint pairs per block of four. DirectFixture takes the second.
    candidates = CANDIDATES[::2]
    last_tab_action = None

    def __init__(self, scratch, name, *, fail=False):
        self.root = scratch / name
        self.root.mkdir()
        self.activations = self.root / "activations.txt"
        self.helper = self.root / "record-activations.ps1"
        shutil.copyfile(Path(__file__).parent / "_support" / self.helper.name, self.helper)
        for folder in ("aichat", "windows", "static", "config", "patterns", "session_templates"):
            shutil.copytree(PROJECT / folder, self.root / folder, ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copytree(PROJECT / "scripts", self.root / "scripts")
        usage.prepare_launcher(self.root)
        if name == "success":
            script = self.root / "scripts/run.py"
            shutil.copy2(lease_probe.__file__, script.with_name("_fixture_lease.py"))
            lines = script.read_text("utf-8").splitlines(keepends=True)
            entry = "    cli()\n"
            assert lines.count(entry) == 1, "Expected exactly one cli() entry point in scripts/run.py"
            lines.insert(lines.index(entry), "    import _fixture_lease\n    _fixture_lease.install()\n")
            script.write_text("".join(lines), "utf-8")
        (self.root / "tools").mkdir()
        for filename in ("requirements.txt", "constraints.txt"):
            shutil.copy2(PROJECT / "tools" / filename, self.root / "tools")
        if fail:
            startup = self.root / "aichat" / "server" / "run.py"
            source = startup.read_text("utf-8")
            source = source.replace(
                "        startup.bind()\n    try:",
                "        startup.bind()\n    try:\n        if args.interactive_start:\n"
                "            time.sleep(4)\n            raise RuntimeError('FIXTURE sensitive diagnostic')",
            )
            startup.write_text(source, "utf-8")
        shutil.copytree(sys.prefix, self.root / ".venv", ignore=shutil.ignore_patterns("__pycache__"))
        self.claim = None
        self.ports_fixed = False
        self.env = {
            key: value for key, value in os.environ.items() if not key.startswith("AICHAT_") and key != "PYTHONPATH"
        }
        self.env.update(
            AICHAT_DATA_DIR=str(self.root / "data"), AICHAT_UPLOAD_DIR=str(self.root / "uploads"),
            PYTHONDONTWRITEBYTECODE="1",
        )

    @property
    def origin(self):
        return f"http://127.0.0.1:{self.web}"

    def select_ports(self):
        self.web, self.mcp, self.claim = free_ports(self.candidates)

    def release_ports(self):
        if self.claim is not None:
            self.claim.Close()
            self.claim = None
            self.ports_fixed = False

    @contextmanager
    def claimed_ports(self, *, stop=False):
        self.select_ports()
        with usage.checked(self.root), cleanup(self.stop if stop else self.release_ports):
            yield

    def fix_ports(self):
        # Recheck at first dispatch, then preserve the same endpoints for
        # every concurrent start, warm activation, reload and stop.
        if not self.ports_fixed:
            if not available(self.web, self.mcp):
                self.release_ports()
                self.select_ports()
            self.env.update(AICHAT_PORT=str(self.web), AICHAT_MCP_HTTP_PORT=str(self.mcp))
            self.ports_fixed = True

    def control(self, action="start", *, quiet=False):
        started = time.monotonic()
        self.fix_ports()
        marker = None
        if action == "start" and self.root.name != "inheritance" and "DTU_CHURN" in os.environ:
            from _support.churn import launch

            if quiet or not hasattr(self, "interactive"):
                marker = launch("ps-start" if quiet else "ps-interactive")
        process = self._control(action, quiet=quiet)
        if marker:
            process.churn_marker = marker
        process.control_started = started
        return process

    def _control(self, action, *, quiet):
        args = ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                "-File", str(self.helper), str(self.root), action, str(self.activations)]
        if quiet:
            args.append("-Quiet")
        offset = launch_failure.stderr_offset(self.root)
        process = subprocess.Popen(
            args, cwd=self.root, env=self.env, creationflags=HIDDEN, stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace",
        )
        process.startup_stderr_offset = offset
        return process

    def finish(self, process, *, success=True):
        try:
            output, _ = process.communicate(timeout=45)
        except subprocess.TimeoutExpired as error:
            output = error.output
            try:
                process.kill()
                output, _ = process.communicate(timeout=5)
            except (OSError, subprocess.SubprocessError) as cleanup_error:
                error.add_note(f"Controller cleanup failed: {cleanup_error!r}")
            error.add_note(f"Controller returncode={process.returncode}, output={output!r}")
            raise
        if hasattr(process, "churn_marker") and "operation is already in progress" in output:
            from _support.churn import emit

            emit("busy", process.churn_marker)
        return self.check_exit(process, process.returncode, output, success, time.monotonic())

    def check_exit(self, process, code, output, success, exited):
        try:
            assert (code == 0) == success, (code, output)
        except AssertionError as error:
            if success and "The local aiChat server could not be started." in output:
                error.add_note(launch_failure.report(
                    self.root, self.web, self.mcp, code, output,
                    getattr(process, "startup_stderr_offset", None),
                ))
            launch_failure.add_timing(error, process, self.last_tab_action, exited)
            raise
        return output

    @contextmanager
    def observe(self, phase):
        self.phase = phase
        try:
            yield
        except Exception as error:
            error.add_note(f"{self.phase} web={self.web} mcp={self.mcp}, {owner_report(self.web, self.mcp)}")
            raise

    def activation_urls(self):
        return self.activations.read_text("ascii").splitlines() if self.activations.exists() else []

    def listener_pid(self):
        # Match the test listener as server_ctl.ps1 does, independent of HTTP startup load.
        table = subprocess.check_output(["netstat.exe", "-ano", "-p", "tcp"], creationflags=HIDDEN)
        endpoint = f"127.0.0.1:{self.web}".encode()
        owners = {int(parts[-1]) for line in table.splitlines()
                  if (parts := line.split())[1:3] == [endpoint, b"0.0.0.0:0"]}
        assert len(owners) == 1, (endpoint, owners)
        return owners.pop()

    def request_status(self, deadline):
        url = self.origin + "/startup/status"
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise AssertionError(f"Timed out waiting for {url}")
        try:
            with HTTP.open(url, timeout=remaining) as response:
                status = json.load(response)
        except HTTPError as exc:
            raise AssertionError(f"GET {url} returned HTTP {exc.code}") from exc
        except (OSError, HTTPException, ValueError) as exc:
            # urllib wraps the socket error in URLError.reason.
            if isinstance(getattr(exc, "reason", exc), ConnectionRefusedError):
                raise ConnectionRefusedError(f"GET {url} refused: {exc}") from exc
            raise AssertionError(f"GET {url} failed: {exc}") from exc
        assert isinstance(status, dict) and status.get("service") == "aichat", f"Invalid status from {url}"
        return status

    def wait_ready(self, deadline, *, reload=False):
        def ready():
            try:
                status = self.request_status(deadline)
            except ConnectionRefusedError:
                # A brand-new server may not have bound yet. Reload already had a listener.
                if reload:
                    raise
                return None
            if status.get("state") == "starting" or (reload and status.get("reconnecting")):
                return None
            assert status.get("state") == "ready", f"Unexpected startup state: {status.get('state')}"
            return status

        return wait_for(ready, f"Startup did not settle at {self.origin}", deadline - time.monotonic())

    @staticmethod
    def port_is_closed(port):
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                return False
        except OSError:
            return True

    def stop(self):
        with cleanup(self.release_ports):
            if self.claim is not None:
                self.stop_server()

    def stop_server(self):
        process = self.control("stop")
        process.communicate(timeout=45)
        wait_for(lambda: self.port_is_closed(self.web), "fixture web listener stayed open")
        wait_for(lambda: self.port_is_closed(self.mcp), "fixture MCP listener stayed open")


def controller_output(process, code):
    if code is None:
        return None
    try:
        if hasattr(process, "communicate"):
            return process.communicate(timeout=0.5)[0]
        if code:
            return process.diagnostic.read_text("utf-8")
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
    return None


def controller_result(process, code, output):
    if code is None:
        return "running output=pending"
    if output in (None, "unavailable") or not hasattr(process, "communicate"):
        return f"exit={code} output=unavailable"
    categories = {
        "Reusing aiChat on port ": "reused",
        "An aiChat start or control operation is already in progress.": "busy",
        "The local aiChat server could not be started.": "startup-failed",
        "Another service is using the configured port.": "port-in-use",
    }
    category = next((label for marker, label in categories.items() if marker in output), "other")
    return f"exit={code} output={category}"


def reopen_status(fixture, generation):
    try:
        status = fixture.request_status(time.monotonic() + 1)
    except (AssertionError, OSError, HTTPException):
        return "status=unavailable"

    def flag(name):
        value = status.get(name)
        return value if isinstance(value, bool) else "unknown"

    pid = status.get("pid")
    state = status.get("state")
    return (
        f"pid={pid if type(pid) is int else 'unknown'} "
        f"state={state if state in ('starting', 'ready', 'failed') else 'unknown'} "
        f"tab={flag('tab')} reconnecting={flag('reconnecting')} "
        f"generation_match={status.get('generation') == generation}"
    )


def reopen_listeners(pid, web, mcp):
    import psutil

    alive = psutil.pid_exists(pid)
    listening = {row.laddr.port for row in psutil.net_connections(kind="tcp4")
                 if row.pid == pid and row.status == psutil.CONN_LISTEN}
    return f"timeout pid={pid} alive={alive} web_listen={web in listening} mcp_listen={mcp in listening}"


def wait_for_reopen(fixture, process, generation, trace, control_start, *, server_pid):
    started = time.monotonic()
    count = None

    def activated():
        nonlocal count
        count = len(fixture.activation_urls())
        return count == 2

    try:
        wait_for(activated, "closed tab was not reopened")
    except AssertionError as error:
        error.add_note(f"activations={count} elapsed={time.monotonic() - started:.3f}s")
        # Never attach controller output, activation URLs or raw status to the failure.
        code = measure(process.poll)
        error.add_note(measure(lambda: trace.timing(control_start, process, code)))
        if code != "unavailable":
            output = measure(lambda: controller_output(process, code))
            error.add_note(measure(lambda: controller_result(process, code, output)))
        else:
            error.add_note("controller=unavailable")
        if isinstance(code, int) and code != 0:
            error.add_note(measure(lambda: reopen_listeners(server_pid, fixture.web, fixture.mcp)))
            error.add_note(measure(lambda: launch_failure.report(
                fixture.root, fixture.web, fixture.mcp, code, output or "", process.startup_stderr_offset,
            )))
        error.add_note(measure(lambda: reopen_status(fixture, generation)))
        error.add_note(measure(lambda: snapshot("REOPEN_TIMEOUT")))
        raise


def test_reopen_diagnostics():
    fixture = Mock()
    fixture.activation_urls.return_value = ["private"]
    fixture.request_status.return_value = {"pid": 42, "state": "ready", "tab": True, "reconnecting": False, "generation": "private"}
    process = Mock()
    process.communicate.return_value = ("Reusing aiChat on port 1234. private", None)

    trace = ReopenTrace(fixture.activations)
    with (patch(__name__ + ".snapshot") as capture,
          patch.object(launch_failure, "report") as report):
        fixture.activation_urls.return_value = ["private", "private"]
        wait_for_reopen(fixture, process, "private", trace, 0, server_pid=42)
        capture.assert_not_called()
        report.assert_not_called()
        process.poll.assert_not_called()
        fixture.request_status.assert_not_called()
    fixture.activation_urls.return_value = ["private"]

    def missing(predicate, description):
        assert not predicate()
        assert description == str(original)
        raise original

    # InteractiveLaunch supports poll but has no subprocess output pipe.
    interactive = Mock(spec=["poll"])
    for controller, code, expected, expected_status in (
        (interactive, 0, "exit=0 output=unavailable", "generation_match=True"),
        (process, 0, "exit=0 output=reused", "pid=42 state=ready tab=True reconnecting=False generation_match=True"),
        (process, None, "running output=pending", "generation_match=True"),
        (process, 1, "exit=1 output=other", "status=unavailable"),
    ):
        controller.poll.return_value = code
        if code == 1:
            fixture.request_status.side_effect = AssertionError("private")
            process.communicate.return_value = ("private", None)
        original = AssertionError("closed tab was not reopened")
        with (patch(__name__ + ".wait_for", missing),
              patch(__name__ + ".reopen_listeners", return_value="listeners"),
              patch.object(launch_failure, "report", return_value="report"),
              patch(__name__ + ".snapshot", return_value="aggregate") as capture):
            try:
                wait_for_reopen(fixture, controller, "private", trace, 0, server_pid=42)
            except AssertionError as error:
                assert error is original
                capture.assert_called_once_with("REOPEN_TIMEOUT")
                assert "aggregate" in error.__notes__
                assert "close_utc=missing" in " ".join(error.__notes__)
                notes = " ".join(error.__notes__)
                assert "activations=1 elapsed=" in notes and expected in notes and expected_status in notes
                assert "private" not in notes
            else:
                raise AssertionError("missing activation passed")
    assert process.communicate.call_count == 2
    original = AssertionError("closed tab was not reopened")
    process.poll.side_effect = OSError("private")
    with (patch(__name__ + ".wait_for", missing),
          patch(__name__ + ".snapshot", side_effect=OSError("private"))):
        try:
            wait_for_reopen(fixture, process, "private", trace, 0, server_pid=42)
        except AssertionError as error:
            assert error is original
            assert "controller=unavailable" in error.__notes__ and "unavailable" in error.__notes__
            assert "private" not in " ".join(error.__notes__)
        else:
            raise AssertionError("probe failure masked timeout")


def test_reopen_failure_report():
    fixture = Mock(web=20002, mcp=20003)
    fixture.activation_urls.return_value = ["private"]
    private = r"C:\private\log https://127.0.0.1:20002/private#secret"
    output = (
        f"{private}\nfixture child=not-spawned\nfixture line=129 function=Get-StartupStatus "
        "type=MethodInvocationException inner=HttpRequestException>SocketException(ConnectionReset)\n"
    )
    fast = Mock(startup_stderr_offset=17)
    fast.communicate.return_value = (output, None)
    direct = Mock(spec=["poll", "diagnostic", "startup_stderr_offset"], startup_stderr_offset=17)
    direct.diagnostic.read_text.return_value = output
    for process in (fast, direct):
        process.poll.return_value = 1
        original = AssertionError("closed tab was not reopened")
        with (patch(__name__ + ".wait_for", side_effect=original),
              patch(__name__ + ".snapshot", return_value="aggregate"),
              patch(__name__ + ".reopen_status", return_value="status=unavailable"),
              patch("psutil.pid_exists", return_value=True),
              patch("psutil.net_connections", return_value=[]),
              patch.object(launch_failure, "owners", return_value=[]),
              patch.object(launch_failure, "excluded_ranges", return_value=[])):
            try:
                wait_for_reopen(fixture, process, "private", ReopenTrace(fixture.activations), 0, server_pid=42)
            except AssertionError as error:
                assert error is original
                notes = " ".join(error.__notes__)
                assert "trace(newest-first)=[line=129 function=Get-StartupStatus" in notes
                assert "inner=HttpRequestException>SocketException(ConnectionReset)" in notes
                assert "alive=True web_listen=False mcp_listen=False" in notes
                assert all(item not in notes for item in ("private", "https", "127.0.0.1", "secret", "C:\\"))
            else:
                raise AssertionError("missing activation passed")
    fast.communicate.assert_called_once_with(timeout=0.5)
    direct.diagnostic.read_text.assert_called_once_with("utf-8")


def test_reopen_timing():
    path = Mock()
    path.stat.return_value.st_mtime_ns = 900_000_000
    trace = ReopenTrace(path)
    process = Mock(spec=["_handle"])
    process._handle = 42
    shell = Mock(spec=["process"])
    shell.process = 43
    exited = Mock()
    exited.timestamp.return_value = 1.25
    with (patch("_support.reopen.monotonic", return_value=10.0) as clock,
          patch("_support.reopen.time", return_value=1.0) as wall,
          patch("_support.reopen.win32process.GetProcessTimes", return_value={"ExitTime": exited}) as times):
        trace.on_close(None)
        clock.return_value = 45.012
        wall.return_value = 36.012
        pending = trace.timing(10.025, process, None)
        times.assert_not_called()
        assert "close_to_exit_ms=pending" in pending and "close_to_activation_mtime_ms=missing" in pending
        path.stat.return_value.st_mtime_ns = 1_200_000_000
        for child, handle in ((process, 42), (shell, 43)):
            report = trace.timing(10.025, child, 1)
            times.assert_called_with(handle)
            assert "close_utc=1970-01-01T00:00:01.000+00:00" in report
            assert "timeout_utc=1970-01-01T00:00:36.012+00:00" in report
            assert "close_age_ms=35012 close_to_control_ms=25" in report
            assert "close_to_activation_mtime_ms=200 close_to_exit_ms=250" in report
        path.stat.side_effect = OSError("private")
        times.side_effect = OSError("private")
        report = trace.timing(10.025, process, 1)
        assert "close_to_activation_mtime_ms=unavailable close_to_exit_ms=unavailable" in report
        assert "private" not in report


def check_tab_worker(page, fixture):
    def worker_count():
        return sum("/static/startup-client.js" in worker.url for worker in page.workers)

    fixture.phase = "busy tab"
    # Hold the renderer in a synchronous request while the real controller
    # decides whether to reuse the tab. The dedicated worker can still reply.
    failures = []

    def hold_renderer(route):
        try:
            with launch_failure.tab_action(fixture, "busy hold"):
                fixture.finish(fixture.control())
        except (AssertionError, OSError, subprocess.SubprocessError) as error:
            # Playwright can otherwise rethrow at the next navigation without the diagnostic notes.
            failures.append(error)
        finally:
            route.fulfill(status=204)

    page.route("**/hold-renderer", hold_renderer, times=1)
    page.evaluate("""() => {
        const request = new XMLHttpRequest();
        request.open('GET', '/hold-renderer', false);
        request.send();
        if (request.status !== 204) throw new Error('renderer gate did not run');
    }""")
    if failures:
        raise failures[0]
    assert len(fixture.activation_urls()) == 1, "busy tab was duplicated"
    print("Busy main thread: existing launcher tab reused.")

    fixture.phase = "persisted navigation"
    assert worker_count() == 1
    page.evaluate("dispatchEvent(new PageTransitionEvent('pagehide', {persisted: true}))")
    deadline = time.monotonic() + STARTUP_TIMEOUT
    wait_for(lambda: fixture.request_status(deadline)["reconnecting"], "hidden tab kept its lease")
    with launch_failure.tab_action(fixture, "persisted pageshow"):
        with page.expect_worker(lambda worker: "/static/startup-client.js" in worker.url):
            page.evaluate("dispatchEvent(new PageTransitionEvent('pageshow', {persisted: true}))")
        assert fixture.wait_ready(time.monotonic() + STARTUP_TIMEOUT, reload=True)["tab"]
        assert worker_count() == 1, "expected one restored launcher worker"


def check_worker_fallback(page, fixture):
    fixture.phase = "worker unavailable"
    trace = FallbackTrace(page)

    def block_worker(route):
        trace.mark("worker route enter")
        route.fulfill(status=404)
        trace.mark("worker route done")

    page.context.route("**/static/startup-client.js*", block_worker, times=1)
    # Tag only the new main-thread socket. The departing worker cannot satisfy the gate.
    page.add_init_script("""{
        window.fallbackTiming = [];
        function mark(label) {
            if (fallbackTiming.length < 16) fallbackTiming.push([performance.timeOrigin + performance.now(), label]);
        }
        addEventListener('load', () => mark('page load'), {once: true});
        const loaded = new Promise(resolve => addEventListener('load', resolve, {once: true}));
        const rendered = loaded.then(() => new Promise(resolve => {
            const observer = new MutationObserver(check);
            function check() {
                if (historyReceived && !historyLoading) {
                    observer.disconnect();
                    resolve();
                }
            }
            observer.observe(document.getElementById('loading-indicator'), {attributes: true});
            check();
        }));
        const NativeSocket = window.WebSocket;
        window.WebSocket = class extends NativeSocket {
            constructor(url, ...args) {
                const fallback = String(url).endsWith('/startup/client');
                super(fallback ? url + '?fixture-fallback' : url, ...args);
                if (fallback) {
                    const descriptor = Object.getOwnPropertyDescriptor(NativeSocket.prototype, 'onmessage');
                    Object.defineProperty(this, 'onmessage', {
                        set(handler) {
                            descriptor.set.call(this, function(event) {
                                if (event.data.startsWith('ping:')) {
                                    mark(event.data === 'ping:fixture' ? 'fixture onmessage' : 'regular onmessage');
                                }
                                return handler.call(this, event);
                            });
                        }
                    });
                    const send = this.send;
                    this.send = function(data) {
                        send.call(this, data);
                        if (data.startsWith('pong:')) {
                            mark(data === 'pong:fixture' ? 'fixture pong sent' : 'regular pong sent');
                        }
                    };
                    // The application's onopen sends hello before the next animation frame.
                    this.addEventListener('open', () => rendered.then(() => requestAnimationFrame(() => {
                        if (this.readyState === WebSocket.OPEN) this.send('fixture-ready');
                    })), {once: true});
                }
            }
        };
    }""")
    page.once("load", lambda _: trace.mark("load callback"))
    timing = None
    ready = win32event.CreateEvent(None, True, False, lease_probe.event_name(fixture.web))
    try:
        with page.expect_websocket(lambda socket: "/startup/client?" in socket.url):
            page.reload(wait_until="domcontentloaded")
        trace.mark("expect_websocket done")
        deadline = time.monotonic() + STARTUP_TIMEOUT
        page.wait_for_load_state("load", timeout=STARTUP_TIMEOUT * 1000)
        trace.mark("Win32 wait start")
        remaining = max(0, int((deadline - time.monotonic()) * 1000))
        assert win32event.WaitForSingleObject(ready, remaining) == win32event.WAIT_OBJECT_0, (
            "No authenticated fallback pong"
        )
        trace.mark("Win32 wait done")
        try:
            assert fixture.wait_ready(deadline, reload=True)["tab"], "fallback lost its lease"
        finally:
            trace.mark("status returned")
            timing = trace.snapshot()
            print("Fallback timing:", timing)
            try:
                print((fixture.root / "scripts/lease.txt").read_text("ascii"))
            except OSError:
                print("Fallback server trace unavailable")
        fixture.finish(fixture.control())
        assert len(fixture.activation_urls()) == 2, "fallback tab was duplicated"
        check_blocked_fallback(page, fixture)
    except Exception as error:
        try:
            error.add_note(timing or trace.snapshot())
            error.add_note((fixture.root / "scripts/lease.txt").read_text("ascii"))
        except OSError:
            error.add_note("Fallback trace unavailable")
        raise
    finally:
        ready.Close()
        trace.cdp.detach()


def check_blocked_fallback(page, fixture):
    fixture.phase = "blocked fallback"
    observed = []
    failures = []

    def hold_renderer(route):
        try:
            with launch_failure.tab_action(fixture, "blocked fallback hold"):
                status = fixture.wait_ready(time.monotonic() + STARTUP_TIMEOUT, reload=True)
                # Snapshot this probe before the controller issues more status reads
                # and the renderer releases its queued pongs.
                trace = (fixture.root / "scripts/lease.txt").read_text("ascii")
                observed.append((status["tab"], trace.split(" | ")[-1]))
                fixture.finish(fixture.control())
        except (AssertionError, OSError, subprocess.SubprocessError) as error:
            # Surface controller failures here, before Playwright defers them to browser.close.
            failures.append(error)
        finally:
            route.fulfill(status=204)

    # Without a worker, the renderer cannot answer the server probe during sync XHR.
    page.route("**/hold-fallback", hold_renderer, times=1)
    page.evaluate("""() => {
        const request = new XMLHttpRequest();
        request.open('GET', '/hold-fallback', false);
        request.send();
    }""")
    if failures:
        raise failures[0]
    assert len(observed) == 1
    tab, probe = observed[0]
    assert probe.endswith("probe clients=1 silent=1"), probe
    assert not tab, "blocked fallback retained its lease"
    assert len(fixture.activation_urls()) == 3, "blocked fallback did not trigger a new activation"


def test_launch(browser, scratch):
    fixture = LaunchFixture(scratch, "success")
    page = browser.new_page()
    paint = []
    page.expose_binding("startupPaint", lambda _: paint.append(time.monotonic()))
    page.add_init_script("""
        if (location.pathname === '/startup') {
          const observer = new PerformanceObserver(entries => {
            if (entries.getEntries().some(e => e.name === 'first-contentful-paint')) startupPaint();
          });
          observer.observe({type: 'paint', buffered: true});
        }
    """)
    started = time.monotonic()
    with fixture.claimed_ports(stop=True), fixture.observe("cold start"):
        cold = fixture.control()
        wait_for(fixture.activation_urls, "no cold browser activation")
        page.goto(fixture.activation_urls()[0], wait_until="commit")
        page.wait_for_url(fixture.origin + "/", timeout=35000)
        ready = time.monotonic()
        page.wait_for_timeout(150)
        print(f"Cold first paint: {(paint[0] - started):.3f}s. Same-tab ready: {(ready - started):.3f}s.")
        fixture.finish(cold)
        fixture.phase = "reload"
        pid = fixture.listener_pid()
        deadline = time.monotonic() + STARTUP_TIMEOUT
        with page.expect_worker(lambda worker: "/static/startup-client.js" in worker.url):
            page.reload(wait_until="domcontentloaded")
        # The lease must outlive the server's disconnect grace, proving that
        # this tab reconnected rather than just waiting out the grace period.
        page.wait_for_timeout(3250)
        status = fixture.wait_ready(deadline, reload=True)
        assert status.get("tab") is True, "room reload lost the launcher tab lease"
        assert status["pid"] == pid
        check_tab_worker(page, fixture)
        fixture.phase = "warm activation"
        fixture.finish(fixture.control())
        for launch in (fixture.control(), fixture.control()):
            fixture.finish(launch)
        assert len(fixture.activation_urls()) == 1, fixture.activation_urls()
        assert fixture.activation_urls()[0].startswith(fixture.origin + "/startup#")
        assert fixture.listener_pid() == pid
        trace = ReopenTrace(fixture.activations)
        page.once("close", trace.on_close)
        page.close()
        fixture.phase = "reopen"
        control_start = time.monotonic()
        reopen = fixture.control()
        wait_for_reopen(fixture, reopen, status["generation"], trace, control_start, server_pid=pid)
        next_page = browser.new_page()
        next_page.goto(fixture.activation_urls()[1])
        next_page.wait_for_url(fixture.origin + "/")
        fixture.finish(reopen)
        check_worker_fallback(next_page, fixture)
        next_page.close()


def test_paused_failure(browser):
    sys.path.insert(0, str(PROJECT))
    from aichat.server.startup_page import PAGE, RESERVE_HEADER, STATUS, StartupPage

    paused, release = Event(), Event()
    send_response = BaseHTTPRequestHandler.send_response

    def pause(handler, *args):
        if handler.path == STATUS:
            paused.set()
            release.wait(5)
        send_response(handler, *args)

    web, _, claim = free_ports(LaunchFixture.candidates)
    with cleanup(claim.Close), browser.new_page() as page:
        startup = StartupPage(web, PROJECT / "static/startup.html")
        startup.bind()

        def shutdown():
            try:
                startup.fail()
            finally:
                startup.close()

        with ThreadPoolExecutor(max_workers=1) as pool:
            try:
                reserve = Request(startup.origin + STATUS, headers={RESERVE_HEADER: "1"})
                with HTTP.open(reserve, timeout=1) as response:
                    key = json.load(response)["reservation"]
                with patch.object(BaseHTTPRequestHandler, "send_response", pause):
                    closing_server = pool.submit(shutdown)
                    wait_for(lambda: startup.failure, "failure not published")
                    page.goto(startup.origin + PAGE + "#" + key, wait_until="domcontentloaded")
                    assert paused.wait(5), "startup tab did not poll"
                    assert not startup._failure_seen.is_set(), "failure acknowledged before send_response"
                    assert not closing_server.done()
                    release.set()
                    expect(page.get_by_role("alert")).to_contain_text("Couldn't start aiChat")
                    closing_server.result(timeout=5)
                    assert startup._failure_seen.is_set()
            finally:
                release.set()
                if not startup.failure:
                    startup.close()


def test_failure(browser, scratch):
    fixture = LaunchFixture(scratch, "failure", fail=True)
    page = browser.new_page(reduced_motion="reduce")
    with fixture.claimed_ports(stop=True), cleanup(page.close), fixture.observe("startup failure"):
        launch = fixture.control()
        wait_for(fixture.activation_urls, "no failure browser activation")
        page.goto(fixture.activation_urls()[0], wait_until="domcontentloaded")
        expect(page.get_by_role("heading", name="Starting aiChat…")).to_be_visible()
        page.screenshot(path=scratch / "job251-loading.png")
        for route in ("/", "/api/ready", "/api/settings", "/static/index.html", "/mcp"):
            try:
                with HTTP.open(fixture.origin + route, timeout=1) as response:
                    raise AssertionError((route, response.status))
            except HTTPError as error:
                assert error.code == 404, (route, error.code)
        wrong_host = Request(fixture.origin + "/startup/status", headers={"Host": "localhost"})
        try:
            with HTTP.open(wrong_host, timeout=1) as response:
                raise AssertionError(("unexpected Host accepted", response.status))
        except HTTPError as error:
            assert error.code == 403, error.code
        assert fixture.port_is_closed(fixture.mcp), "MCP listened during the forced early initialization failure"
        expect(page.get_by_role("alert")).to_contain_text("Couldn't start aiChat")
        expect(page.get_by_role("alert")).not_to_contain_text("FIXTURE sensitive diagnostic")
        page.screenshot(path=scratch / "job251-failure.png")
        requests = []
        page.on("request", lambda request: requests.append((request.method, request.url)))
        page.get_by_role("button", name="Check again").click()
        page.wait_for_timeout(50)
        assert requests == [("GET", fixture.origin + "/startup/status")], requests
        output = fixture.finish(launch, success=False)
        assert "fixture line=" in output and "fixture child=" in output
        assert "child=not-spawned" not in output and "child=unknown" not in output
        assert "FIXTURE sensitive diagnostic" not in output
        wait_for(lambda: fixture.port_is_closed(fixture.web), "failed startup left the web listener")
        wait_for(lambda: fixture.port_is_closed(fixture.mcp), "failed startup left the MCP listener")


def test_tcp_query_errors():
    for rows in ([], [[1, 2], [3, 4]], [["49152", 1]], [[1, False]], [[0, 1]], [[1, 0]], [[65535, 2]]):
        with patch.object(subprocess, "Popen") as spawn:
            child = spawn.return_value.__enter__.return_value
            child.returncode = 0
            child.communicate.return_value = (json.dumps({"rows": rows}), "")
            try:
                dynamic_ports.__wrapped__()
            except ValueError as error:
                assert "WMI TCP range" in str(error)
            else:
                raise AssertionError(f"Accepted invalid TCP range: {rows!r}")

    with patch.object(subprocess, "Popen") as spawn:
        child = spawn.return_value.__enter__.return_value
        child.returncode = 17
        child.communicate.return_value = ("", "provider unavailable")
        try:
            dynamic_ports.__wrapped__()
        except RuntimeError as error:
            assert "17" in str(error) and "provider unavailable" in str(error)
        else:
            raise AssertionError("WMI failure lost")
        child.communicate.side_effect = subprocess.TimeoutExpired("WMI", 15)
        try:
            dynamic_ports.__wrapped__()
        except TimeoutError as error:
            assert "WMI" in str(error)
            child.kill.assert_called_once_with()
        else:
            raise AssertionError("WMI timeout lost")


def test_claim_errors():
    denied = win32api.error(winerror.ERROR_ACCESS_DENIED, "CreateMutex", "denied")
    with patch.object(win32event, "CreateMutex", side_effect=denied):
        assert claim_pair(20000) is None
    unexpected = win32api.error(winerror.ERROR_INVALID_HANDLE, "CreateMutex", "invalid handle")
    with patch.object(win32event, "CreateMutex", side_effect=unexpected):
        try:
            claim_pair(20000)
        except win32api.error as error:
            assert error is unexpected
        else:
            raise AssertionError("unexpected mutex error ignored")


def test_concurrent_ports():
    # Keep the first selector alive without binding. Use the high end of the
    # same range so the test does not ordinarily contend with real launches.
    # Share the machine-wide snapshot instead of running a second WMI query.
    dynamic = dynamic_ports()
    script = """
import sys
import win32api
from windows_fast_launch import LaunchFixture, free_ports
pair = free_ports(reversed(LaunchFixture.candidates), dynamic=range(*map(int, sys.argv[1:])))
print(*pair[:2], flush=True)
# The venv redirector may own Popen's PID. Kill the actual holder.
if sys.stdin.read(1):
    win32api.TerminateProcess(win32api.GetCurrentProcess(), 1)
"""
    with subprocess.Popen(
        [sys.executable, "-B", "-c", script, str(dynamic.start), str(dynamic.stop)],
        cwd=Path(__file__).parent, creationflags=HIDDEN,
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, errors="replace",
    ) as holder, cleanup(holder.kill):
        line = holder.stdout.readline()
        if not line:
            _, stderr = holder.communicate(timeout=5)
            raise AssertionError(f"Port selector exited before reporting ports: {holder.returncode}, {stderr}")
        web, mcp = map(int, line.split())
        assert holder.poll() is None
        second = free_ports(range(web, 19999, -4))
        assert {web, mcp}.isdisjoint(second[:2]), (web, mcp, second[:2])
        other_web, _, claim = second
        with cleanup(claim.Close):
            assert claim_pair(other_web) is None
        holder.communicate("x", timeout=5)
        assert holder.returncode == 1
        # Neither a normal close nor a killed process leaves a stale claim.
        for released in (web, other_web):
            reused = free_ports([released])
            with cleanup(reused[2].Close):
                assert reused[:2] == (released, released + 1)


def test_claim_inheritance(scratch):
    fixture = LaunchFixture(scratch, "inheritance")
    # Exercise the real hidden control() spawn with a small server that
    # stays alive even after the fixture releases its claim.
    fixture.helper.write_text(r"""
$listener = [Net.Sockets.TcpListener]::new([Net.IPAddress]::Loopback, [int]$env:AICHAT_PORT)
$listener.Start()
Write-Output 'listening'
$listener.AcceptTcpClient().Close()
""", "ascii")
    with ExitStack() as stack:
        with fixture.claimed_ports():
            child = stack.enter_context(fixture.control())
            stack.enter_context(cleanup(child.kill))
            assert child.stdout.readline().strip() == "listening"
            assert not os.get_handle_inheritable(int(fixture.claim))
            assert claim_pair(fixture.web) is None
        handle = claim_pair(fixture.web)
        assert handle is not None
        with cleanup(handle.Close):
            assert child.poll() is None


def test_late_listener(scratch):
    fixture = LaunchFixture(scratch, "late-listener")
    with fixture.claimed_ports(), socket.socket() as listener:
        fixture.fix_ports()
        listener.bind(("127.0.0.1", fixture.web))
        listener.listen()
        try:
            with fixture.observe("cold start"):
                fixture.finish(fixture.control())
        except AssertionError as error:
            assert "Another service is using the configured port." in str(error), error
            assert "child=not-spawned" in str(error), error
            notes = "\n".join(getattr(error, "__notes__", []))
            assert f"cold start web={fixture.web} mcp={fixture.mcp}" in notes, notes
            assert f"port {fixture.web} taken by PID {os.getpid()} (python.exe)" in notes, notes
        else:
            raise AssertionError("unexpected launch success with occupied web port")


def test_readiness_failure():
    # Exercise the actual quiet-launch cleanup without starting a server.
    for timeout in (False, True):
        child = Mock(returncode=7)
        child.communicate.return_value = ("controller failed", None)
        if timeout:
            child.communicate.side_effect = [
                subprocess.TimeoutExpired("controller", 45, output=b"partial"),
                ("controller failed", None),
            ]
        original = AssertionError("forced readiness failure")
        with (
            patch.object(LaunchFixture, "__init__", return_value=None),
            patch.object(LaunchFixture, "root", Path(__file__).parent, create=True),
            patch.object(LaunchFixture, "web", 0, create=True),
            patch.object(LaunchFixture, "mcp", 0, create=True),
            patch.object(LaunchFixture, "select_ports"),
            patch.object(LaunchFixture, "control", return_value=child),
            patch.object(LaunchFixture, "wait_ready", side_effect=original),
            patch.object(subprocess, "check_output", side_effect=OSError("lookup unavailable")),
            patch.object(LaunchFixture, "stop", side_effect=RuntimeError("stop failed")),
        ):
            try:
                test_quiet_and_foreign(None)
            except AssertionError as error:
                assert error is original, error
                notes = "\n".join(error.__notes__)
                assert "controller failed" in notes and "7" in notes and "stop failed" in notes, notes
                assert "listener lookup failed (OSError)" in notes, notes
                assert ("TimeoutExpired" in notes) == timeout, notes
            else:
                raise AssertionError("readiness failure lost")


def test_quiet_and_foreign(scratch):
    fixture = LaunchFixture(scratch, "quiet")
    with fixture.claimed_ports(stop=True), fixture.observe("quiet readiness"):
        # Occupy both picks before dispatch and keep them through readiness.
        with socket.socket() as web, socket.socket() as mcp:
            web.bind(("0.0.0.0", fixture.web))
            mcp.bind(("127.0.0.1", fixture.mcp))
            quiet = fixture.control(quiet=True)
            with cleanup(fixture.finish, quiet):
                assert fixture.web != web.getsockname()[1]
                assert fixture.mcp != mcp.getsockname()[1]
                fixture.wait_ready(time.monotonic() + STARTUP_TIMEOUT)
        assert not fixture.activation_urls()
    fixture = LaunchFixture(scratch, "foreign")
    with fixture.claimed_ports(), closing(socket.socket()) as listener:
        fixture.fix_ports()  # Deliberately test a foreign owner of the configured port.
        listener.bind(("127.0.0.1", fixture.web))
        listener.listen()
        diagnostic = fixture.finish(fixture.control(), success=False)
        assert "Another service is using the configured port." in diagnostic, diagnostic
        assert str(fixture.root) not in diagnostic, diagnostic
        assert not fixture.activation_urls()
        assert listener.getsockname()[1] == fixture.web


def test_regex_repair(browser, scratch, wheels, *, quiet, success=True):
    name = "repair-quiet" if quiet else "repair-interactive" if success else "repair-unavailable"
    fixture = LaunchFixture(scratch, name)
    site = (fixture.root / ".venv" / "Lib" / "site-packages").resolve(strict=True)
    assert site.is_relative_to(fixture.root.resolve(strict=True)), site
    for package in (site / "regex", *site.glob("regex-*.dist-info")):
        assert package.resolve(strict=True).parent == site, package
        shutil.rmtree(package)
    fixture.env.update(PIP_NO_INDEX="1", PIP_FIND_LINKS=str(wheels), PIP_NO_INPUT="1")
    if not quiet:
        ready_to_check = fixture.root / "allow-dependency-check"
        runner = fixture.root / "aichat" / "server" / "run.py"
        source = runner.read_text("utf-8")
        before_check = "            check_interactive_dependencies(data_dir)"
        assert source.count(before_check) == 1, "Interactive dependency check is missing"
        runner.write_text(source.replace(before_check, '''            until = time.monotonic() + 20
            while not (ROOT / "allow-dependency-check").exists():
                if time.monotonic() >= until:
                    raise TimeoutError("Startup tab did not paint before dependency verification")
                time.sleep(0.025)
            check_interactive_dependencies(data_dir)'''), "utf-8")
    python = fixture.root / ".venv" / "Scripts" / "python.exe"

    def import_regex():
        return subprocess.run(
            [str(python), "-B", "-c", "import regex"], cwd=fixture.root, env=fixture.env, timeout=10,
            check=False,
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=HIDDEN,
        )

    assert python.is_file() and import_regex().returncode != 0
    with fixture.claimed_ports(stop=True), fixture.observe(name):
        if quiet:
            fixture.fix_ports()
            child = subprocess.Popen(
                ["cmd.exe", "/d", "/c", r"windows\start.bat", "--no-pause"], cwd=fixture.root, env=fixture.env,
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                creationflags=HIDDEN, text=True, errors="replace",
            )
            fixture.finish(child)
            assert not fixture.activation_urls()
        else:
            child = fixture.control()
            wait_for(fixture.activation_urls, "interactive start with missing regex did not activate")
            page = browser.new_page()
            with cleanup(page.close):
                page.goto(fixture.activation_urls()[0])
                expect(page.get_by_role("heading", name="Starting aiChat")).to_be_visible()
                assert import_regex().returncode != 0
                assert fixture.request_status(time.monotonic() + STARTUP_TIMEOUT).get("state") == "starting"
                ready_to_check.touch()
                if not success:
                    try:
                        with HTTP.open(fixture.origin + "/api/ready", timeout=1) as response:
                            raise AssertionError(("room admitted during repair", response.status))
                    except HTTPError as error:
                        assert error.code == 404, error.code
                    assert fixture.port_is_closed(fixture.mcp), "MCP listened during failed repair"
                if success:
                    page.wait_for_url(fixture.origin + "/")
                    fixture.finish(child)
                else:
                    expect(page.get_by_role("alert")).to_contain_text(
                        "The local server stopped during startup.", timeout=25000,
                    )
                    expect(page.get_by_role("alert")).not_to_contain_text("regex")
                    assert page.url == fixture.origin + "/startup"
                    fixture.finish(child, success=False)
                    assert fixture.port_is_closed(fixture.web) and fixture.port_is_closed(fixture.mcp)
                    diagnostic = (fixture.root / "logs" / "server-startup.stderr.log").read_text("utf-8")
                    assert "Dependency repair exited with code 1" in diagnostic
                    assert import_regex().returncode != 0
                    print("Failed regex repair passed: sanitized page, local log, and closed listeners.")
                    return
        assert import_regex().returncode == 0
        fixture.wait_ready(time.monotonic() + STARTUP_TIMEOUT)
        print(f"Regex repair passed for {'quiet' if quiet else 'interactive'} startup.")


if __name__ == "__main__":
    scratch = Path(sys.argv[1]).resolve()
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True, executable_path=os.environ.get("AICHAT_TEST_BROWSER"))
        with cleanup(browser.close):
            test_tcp_query_errors()
            test_claim_errors()
            test_concurrent_ports()
            test_claim_inheritance(scratch)
            test_readiness_failure()
            test_reopen_diagnostics()
            test_reopen_failure_report()
            test_reopen_timing()
            test_late_listener(scratch)
            test_launch(browser, scratch)
            test_paused_failure(browser)
            test_failure(browser, scratch)
            test_quiet_and_foreign(scratch)
            if len(sys.argv) > 2:
                wheels = Path(sys.argv[2]).resolve(strict=True)
                for quiet in (False, True):
                    test_regex_repair(browser, scratch, wheels, quiet=quiet)
                empty = scratch / "no-wheels"
                empty.mkdir()
                test_regex_repair(browser, scratch, empty, quiet=False, success=False)
