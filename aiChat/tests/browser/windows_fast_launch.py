"""Hidden Windows controller and headless browser test for the startup tab."""

import json
import os
import shutil
import socket
import subprocess
import sys
import time
import traceback
import uuid
from contextlib import ExitStack, closing, contextmanager
from functools import cache
from http.client import HTTPException
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener

import win32api
import win32event
import win32job
import winerror
from playwright.sync_api import expect, sync_playwright

PROJECT = Path(__file__).resolve().parents[2]
HIDDEN = subprocess.CREATE_NO_WINDOW
STARTUP_TIMEOUT = 35
HTTP = build_opener(ProxyHandler({}))
CONTROLLER = r"""
param($Root, $Action, $Activations, [switch]$Quiet)
function global:Start-Process {
    param($FilePath, $ArgumentList, $WorkingDirectory, $WindowStyle, [switch]$PassThru)
    if ($FilePath -like 'http://127.0.0.1:*') {
        [IO.File]::AppendAllLines($Activations, [string[]]@($FilePath))
        return
    }
    Microsoft.PowerShell.Management\Start-Process -FilePath $FilePath -ArgumentList $ArgumentList `
        -WorkingDirectory $WorkingDirectory -WindowStyle $WindowStyle -PassThru:$PassThru
}
if ($Action -eq 'start' -and -not $Quiet) {
    & (Join-Path $Root 'windows\server_ctl.ps1') $Action -Interactive
} else {
    & (Join-Path $Root 'windows\server_ctl.ps1') $Action
}
exit $LASTEXITCODE
"""


def wait_for(predicate, description, timeout=STARTUP_TIMEOUT):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        result = predicate()
        if result:
            return result
        time.sleep(0.025)
    raise AssertionError(description)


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


def free_ports(candidates, *, dynamic=None):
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


class LaunchFixture:
    # Two disjoint pairs per block of four. DirectFixture takes the second.
    candidates = range(20000, 49000, 4)

    def __init__(self, scratch, name, *, fail=False):
        self.root = scratch / name
        self.root.mkdir()
        self.activations = self.root / "activations.txt"
        self.helper = self.root / "record-activations.ps1"
        self.helper.write_text(CONTROLLER, encoding="ascii")
        for folder in ("aichat", "windows", "static", "config", "patterns", "session_templates"):
            shutil.copytree(PROJECT / folder, self.root / folder, ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copytree(PROJECT / "scripts", self.root / "scripts")
        (self.root / "tools").mkdir()
        shutil.copy2(PROJECT / "tools/requirements.txt", self.root / "tools")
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
        with cleanup(self.stop if stop else self.release_ports):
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
        self.fix_ports()
        return self._control(action, quiet=quiet)

    def _control(self, action, *, quiet):
        args = ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                "-File", str(self.helper), str(self.root), action, str(self.activations)]
        if quiet:
            args.append("-Quiet")
        return subprocess.Popen(
            args, cwd=self.root, env=self.env, creationflags=HIDDEN, stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace",
        )

    @staticmethod
    def finish(process, *, success=True):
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
        assert (process.returncode == 0) == success, (process.returncode, output)
        return output

    @contextmanager
    def observe(self, phase):
        self.phase = phase
        try:
            yield
        except Exception as error:
            note = f"{self.phase} web={self.web} mcp={self.mcp}"
            try:
                table = subprocess.check_output(
                    ["netstat.exe", "-ano", "-p", "tcp"], creationflags=HIDDEN, timeout=5,
                )
                listeners = []
                for line in table.splitlines():
                    fields = line.split()
                    if len(fields) < 5 or fields[2] != b"0.0.0.0:0":
                        continue
                    port = int(fields[1].rsplit(b":", 1)[-1])
                    if port in (self.web, self.mcp):
                        listeners.append(f"listener PID {int(fields[-1])} on port {port}")
                note += ", " + (", ".join(listeners) or "no listeners observed")
            except Exception as lookup:  # noqa: BLE001 - optional diagnostics must never replace a test failure
                note += f", listener lookup failed ({type(lookup).__name__})"
            error.add_note(note)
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
        with page.expect_websocket(lambda socket: "/startup/client" in socket.url):
            page.reload(wait_until="domcontentloaded")
        # The lease must outlive the server's disconnect grace, proving that
        # this tab reconnected rather than just waiting out the grace period.
        page.wait_for_timeout(3250)
        status = fixture.wait_ready(deadline, reload=True)
        assert status.get("tab") is True, "room reload lost the launcher tab lease"
        assert status["pid"] == pid
        fixture.phase = "warm activation"
        fixture.finish(fixture.control())
        for launch in (fixture.control(), fixture.control()):
            fixture.finish(launch)
        assert len(fixture.activation_urls()) == 1, fixture.activation_urls()
        assert fixture.activation_urls()[0].startswith(fixture.origin + "/startup#")
        assert fixture.listener_pid() == pid
        page.close()
        fixture.phase = "reopen"
        reopen = fixture.control()
        wait_for(lambda: len(fixture.activation_urls()) == 2, "closed tab was not reopened")
        next_page = browser.new_page()
        next_page.goto(fixture.activation_urls()[1])
        next_page.wait_for_url(fixture.origin + "/")
        fixture.finish(reopen)
        next_page.close()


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
        fixture.finish(launch, success=False)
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
            notes = "\n".join(getattr(error, "__notes__", []))
            assert f"cold start web={fixture.web} mcp={fixture.mcp}" in notes, notes
            assert f"listener PID {os.getpid()} on port {fixture.web}" in notes, notes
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
            test_late_listener(scratch)
            test_launch(browser, scratch)
            test_failure(browser, scratch)
            test_quiet_and_foreign(scratch)
            if len(sys.argv) > 2:
                wheels = Path(sys.argv[2]).resolve(strict=True)
                for quiet in (False, True):
                    test_regex_repair(browser, scratch, wheels, quiet=quiet)
                empty = scratch / "no-wheels"
                empty.mkdir()
                test_regex_repair(browser, scratch, empty, quiet=False, success=False)
