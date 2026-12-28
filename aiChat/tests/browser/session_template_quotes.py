"""Run directly with Playwright. Serve only synthetic data and local scripts."""

from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright

STATIC = Path(__file__).resolve().parents[2] / "static"
LABEL = """x" onmouseover="alert(1)' & <label>"""


def serve(route):
    path = urlsplit(route.request.url).path
    if path == "/":
        route.fulfill(content_type="text/html", body='<script src="/chat/sender.js"></script>')
    elif path == "/api/sessions/templates":
        route.fulfill(json=[{"id": LABEL, "description": LABEL, "name": LABEL, "roles": [LABEL], "is_custom": True}])
    elif path.endswith(".js") and STATIC in (script := (STATIC / path[1:]).resolve()).parents:
        route.fulfill(path=script, content_type="text/javascript")
    else:
        route.abort()


def main():
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        page = browser.new_page()
        page.route("**/*", serve)
        page.goto("http://fixture.test/")
        page.evaluate("""async () => {
            window.sessionHeaders = () => ({});
            window.orderAgentChoices = agents => agents;
            window.username = "Tester";
            const launcher = await import("/sessions/launcher.js");
            await launcher.fetchSessionTemplates();
            launcher.showSessionLauncher();
        }""")
        card = page.locator(".session-tmpl-card").first
        assert card.get_attribute("data-hint") == LABEL
        assert not page.locator("[onmouseover]").count()
        card.locator(".session-tmpl-delete").press("Enter")
        assert card.locator(".session-tmpl-delete-confirm").is_visible()
        card.locator(".session-inline-confirm-no").press("Enter")
        card.locator(".session-tmpl-preview").press("Space")
        assert page.locator(".session-cast-select").get_attribute("data-role") == LABEL
        assert not page.locator("[onmouseover]").count()
        browser.close()


if __name__ == "__main__":
    main()
