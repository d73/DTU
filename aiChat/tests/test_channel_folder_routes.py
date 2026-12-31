"""Channel context checks at the router boundary, without filesystem or UI access."""

import asyncio
from unittest.mock import AsyncMock, Mock

import httpx
import pytest
from aichat.server import channel_work_folders as folders
from fastapi import FastAPI

LINK = {"channel": "dev", "revision": "v1"}
CONTEXT = {**LINK, "paths": ["a"], "instructions": "notes"}


@pytest.fixture
def routes(monkeypatch):
    store = Mock()
    store.matches.return_value = True
    store.context.return_value = (["a"], "")
    operator = Mock(return_value=True)
    publish = AsyncMock()
    app = FastAPI()
    app.include_router(folders.build_router(store, operator, publish, launcher=Mock()))
    monkeypatch.setattr(folders, "pick_folder", Mock(side_effect=OSError()))
    monkeypatch.setattr(folders, "resolve_folder", Mock(return_value={"status": "local", "path": "a"}))
    monkeypatch.setattr(folders, "inspect_folder", Mock(return_value={"status": "local", "path": "a"}))

    async def request(method, path, **kwargs):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            response = await client.request(method, "/api/channel-work-folders" + path, **kwargs)
            assert response.headers["cache-control"] == "no-store"
            return response.status_code, response.json()

    def call(*args, **kwargs):
        return asyncio.run(request(*args, **kwargs))

    return store, operator, publish, call


@pytest.mark.parametrize(("body", "error"), [
    ({}, "Invalid channel settings."),
    (dict(CONTEXT, paths=[""]), folders.INVALID),
    (dict(CONTEXT, instructions="é" * 32769), "Use UTF-8 Markdown up to 64 KiB."),
    (dict(CONTEXT, paths=["a", "b"]), "Folder 2 is already linked."),
])
def test_invalid_context_never_saves(routes, body, error):
    store, _, publish, call = routes
    assert call("PUT", "/context", json=body) == (400, {"error": error})
    store.save_context.assert_not_called()
    publish.assert_not_awaited()


@pytest.mark.parametrize("endpoint", ["/pick", "/context", "/validate", "/open"])
def test_revoked_before_body_read(routes, endpoint):
    _, operator, _, call = routes
    operator.return_value = False
    method = "PUT" if endpoint == "/context" else "POST"
    assert call(method, endpoint, content=b"{") == (403, {"error": folders.OPERATOR_REQUIRED})


def test_context_rechecks_after_resolution(routes):
    store, operator, publish, call = routes
    operator.side_effect = [True, True, False]
    assert call("PUT", "/context", json=CONTEXT) == (403, {"error": folders.OPERATOR_REQUIRED})
    operator.side_effect = None
    store.matches.side_effect = [True, False]
    assert call("PUT", "/context", json=CONTEXT) == (409, {"error": folders.STALE})
    store.save_context.assert_not_called()
    publish.assert_not_awaited()


def test_context_io_errors_and_unchanged_revision(routes, monkeypatch):
    store, _, publish, call = routes
    monkeypatch.setattr(folders, "read_instructions", Mock(side_effect=OSError()))
    assert call("GET", "/instructions", params=LINK) == (503, {"error": "Could not read channel instructions."})
    assert call("POST", "/pick", json=LINK) == (503, {"error": "Folder picker unavailable or timed out."})
    store.save_context.side_effect = [OSError(), "v1"]
    assert call("PUT", "/context", json=CONTEXT) == (503, {"error": "Could not save channel settings."})
    assert call("PUT", "/context", json=CONTEXT) == (200, {**LINK, "paths": ["a"]})
    publish.assert_not_awaited()


def test_bad_json_and_legacy_save_boundaries(routes):
    store, _, publish, call = routes
    assert call("POST", "/validate", content=b"{") == (400, {"error": folders.INVALID, "status": "invalid"})
    store.context.return_value = (["a", "b"], "")
    assert call("PUT", "", json=dict(LINK, path="a")) == (
        409, {"error": "Reopen channel settings to edit all links."},
    )
    store.save.assert_not_called()
    publish.assert_not_awaited()


@pytest.mark.parametrize(("path", "checks"), [
    ("/open", [True, False]),
    ("/pick", [True, False]),
    ("/validate", [True, False]),
    ("/validate", [True, True, False]),
    ("/context", [True, False]),
])
def test_operator_rechecks(routes, monkeypatch, path, checks):
    store, operator, publish, call = routes
    monkeypatch.setattr(folders, "pick_folder", lambda: "a")
    operator.side_effect = checks
    body = {"/validate": dict(LINK, path="a"), "/context": CONTEXT}.get(path, LINK)
    method = "PUT" if path == "/context" else "POST"
    assert call(method, path, json=body) == (403, {"error": folders.OPERATOR_REQUIRED})
    store.save.assert_not_called()
    publish.assert_not_awaited()


def test_stale_and_busy_requests(routes, monkeypatch):
    store, _, _, call = routes
    monkeypatch.setattr(folders, "pick_folder", lambda: call("POST", "/pick", json=LINK))
    assert call("POST", "/pick", json=LINK)[0] == 200
    nested = folders.resolve_folder.call_args.args[0]
    assert nested == (409, {"error": "A folder picker is already open."})
    store.matches.return_value = False
    assert call("GET", "/instructions", params=LINK)[0] == 409
    for channel in ("dev", None):
        assert call("POST", "/validate", json=dict(LINK, channel=channel, path="a")) == (
            409, {"error": folders.STALE, "status": "stale"},
        )
