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


@pytest.fixture
def target():
    case = fixtures.ImportExportApiTests()
    try:
        case.setUp()
        yield case
    finally:
        case.doCleanups()


def post_failure(case, files):
    response = case.client.post("/api/import", headers=case.browser, files=files)
    assert response.status_code == 500
    assert "private-path" not in response.text
    return response.json()


def test_failed_flush_excludes_memory_only_messages(target):
    files = target.archive_file()
    with patch.object(target.store, "flush_bulk", side_effect=OSError("private-path")):
        report = post_failure(target, files)
    assert target.store.get_recent()
    assert not fixtures.make_stores(target.root / "appdata")[0].get_recent()
    assert report["failed_section"] == "messages"
    assert report["committed"] == dict.fromkeys(PARTIAL["committed"], 0)
    assert report["missing_channels"] == []


def test_unreadable_log_does_not_claim_zero(target):
    files = target.archive_file()
    with (
        patch.object(target.jobs, "_write_text", side_effect=OSError("private-path")),
        patch.object(target.store, "persisted_import_counts", side_effect=PermissionError("private-path")),
    ):
        report = post_failure(target, files)
    assert report["committed"] == dict(PARTIAL["committed"], messages=None, links=None)


def test_job_exists_even_when_its_first_thread_write_fails(target):
    files = target.archive_file()
    with patch.object(target.jobs, "add_message", side_effect=OSError("private-path")):
        report = post_failure(target, files)
    assert report["committed"] == dict(PARTIAL["committed"], jobs=1)
    assert len(fixtures.make_stores(target.root / "appdata")[1].list_all()) == 1


def test_rule_failure_excludes_existing_messages_and_counts_saved_job(target):
    files = target.archive_file()
    target.store.add("other", "existing", uid="msg-root", channel="general")
    with patch.object(target.rules, "_save", side_effect=[None, OSError("private-path")]):
        # The first rule only appears to succeed. A runtime count would be wrong.
        report = post_failure(target, files)
    assert report["failed_section"] == "rules"
    assert report["committed"] == dict(PARTIAL["committed"], messages=1, jobs=1)
    assert report["missing_channels"] == ["planning"]


def test_summary_failure_only_counts_durable_updates(target):
    files = target.archive_file()
    target.summaries.write("general", "Old", "author", updated_at=1.0)
    save = target.summaries._file.save

    def fail_second(rows):
        if "planning" in rows:
            raise OSError("private-path")
        save(rows)

    with patch.object(target.summaries._file, "save", side_effect=fail_second):
        report = post_failure(target, files)
    assert report["failed_section"] == "summaries"
    assert report["committed"] == dict(PARTIAL["committed"], jobs=1, rules=2, summaries=1)
    assert len(target.summaries.get_all()) == 2
    assert len(fixtures.make_stores(target.root / "appdata")[3].get_all()) == 1


def test_settings_failure_reports_all_durable_sections(target):
    files = target.archive_file()
    target.settings_save.side_effect = OSError("private-path")
    report = post_failure(target, files)
    assert report["failed_section"] == "settings"
    assert report["committed"] == dict(PARTIAL["committed"], jobs=1, rules=2, summaries=2)
    assert report["missing_channels"] == ["planning"]
    target.reload.assert_not_awaited()


def test_failed_reload_does_not_report_a_saved_channel_as_missing(target):
    files = target.archive_file()
    settings = target.root / "appdata" / "config" / "settings.json"
    settings.parent.mkdir(exist_ok=True)
    target.settings_save.side_effect = lambda: settings.write_text('{"channels":["general","planning"]}')
    target.reload.side_effect = OSError("private-path")
    report = post_failure(target, files)
    assert report["failed_section"] == "reload"
    assert report["missing_channels"] == []
    assert report["committed"] == dict(PARTIAL["committed"], jobs=1, rules=2, summaries=2)
