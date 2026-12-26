"""Use a real HTTP handler with the packaged browser assets."""
import sqlite3
import threading
import unittest

from object_kernel.__main__ import server
from object_kernel.kernel import Kernel
from object_kernel.packages import DEFAULT, demo
from object_kernel.tests.test_inspector import sync_playwright


@unittest.skipUnless(sync_playwright, "headless checks require Playwright")
class BrowserProof(unittest.TestCase):
    def test_host(self):
        db = sqlite3.connect(":memory:", check_same_thread=False)
        self.addCleanup(db.close)
        k = Kernel(db, demo(), DEFAULT)
        http = server(k)
        self.addCleanup(http.server_close)
        thread = threading.Thread(target=http.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(http.shutdown)
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            page = browser.new_page()
            page.set_default_timeout(3500)
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.on("dialog", lambda d: d.accept())
            page.goto("http://" + http.host)

            def click(name):
                page.get_by_role("button", name=name, exact=True).click()

            for ref in ("Job:112", "Workspace:lead"):
                page.locator("nav button").filter(has_text=ref).click()
                page.locator("h1").filter(has_text=ref).wait_for()
                click("Definition")
                click("Load example")
                page.locator("#rules").wait_for()
                click("Dry-run preview")
                page.locator("#result").get_by_text("Suppressed after-hook effects").wait_for()
                click("Activate")
                page.locator("#state").wait_for()
                click("Execute")
                page.locator("h1").filter(has_text="rev 2").wait_for()
                if ref == "Job:112":
                    page.select_option("#action", label="approve")
                    click("Execute")
                    page.locator("h1").filter(has_text="rev 3").wait_for()
                    page.select_option("#action", label="reopen")
                    click("Execute")
                    page.locator("h1").filter(has_text="rev 4").wait_for()
                click("Definition")
                click("Undo (new revision)")
                page.locator("#state").wait_for()
            click("Night")
            self.assertFalse(errors)
            self.assertFalse(page.inner_text("#error"))
            browser.close()
        self.assertEqual(len(k.dump("Messages:112")["relations"]["items"]), 2)
        self.assertEqual(len(k.dump("Messages:dtu")["relations"]["items"]), 1)
