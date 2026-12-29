"""Optional headless contract check. No running service or live profile needed."""
import unittest
from pathlib import Path

try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright = None


@unittest.skipUnless(sync_playwright, "headless checks require Playwright")
class InspectorTest(unittest.TestCase):
    def test_examples(self):
        calls = []
        static = Path(__file__).resolve().parents[1] / "static"

        def serve(route):
            path = route.request.url.split("localhost/")[1]
            if not path.startswith("api/"):
                route.fulfill(path=static / (path or "index.html"))
                return
            op = path[4:]
            body = route.request.post_data_json
            calls.append((op, body))
            ref = body.get("ref", "Job:112")
            kind, key = ref.split(":")
            action = "presence" if kind == "Workspace" else "complete"
            dump = {"type": kind, "id": key, "revision": 4, "fields": {"title": "<script>"},
                        "relations": {"workspace": "Workspace:lead"}, "history": [],
                        "actions": [{"name": action, "allowed": key != "110", "inputSchema": {"connected": "integer"} if kind == "Workspace" else {}}],
                        "definition": {"schema": {}, "rules": [], "view": {}, "origins": {}, "version": 2}}
            result = {"request": body, "before": [{"rule": "review", "decision": "replace"}],
                          "changes": {"state": "Review"}, "effects": [{"rule": "review",
                          "target": ref, "text": "Request review"}], "partial": key == "110",
                          "recorded": {"state": "Closed"}}
            responses = {"list": [{"ref": r, "label": r} for r in
                                  ("Job:112", "Workspace:lead", "Job:110")],
                         "examples": {"rules": [action]}, "preview": result, "invoke": result,
                         "activate": dump, "dump": dump}
            route.fulfill(json=responses[op])

        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            page = browser.new_page()
            page.set_default_timeout(3000)
            page.route("**/*", serve)
            page.on("dialog", lambda dialog: dialog.accept())
            page.goto("http://localhost/")
            click = lambda name: page.get_by_role("button", name=name, exact=True).click()
            for ref in ("Job:112", "Workspace:lead", "Job:110"):
                page.locator("nav button").filter(has_text=ref).click()
                page.locator("h1").filter(has_text=ref).wait_for()
                click("Definition")
                click("Load example")
                page.locator("#rules").wait_for()
                click("Dry-run preview")
                page.get_by_text("Suppressed after-hook effects").wait_for()
                self.assertEqual(calls[-1][0], "preview")
                self.assertEqual(calls[-1][1]["input"], {"connected": 0} if "lead" in ref else {})
                if ref == "Job:110":
                    self.assertTrue(page.is_disabled("#execute"))
                    self.assertTrue(page.get_by_text("Activate", exact=True).is_disabled())
                    continue
                if ref == "Job:112":
                    click("Activate")
                    page.locator("#state").wait_for()
                    self.assertEqual(calls[-1], ("activate", {"ref": ref, "version": 2, "rules": ["complete"]}))
                    with page.expect_response("**/api/invoke"):
                        click("Execute")
                    self.assertTrue(next(b for op,b in calls if op == "invoke")["requestId"])
                else:
                    page.fill("#rules", "[]")
                    self.assertTrue(page.is_hidden("#result"))
            click("Night")
            click("Inspection mode")
            page.locator("#heading h1").click(button="right")
            click("Attach to composer · Job:110")
            page.keyboard.press("Escape")
            self.assertTrue(page.is_hidden("#banner"))
            self.assertIn("Job:110", page.inner_text("#chips"))
            browser.close()
