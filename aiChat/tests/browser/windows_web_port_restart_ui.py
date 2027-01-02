"""Opt-in browser and Windows controller check on disposable loopback listeners."""

import json
import os
import socket
import sys
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from pathlib import Path
from uuid import uuid4

from playwright.sync_api import expect, sync_playwright
from side_panel_restore import mock_markdown
from web_port_settings import open_port_settings

TESTS = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(TESTS.parent), str(TESTS)]

from aichat.common.web_ports import read_runtime
from browser._support.restart_trace import RestartTrace, initial_ready_request
from browser._support.stop_trace import StopTrace
from test_windows_web_port_restart import WindowsWebPortRestartTests


class BrowserPortRestart(WindowsWebPortRestartTests):
    def test_unconfirmed_restart(self):
        import win32con
        import win32file

        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True, executable_path=os.environ.get("AICHAT_TEST_BROWSER"))
            page = browser.new_page(viewport={"width": 360, "height": 800})
            trace = StopTrace(page)
            other = browser.new_page()
            for tab in (page, other):
                mock_markdown(tab)
                tab.clock.install()
                tab.goto(f"http://127.0.0.1:{self.old}/")
                tab.wait_for_function("() => ws?.readyState === WebSocket.OPEN && historyReceived")
            panel, _ = open_port_settings(page)
            restart = panel.get_by_role("button", name="Restart", exact=True)
            banner = page.locator("#restart-unconfirmed")
            log = self.root / "logs/server-startup.stderr.log"

            def startup_stopped(_socket):
                # The traceback precedes controller teardown. Wait for both before recovery.
                try:
                    with (log.parent / "server-control.lock").open("rb"):
                        return "SettingsReadError" in log.read_text("utf-8", errors="replace")
                except (PermissionError, FileNotFoundError):
                    return False

            settings = self.root / "config/settings.json"
            settings.write_bytes(b"{}")
            handle = win32file.CreateFile(
                str(settings), win32con.GENERIC_READ, 0, None, win32con.OPEN_EXISTING, 0, None,
            )
            try:
                page.once("dialog", lambda dialog: dialog.accept())
                with page.expect_response("**/api/settings/server", timeout=30000) as result:
                    trace.click(lambda: read_runtime(self.data_dir)["pid"])
                    restart.click()
                self.assertEqual(result.value.status, 202)
                expect(panel.locator("#server-action-status")).to_contain_text("Restart requested")
                trace.wait(page, startup_stopped, log, self.old, self.mcp)
                expect(banner).to_be_hidden()
                for tab in (page, other):
                    tab.clock.fast_forward(86_000)
                expect(banner).to_be_visible()
                expect(banner).to_contain_text("Couldn't confirm restart")
                expect(banner.locator("code")).to_have_text(r"logs\server-startup.stderr.log")
                self.assertTrue(banner.evaluate("el => el.scrollWidth <= el.clientWidth"))
                expect(other.locator("#restart-unconfirmed")).to_be_hidden()
                expect(restart).to_be_disabled()
                expect(panel.get_by_role("button", name="Shutdown", exact=True)).to_be_disabled()
                if os.environ.get("AICHAT_RESTART_SCREENSHOT"):
                    page.screenshot(path=os.environ["AICHAT_RESTART_SCREENSHOT"])
                page.evaluate("navigator.clipboard.writeText = async text => { window.copied = text; }")
                banner.get_by_role("button", name="Copy path").click()
                expect(banner.get_by_role("status")).to_have_text("Copied")
                self.assertEqual(page.evaluate("window.copied"), r"logs\server-startup.stderr.log")
            finally:
                handle.Close()
            with page.expect_event("load", timeout=60000):
                self.control("start")
            page.wait_for_function("() => ws?.readyState === WebSocket.OPEN && historyReceived")
            expect(banner).to_be_hidden()
            self.prove_running(self.old)
            browser.close()

    def test_server_controls(self):
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True, executable_path=os.environ.get("AICHAT_TEST_BROWSER"))
            page = browser.new_page(viewport={"width": 360, "height": 800})
            mock_markdown(page)
            page.goto(f"http://127.0.0.1:{self.old}/")
            loaded_ns = time.monotonic_ns()
            page.wait_for_function("() => ws?.readyState === WebSocket.OPEN")
            panel, _ = open_port_settings(page)
            restart = panel.get_by_role("button", name="Restart", exact=True)
            shutdown = panel.get_by_role("button", name="Shutdown", exact=True)
            expect(panel.locator("#server-controls")).not_to_contain_text("Server controls")
            expect(restart).to_be_visible()
            expect(shutdown).to_be_visible()
            self.assertTrue(panel.evaluate("el => el.scrollWidth <= el.clientWidth"))
            self.assertAlmostEqual(restart.bounding_box()["y"], shutdown.bounding_box()["y"], delta=1)
            if os.environ.get("AICHAT_SERVER_SCREENSHOT"):
                panel.locator("summary").scroll_into_view_if_needed()
                box = panel.bounding_box()
                box["height"] = shutdown.bounding_box()["y"] + shutdown.bounding_box()["height"] - box["y"] + 18
                page.screenshot(path=os.environ["AICHAT_SERVER_SCREENSHOT"], clip=box)
            requests = []
            page.on("request", lambda req: requests.append(req.url) if req.url.endswith("/api/settings/server") else None)
            for button in (shutdown, restart):
                page.once("dialog", lambda dialog: dialog.dismiss())
                button.press("Enter")
            self.assertEqual(requests, [])
            page.route("**/api/settings/server", lambda route: route.fulfill(
                status=409, json={"error": "Server busy."}), times=1)
            page.once("dialog", lambda dialog: dialog.accept())
            restart.press("Enter")
            expect(panel.locator("#server-action-status")).to_have_text("Server busy.")
            expect(restart).to_be_enabled()
            expect(restart).to_be_focused()
            self.prove_running(self.old, ready_request=partial(initial_ready_request, self, loaded_ns))
            trace = RestartTrace(page)
            previous = read_runtime(self.data_dir)["pid"]
            page.once("dialog", lambda dialog: dialog.accept())
            with page.expect_response("**/api/settings/server", timeout=30000) as result:
                restart.click()
            self.assertEqual(result.value.status, 202)
            page.wait_for_event("load", timeout=60000)
            page.wait_for_function("() => ws?.readyState === WebSocket.OPEN")
            expect(page.locator("#restart-unconfirmed")).to_be_hidden()
            self.assertNotEqual(previous, read_runtime(self.data_dir)["pid"])
            trace.prove_running(self)
            browser.close()

    def fail_candidate(self):
        launcher = self.root / "scripts/run.py"
        launcher.write_text(
            'import sys as _test_sys\n'
            'if "--web-port-candidate" in _test_sys.argv:\n'
            '    raise SystemExit("fixture candidate startup failure")\n'
            + launcher.read_text("utf-8"), "utf-8",
        )

    def test_rollback_notifies_surviving_listener(self):
        self.stage(self.old, self.new)
        previous = read_runtime(self.data_dir)["pid"]
        # Redirect this fixture's marker so the running watcher cannot consume it first.
        script = self.root / "windows/server_ctl.ps1"
        source = script.read_text("utf-8")
        marker = "logs/web-port-refresh"
        self.assertEqual(source.count(marker), 1)
        script.write_text(source.replace(marker, "logs/fixture-refresh"), "utf-8")
        with socket.socket() as obstruction:
            obstruction.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            obstruction.bind(("127.0.0.1", self.new))
            obstruction.listen()
            self.control("restart", 1)
        self.prove_running(self.old)
        self.assertEqual(read_runtime(self.data_dir)["pid"], previous)
        self.assertEqual(self.settings(self.old)["error"]["code"], "port_in_use")
        self.assertEqual((self.root / "logs/fixture-refresh").read_bytes(), str(previous).encode("ascii"))

    def test_rollback_refreshes_early_tabs(self):
        import win32event

        self.stage(self.old, self.new)
        self.fail_candidate()
        # Hold the disposable controller after the old port is ready but before finish.
        name = "rollback-" + uuid4().hex
        ready = win32event.CreateEvent(None, True, False, name + "-ready")
        release = win32event.CreateEvent(None, True, False, name + "-release")
        script = self.root / "windows/server_ctl.ps1"
        source = script.read_text("utf-8")
        finish = """$null = Invoke-PortState @('finish', "$($Attempt.new_port)", $Result)"""
        self.assertEqual(source.count(finish), 1)
        gate = f"""[void][Threading.EventWaitHandle]::OpenExisting('{name}-ready').Set()
    if (-not [Threading.EventWaitHandle]::OpenExisting('{name}-release').WaitOne(60000)) {{ throw 'Gate timeout' }}
    """
        script.write_text(source.replace(finish, gate + finish), "utf-8")

        with sync_playwright() as playwright, ThreadPoolExecutor(max_workers=1) as pool:
            browser = playwright.chromium.launch(headless=True, executable_path=os.environ.get("AICHAT_TEST_BROWSER"))

            def open_tab(viewer=False):
                page = browser.new_page()
                mock_markdown(page)
                if viewer:
                    # Forwarded requests cannot act as the local operator.
                    page.route("**/api/settings", lambda route: route.continue_(
                        headers={**route.request.headers, "forwarded": "for=192.0.2.1"}))
                page.goto(f"http://127.0.0.1:{self.old}/")
                page.wait_for_function("() => ws?.readyState === WebSocket.OPEN && historyReceived")
                page.evaluate("window.earlyTab = true")
                return page, *open_port_settings(page)

            restart = pool.submit(self.control, "restart", 1)
            try:
                self.assertEqual(win32event.WaitForSingleObject(ready, 60000), win32event.WAIT_OBJECT_0)
                operator = open_tab()
                viewer = open_tab(viewer=True)
                for _, panel, field in (operator, viewer):
                    expect(field).to_have_value(str(self.new))
                    expect(field).to_have_js_property("readOnly", True)
                    expect(panel.locator("#web-port-pending")).to_be_visible()
            finally:
                win32event.SetEvent(release)
            restart.result()
            fresh = open_tab()
            for page, panel, field in (fresh, operator, viewer):
                expect(field).to_have_value(str(self.old))
                expect(field).to_have_js_property("readOnly", page is viewer[0])
                expect(panel.locator("#web-port-pending")).to_be_hidden()
                expect(panel.get_by_role("alert")).to_have_text(
                    f"Port {self.new} couldn’t start. Still running on {self.old}. The pending change was cleared.",
                )
                self.assertTrue(page.evaluate("window.earlyTab"))
            browser.close()

    def test_browser_stage_switch_and_rollback(self):
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(
                headless=True, executable_path=os.environ.get("AICHAT_TEST_BROWSER"),
            )
            first = browser.new_page(viewport={"width": 1240, "height": 850})
            second = browser.new_page(viewport={"width": 360, "height": 800})
            problems = []
            frames = []

            def incoming(message):
                event = json.loads(message)
                if event.get("type") == "settings" and event["data"].get("web_port"):
                    frames.append(event["data"]["web_port"])

            second.on("websocket", lambda websocket: websocket.on("framereceived", incoming))
            for page in (first, second):
                mock_markdown(page)
                page.on("pageerror", lambda error: problems.append(str(error)))

            def open_at(page, port):
                url = f"http://127.0.0.1:{port}/"
                # Rollback keeps the same URL. A rejected session automatically reloads
                # both tabs, so a competing goto can cancel the in-flight navigation.
                if page.url != url:
                    page.goto(url)
                page.wait_for_function("() => typeof ws !== 'undefined' && ws?.readyState === WebSocket.OPEN && historyReceived")
                panel, field = open_port_settings(page)
                expect(field).to_be_editable()
                expect(field).to_have_value(str(port))
                expect(panel.locator("#web-port-help")).to_contain_text(f"Running on {port}.")
                return panel, field

            def stage(field, requested):
                field.fill(str(requested))
                field.press("Enter")

            first_panel, first_field = open_at(first, self.old)
            second_panel, second_field = open_at(second, self.old)
            stage(first_field, self.new)
            expect(second_field).to_have_value(str(self.new))
            expect(second_panel.locator("#web-port-active")).to_contain_text(f"running on {self.old}")
            self.assertTrue(any(item["pending_port"] == self.new for item in frames), frames)
            pending_url = first_panel.locator("#web-port-new-url").text_content()
            self.assertEqual(pending_url, f"http://127.0.0.1:{self.new}/")
            self.prove_running(self.old)

            self.control("restart")
            self.prove_running(self.new)
            with self.assertRaises(OSError):
                socket.create_connection(("127.0.0.1", self.old), timeout=1)
            first_panel, first_field = open_at(first, self.new)
            _, second_field = open_at(second, self.new)
            expect(first_panel.locator("#web-port-pending")).to_be_hidden()
            self.assertIsNone(self.settings(self.new)["pending_port"])
            self.assertEqual(first.url, pending_url)

            stage(first_field, self.other)
            expect(second_field).to_have_value(str(self.other))
            old_pid = read_runtime(self.data_dir)["pid"]
            self.fail_candidate()
            # Exercise the staged tab past the deadline before running the real controller.
            # A successful port move also leaves this origin offline.
            first.clock.install()
            first.route("**/api/settings/server", lambda route: route.fulfill(
                status=202, json={"accepted": True}), times=1)
            first.once("dialog", lambda dialog: dialog.accept())
            first_panel.get_by_role("button", name="Restart", exact=True).click()
            expect(first_panel.locator("#server-action-status a")).to_contain_text(str(self.other))
            first.clock.fast_forward(86_000)
            first.evaluate("window.WebPortSettings.checkRestart()")
            expect(first.locator("#restart-unconfirmed")).to_be_hidden()

            # The listener can serve HTML before the controller commits rollback.
            # Use the original blocking restart to verify the final warning on both tabs.
            self.control("restart", 1)
            self.prove_running(self.new)
            self.assertNotEqual(read_runtime(self.data_dir)["pid"], old_pid)
            self.assertEqual(self.settings(self.new)["error"], {
                "code": "startup_failed", "attempted_port": self.other,
            })
            for page in (first, second):
                panel, _ = open_at(page, self.new)
                expect(page.locator("#restart-unconfirmed")).to_be_hidden()
                expect(panel.locator("#web-port-pending")).to_be_hidden()
                expect(panel.get_by_role("alert")).to_have_text(
                    f"Port {self.other} couldn’t start. Still running on {self.new}. The pending change was cleared.",
                )
            self.assertEqual(self.store.read()["active_port"], self.new)
            self.assertFalse(problems, problems)
            browser.close()


if __name__ == "__main__":
    suite = unittest.TestSuite([BrowserPortRestart("test_claims_survive_stop_and_staged_switch"),
                                BrowserPortRestart("test_unconfirmed_restart"),
                                BrowserPortRestart("test_server_controls"),
                                BrowserPortRestart("test_rollback_notifies_surviving_listener"),
                                BrowserPortRestart("test_rollback_refreshes_early_tabs"),
                                BrowserPortRestart("test_browser_stage_switch_and_rollback")])
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    raise SystemExit(not result.wasSuccessful() or bool(result.skipped))
