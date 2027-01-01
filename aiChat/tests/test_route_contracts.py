"""HTTP contracts shared by the messaging and rule route factories."""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import pytest
from aichat.server import archive, mcp_bridge
from aichat.server.rules_text import RuleTextError, StaleRulePreview
from aichat.server.web_routes import messaging, rules
from fastapi import FastAPI, WebSocket
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient

OPERATOR = {"error": "Local operator session required"}
READ_ONLY = {"error": "The system channel is read-only."}
MISSING = {"error": "message not found"}
OK = {"ok": True}
PREVIEW = "/api/rules/import/preview"
APPLY = "/api/rules/import/apply"


def check(response, status, expected):
    assert response.status_code == status
    if isinstance(expected, bytes):
        assert response.content == expected
    else:
        assert response.headers["content-type"] == "application/json"
        assert response.content == json.dumps(expected, ensure_ascii=False, separators=(",", ":")).encode()


def make_room(root):
    app = FastAPI()
    room = SimpleNamespace(
        store=Mock(), rules=Mock(), settings={"channels": ["general", "work"]},
        config={"images": {"upload_dir": root}}, operator=Mock(return_value="owner"),
        resolve=Mock(return_value=None), broadcast=AsyncMock(), imported=AsyncMock(), clear=AsyncMock(),
        refresh=Mock(return_value=17),
    )

    async def socket(ws: WebSocket):
        await ws.accept()
        await ws.send_text("connected")
        await ws.close()

    def missing(_):
        return JSONResponse(MISSING, 404)

    router = messaging.build_router(
        socket, get_config=lambda: room.config, get_store=lambda: room.store,
        get_archive_stores=lambda: (room.store, None, room.rules, None),
        get_room_settings=lambda: room.settings, resolve_agent_token=room.resolve,
        missing_message=missing, archive_imported=room.imported, operator_for=room.operator,
        broadcast_clear=room.clear, settings_path=lambda: root / "settings.json",
    )
    rules.add_routes(router, missing_message=missing, broadcast=room.broadcast,
                     refresh_interval=room.refresh, operator_for=room.operator)
    app.state.rule_store = room.rules
    app.state.rule_message_store = room.store
    app.state.job_service = Mock()
    app.include_router(router)
    room.client = TestClient(app)
    return room


@pytest.fixture
def room(tmp_path):
    current = make_room(tmp_path)
    with current.client:
        yield current


@pytest.mark.parametrize(("path", "location"), [
    ("/api/upload", ["body", "file"]), ("/api/import", ["body", "file"]), ("/api/inbox", ["body"]),
])
def test_required_body(room, path, location):
    check(room.client.post(path), 422, {"detail": [
        {"type": "missing", "loc": location, "msg": "Field required", "input": None},
    ]})


@pytest.mark.parametrize(("method", "path", "location"), [
    ("GET", "/api/messages?limit=x", ["query", "limit"]),
    ("GET", "/api/messages?since_id=x", ["query", "since_id"]),
    ("GET", "/api/messages/x", ["path", "msg_id"]),
    ("POST", "/api/messages/x/resolve_rule_proposal", ["path", "msg_id"]),
    ("POST", "/api/messages/x/demote_rule_proposal", ["path", "msg_id"]),
])
def test_numeric_parameters(room, method, path, location):
    check(room.client.request(method, path), 422, {"detail": [{
        "type": "int_parsing", "loc": location,
        "msg": "Input should be a valid integer, unable to parse string as an integer", "input": "x",
    }]})


def test_socket_and_live_store_lookups_are_per_router(room, tmp_path):
    with room.client.websocket_connect("/ws") as socket:
        assert socket.receive_text() == "connected"
    other = make_room(tmp_path)
    with other.client:
        for index, current in enumerate((other, room)):
            current.store = Mock()
            current.store.get_recent.return_value = [index]
            current.refresh.return_value = index
            current.rules.active_list.return_value = {}
            check(current.client.get("/api/messages"), 200, [index])
            current.store.get_recent.assert_called_once_with(50, channel=None)
            check(current.client.get("/api/rules/active"), 200, {"refresh_interval": index})


def test_read_messages(room):
    room.store.get_since.return_value = [{"id": 8}]
    check(room.client.get("/api/messages?since_id=7&channel=SYSTEM"), 200, [{"id": 8}])
    room.store.get_since.assert_called_once_with(7, channel="system")
    room.store.get_by_id.side_effect = [{"id": 8}, None]
    check(room.client.get("/api/messages/8"), 200, {"id": 8})
    check(room.client.get("/api/messages/9"), 404, MISSING)


def test_clear_system_history(room):
    path = "/api/history/clear"
    room.operator.return_value = None
    check(room.client.post(path), 403, OPERATOR)
    room.operator.return_value = "owner"
    for body in (None, {"channel": "work"}, {"channel": "system", "extra": True}):
        check(room.client.post(path, json=body), 400, {"error": "Specify the system channel"})
    check(room.client.post(path, json={"channel": "SYSTEM"}), 200, {"ok": True, "channel": "system"})
    room.store.clear.assert_called_once_with("system", allow_system=True)
    room.clear.assert_awaited_once_with("system")


def test_send_validation_and_identity(room):
    path = "/api/send"
    check(room.client.post(path), 401, {"error": "missing Authorization: Bearer <token>"})
    room.client.headers["Authorization"] = "Bearer fixture"
    check(room.client.post(path), 403, {"error": "invalid or expired token"})
    room.resolve.return_value = {"name": "author", "identity_id": "one", "base": "agent"}
    check(room.client.post(path, json={"text": " "}), 400, {"error": "text is required"})
    room.store.is_system_message.return_value = True
    for fields in ({"channel": "system"}, {"reply_to": 2}):
        check(room.client.post(path, json={"text": "hi", **fields}), 403, READ_ONLY)
    room.store.add.return_value = {"id": 4}
    check(room.client.post(path, json={"text": " hi ", "sender": "fake", "channel": "WORK"}), 200, {"id": 4})
    room.store.add.assert_called_once_with("author", "hi", channel="work", sender_kind="agent",
                                           sender_identity="one", sender_base="agent")


@pytest.mark.parametrize("dismiss", [False, True])
def test_inbox_access_and_dismissal(room, dismiss):
    def request():
        if dismiss:
            return room.client.post("/api/inbox", json=[[None, 2, 1.5]])
        return room.client.get("/api/inbox")

    room.operator.return_value = None
    denied = request()
    check(denied, 403, OPERATOR)
    room.operator.return_value = "owner"
    room.store.filter_inbox.return_value = [{"id": 2}]
    with patch.object(messaging, "unanswered", return_value=["item"]):
        result = request()
    check(result, 200, [{"id": 2}])
    room.store.filter_inbox.assert_called_once_with(["item"], [(None, 2, 1.5)] if dismiss else ())
    assert result.headers["cache-control"] == denied.headers["cache-control"] == "no-store"


def test_upload_limits_and_downloads(room, tmp_path):
    def upload(name):
        return room.client.post("/api/upload", files={"file": (name, b"abc")})

    room.config["attachments"] = {"allowed_extensions": [".txt"], "max_size_mb": 0}
    check(upload("bad.xyz"), 400, {"error": "unsupported file type: .xyz"})
    check(upload("large.txt"), 413, {"error": "file too large (max 0 MB)"})
    assert not list(tmp_path.iterdir())
    with patch.object(messaging, "uuid") as ids:
        ids.uuid4.return_value.hex = "abc"
        check(upload("pic.PNG"), 200, {"name": "pic.PNG", "url": "/uploads/abc.png", "size": 3,
                                      "media_type": "image/png", "kind": "image"})
        room.config["attachments"] = {}
        check(upload("doc.c++"), 200, {"name": "doc.c++", "url": "/uploads/abc.bin", "size": 3,
                                      "media_type": messaging.mimetypes.guess_type("doc.c++")[0] or "application/octet-stream",
                                      "kind": "file"})
    check(room.client.get("/uploads/abc.png"), 200, b"abc")
    document = room.client.get("/uploads/abc.bin")
    check(document, 200, b"abc")
    assert document.headers["content-disposition"] == 'attachment; filename="abc.bin"'
    assert document.headers["cache-control"] == "no-store"
    (tmp_path / "file.svg").write_bytes(b"<svg/>")
    svg = room.client.get("/uploads/file.svg")
    check(svg, 200, b"<svg/>")
    assert svg.headers["content-security-policy"] == "sandbox; default-src 'none'; style-src 'unsafe-inline'; img-src data:"
    assert svg.headers["x-content-type-options"] == document.headers["x-content-type-options"] == "nosniff"
    check(room.client.get("/uploads/%2E%2E"), 400, {"error": "invalid path"})
    check(room.client.get("/uploads/absent"), 404, {"error": "not found"})


def test_download_history(room):
    with patch.object(archive, "build_export", side_effect=[b"zip", OSError("offline")]), patch.object(messaging, "time") as clock:
        clock.strftime.return_value = "fixed"
        result = room.client.get("/api/export")
        check(result, 200, b"zip")
        assert result.headers["content-type"] == "application/zip"
        assert result.headers["content-disposition"] == 'attachment; filename="aichat-export-fixed.zip"'
        check(room.client.get("/api/export"), 500, {"error": "export failed: offline"})


def import_zip(room, name="history.ZIP"):
    return room.client.post("/api/import", files={"file": (name, b"zip")})


def test_archive_rejections(room):
    check(import_zip(room, "bad"), 400, {"error": "unsupported file type: expected .zip"})
    with patch.object(archive, "MAX_IMPORT_SIZE", 2):
        check(import_zip(room), 400, {"error": "file too large (max 0MB)"})
    with patch.object(archive, "import_archive", side_effect=archive.ArchiveImportDenied("denied")):
        check(import_zip(room), 403, {"error": "denied"})
    for report, code in (({}, 400), ({"error": "already running"}, 409), ({"partial": True}, 500)):
        with patch.object(archive, "import_archive", return_value=report):
            check(import_zip(room), code, report or {"error": "import failed"})
    room.imported.assert_not_awaited()


@pytest.mark.parametrize("failure", [None, "settings", "reload"])
def test_archive_commit_boundary(room, tmp_path, failure):
    report = {"ok": True, "channels": {"created": ["new"]}}

    def merge(content, messages, jobs, rule_store, summaries, channels, **options):
        assert options["can_restore_jobs"]()
        channels.append("new")
        return report

    if failure:
        room.imported.side_effect = OSError("private")
    if failure == "reload":
        (tmp_path / "settings.json").write_text('{"channels":["general","work","new"]}', encoding="utf-8")
    with patch.object(archive, "import_archive", merge):
        result = import_zip(room)
    room.imported.assert_awaited_once_with(True)
    assert room.settings["channels"] == ["general", "work", "new"]
    if not failure:
        check(result, 200, report)
        return
    message = "Import stopped while saving room settings." if failure == "settings" else "Import saved, but the room could not refresh."
    check(result, 500, {"ok": False, "partial": True, "error": message, "failed_section": failure,
                        "committed": dict.fromkeys(("messages", "links", "jobs", "rules", "summaries"), 0),
                        "missing_channels": []})


@pytest.mark.parametrize("operation", ["resolve", "demote"])
def test_proposal_guards(room, operation):
    path = f"/api/messages/4/{operation}_rule_proposal"
    for msg, code, expected in ((None, 404, MISSING), ({"channel": "system"}, 403, READ_ONLY),
                                ({"type": "chat"}, 400, {"error": "not a rule proposal"})):
        room.store.get_by_id.return_value = msg
        check(room.client.post(path), code, expected)
    room.store.update_message.assert_not_called()


@pytest.mark.parametrize(("action", "method", "status"), [
    ("activate", "activate", "activated"), ("draft", "make_draft", "drafted"), ("dismiss", "delete", "dismissed"),
])
def test_resolve_proposal(room, action, method, status):
    path = "/api/messages/4/resolve_rule_proposal"
    room.store.get_by_id.return_value = {"type": "rule_proposal", "metadata": {"rule_id": "3"}}
    room.store.update_message.side_effect = lambda _, changes: changes
    check(room.client.post(path, json={"action": "bad"}), 400, {"error": "invalid action"})
    update = getattr(room.rules, method)
    if action != "dismiss":
        update.return_value = False
        check(room.client.post(path, json={"action": action}), 409, {"error": "Rule no longer exists."})
        update.return_value = True
    expected = {"metadata": {"rule_id": "3", "status": status}}
    check(room.client.post(path, json={"action": action}), 200, expected)
    update.assert_called_with(3)
    room.broadcast.assert_awaited_once_with(json.dumps({"type": "edit", "message": expected}))


def test_demote_proposal(room):
    room.store.get_by_id.return_value = {"type": "rule_proposal", "metadata": {"rule_id": 3, "text": "original"}}
    room.store.update_message.return_value = None
    check(room.client.post("/api/messages/4/demote_rule_proposal"), 200, OK)
    room.rules.delete.assert_called_once_with(3)
    room.store.update_message.assert_called_once_with(4, {"type": "chat", "text": "original", "metadata": {}})
    room.broadcast.assert_not_awaited()


def test_rules_lists_and_freshness(room):
    room.rules.list_all.return_value = [{"id": 3}]
    room.rules.agent_freshness.return_value = {"reader": 7}
    check(room.client.get("/api/rules"), 200, [{"id": 3}])
    check(room.client.get("/api/rules/freshness"), 200, {"reader": 7})
    room.rules.active_list.return_value = {"epoch": 1}
    for agent, operator, role in ((None, "owner", None), (None, None, ""), ({"name": "reader"}, None, "QA")):
        room.client.app.state.resolve_rule_agent = Mock(return_value=agent)
        room.operator.return_value = operator
        with patch.object(mcp_bridge.roles, "get", return_value="QA"):
            check(room.client.get("/api/rules/active"), 200, {"epoch": 1, "refresh_interval": 17})
        room.rules.active_list.assert_called_with(role, name="reader" if agent else "")


def test_export_rules(room):
    errors = [{"line": 2, "message": "invalid"}]
    room.rules.export_text.side_effect = ["# Rules\n", RuleTextError(errors)]
    result = room.client.get("/api/rules/export")
    check(result, 200, b"# Rules\n")
    assert result.headers["content-disposition"] == 'attachment; filename="aichat-rules.txt"'
    check(room.client.get("/api/rules/export"), 422, {"errors": errors})


@pytest.mark.parametrize("path", [PREVIEW, APPLY])
def test_import_rules(room, path):
    room.operator.return_value = None
    check(room.client.post(path), 403, OPERATOR)
    room.operator.return_value = "owner"
    check(room.client.post(path, json={}), 422,
          {"errors": [{"line": 1, "message": "Provide rule text as a JSON string."}]})
    room.rules.preview_text.return_value = room.rules.apply_text.return_value = OK
    check(room.client.post(path, json={"text": "sample", "epoch": 0}), 200, OK)
    if path == APPLY:
        room.rules.apply_text.assert_called_once_with("sample", 0, "owner")
    else:
        room.rules.preview_text.assert_called_once_with("sample")


def test_apply_conflict_and_write_failure(room):
    for epoch in (-1, True, None):
        check(room.client.post(APPLY, json={"text": "a", "epoch": epoch}), 422,
              {"errors": [{"line": 1, "message": "Provide the epoch from the import preview."}]})
    room.rules.apply_text.side_effect = [StaleRulePreview("outdated"), OSError("private")]
    for code, message in ((409, "outdated"), (500, "Could not save the rules import.")):
        check(room.client.post(APPLY, json={"text": "a", "epoch": 1}), code, {"error": message})


def test_remind_and_sync(room):
    check(room.client.post("/api/rules/remind"), 200, OK)
    room.rules.set_remind.assert_called_once_with()
    room.broadcast.assert_awaited_once_with('{"type": "rules_remind", "data": {}}')
    path = "/api/rules/agent_sync/reader"
    check(room.client.post(path, content=b"{"), 400, {"error": "invalid json"})
    check(room.client.post(path, json={}), 200, OK)
    room.rules.report_agent_sync.assert_called_once_with("reader", 0)
    room.rules.clear_remind.assert_called_once_with()
