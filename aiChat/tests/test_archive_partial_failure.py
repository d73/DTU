"""Characterize the commit boundary between messages and the first imported Job."""

from pathlib import Path
from unittest.mock import patch

import pytest

import test_archive_feature as fixtures
from aichat.server import app
from fastapi.testclient import TestClient


PARTIAL = {
    "ok": False,
    "partial": True,
    "error": "Import stopped while saving Jobs.",
    "failed_section": "jobs",
    "committed": {"messages": 2, "links": 1, "jobs": 0, "rules": 0, "summaries": 0},
    "missing_channels": ["planning"],
}


def test_first_job_write_failure_reports_committed_messages_and_reply():
    """Report only what survives reopening, without saving settings or broadcasting."""
    case = fixtures.ImportExportApiTests()
    try:
        case.setUp()
        files = case.archive_file()
        with (
            TestClient(case.client.app, base_url="http://localhost", client=("127.0.0.1", 50000),
                       raise_server_exceptions=False) as client,
            patch.object(case.jobs, "_write_text", side_effect=OSError("injected Job write failure")) as write,
        ):
            response = client.post("/api/import", headers=case.browser, files=files)

        write.assert_called_once()
        assert response.status_code == 500
        assert response.headers["content-type"] == "application/json"
        assert response.json() == PARTIAL
        assert app.room_settings["channels"] == ["general"]
        case.settings_save.assert_not_called()
        case.reload.assert_not_awaited()

        for messages, jobs, rules, summaries in (
            (case.store, case.jobs, case.rules, case.summaries),
            fixtures.make_stores(case.root / "appdata"),
        ):
            rows = {row["uid"]: row for row in messages.get_recent()}
            assert set(rows) == {"msg-root", "msg-reply"}
            assert rows["msg-reply"]["reply_to"] == rows["msg-root"]["id"]
            assert rows["msg-root"]["channel"] == "planning"
            assert jobs.list_all() == []
            assert rules.list_all() == []
            assert summaries.get_all() == {}
    finally:
        case.doCleanups()

def test_import_panel_shows_partial_counts_and_clears_on_next_import():
    playwright = pytest.importorskip("playwright.sync_api")
    static = Path(__file__).resolve().parents[1] / "static"
    index = (static / "index.html").read_text(encoding="utf-8")
    settings = index[index.index('<aside id="settings-bar"'):]
    with playwright.sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        page = browser.new_page()
        page.set_content(settings[:settings.index("</aside>") + len("</aside>")])
        page.add_script_tag(content=(static / "chat/panels.js").read_text(encoding="utf-8"))
        page.evaluate("""() => {
            document.querySelector('#settings-bar').removeAttribute('inert');
            document.querySelector('[data-section="server"]').open = true;
            window.sessionHeaders = () => ({});
            window.submitArchive = async data => {
                window.fetch = async () => Response.json(data, {status: data.ok ? 200 : 500});
                await importHistory({files: [new File([], 'sample.zip')]});
            };
        }""")
        page.evaluate("submitArchive", PARTIAL)
        alert = page.locator("#import-history-report")
        assert alert.count() == 1 and alert.is_visible()
        assert alert.get_attribute("role") == "alert"
        assert "History import incomplete" in alert.inner_text()
        assert PARTIAL["error"] in alert.inner_text()
        assert alert.locator("dd").all_text_contents() == ["2", "1", "0", "0", "0"]
        assert "#planning" in alert.inner_text() and "Add channel" in alert.inner_text()
        page.evaluate("submitArchive", dict(PARTIAL, committed=dict(PARTIAL["committed"], links=None),
                                            missing_channels=["planning", "support", "<img>"]))
        assert alert.locator("dd").all_text_contents()[1] == "Unknown"
        assert "#support" in alert.inner_text() and "#<img>" in alert.inner_text()
        assert not alert.locator("img").count()
        page.evaluate("submitArchive", {"ok": True, "sections": {"messages": {"created": 1}}})
        assert not alert.is_visible()
        assert page.locator("#import-history-btn").is_enabled()
        browser.close()
