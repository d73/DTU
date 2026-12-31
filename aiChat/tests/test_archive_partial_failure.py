"""Characterize the commit boundary between messages and the first imported Job."""

from unittest.mock import patch

import test_archive_feature as fixtures
from aichat.server import app
from fastapi.testclient import TestClient


def test_first_job_write_failure_keeps_committed_messages_only():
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
        assert response.text == "Internal Server Error"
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
