"""Exercise real wake writes without relying on filesystem speed."""

import asyncio
import json
import threading
from unittest.mock import AsyncMock, Mock, patch

from aichat.server import agents, mcp_bridge
from aichat.server.app import Application
from aichat.server.message_dispatch import MessageDispatcher
from aichat.server.web_routes.runtime import RuntimeHandlers
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient


def test_status_during_spool_and_ordered_dispatch(tmp_path):
    asyncio.run(check_dispatch(tmp_path))


async def check_dispatch(tmp_path):
    loop = asyncio.get_running_loop()
    registry = Mock()
    registry.get_all.return_value = {}
    registry.resolve_to_instances.side_effect = lambda name: [name]
    registry.get_instance.side_effect = lambda name: {"identity_id": name}
    wakes = agents.AgentTrigger(registry, tmp_path)
    wakes.is_available = Mock(return_value=True)
    wakes.mentions.history.sent = Mock(return_value=None)
    router = Mock()
    router.get_targets.return_value = ["one", "two"]
    router.is_paused.return_value = False
    router.parse_mentions.return_value = ["one", "two"]
    dispatcher = MessageDispatcher(
        get_loop=lambda: loop, get_store=Mock(), get_router=lambda: router,
        get_registry=lambda: registry, get_agents=lambda: wakes, get_agent_config=Mock(),
        list_active_jobs=Mock(), allowed_wake_target=Mock(), broadcast=AsyncMock(),
        broadcast_clear=AsyncMock(), broadcast_status=AsyncMock(), record_activity=AsyncMock(),
        store_session_draft=Mock(), logger=Mock(),
    )
    handlers = RuntimeHandlers(lambda: registry, lambda: wakes, lambda: router, dict, set, str)
    app = FastAPI()
    app.get("/api/status")(handlers.get_status)
    entered = asyncio.Event()
    release = threading.Event()
    events = []
    spool = agents._spool_trigger
    track = wakes.mentions.track

    def gated_spool(queue, entry):
        if not events:
            loop.call_soon_threadsafe(entered.set)
            # Safety bound so the broken synchronous implementation can unwind.
            assert release.wait(5), "event loop blocked in spool before GET could complete"
        spool(queue, entry)
        events.append(("write", queue.name, entry["mention_id"]))

    def tracked(identity, channel, message_id):
        track(identity, channel, message_id)
        events.append(("track", identity, message_id))

    second_echo = asyncio.Event()

    async def echo(msg):
        if msg["id"] == 2:
            second_echo.set()

    dispatcher._broadcast = echo

    def send(number):
        return asyncio.create_task(dispatcher.dispatch({
            "id": number, "text": "@one @two", "sender": "user", "sender_kind": "human",
        }))

    with (patch.object(agents, "_spool_trigger", gated_spool),
          patch.object(wakes.mentions, "track", tracked),
          patch.object(mcp_bridge.presence, "is_online", return_value=True)):
        tasks = [send(1)]
        try:
            await asyncio.wait_for(entered.wait(), 6)
            tasks.append(send(2))
            await asyncio.wait_for(second_echo.wait(), 2)
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
                response = await client.get("/api/status")
                assert response.json() == {"paused": False}
            assert not events
        finally:
            release.set()
            await dispatcher.shutdown_wakes()
            await asyncio.gather(*tasks)
    assert events == [(operation, name, number) for number in (1, 2)
                      for name in ("one", "two") for operation in ("write", "track")]


def test_shutdown_joins_worker_after_cancelled_waiter(tmp_path):
    asyncio.run(check_shutdown(tmp_path))


async def check_shutdown(tmp_path):
    loop = asyncio.get_running_loop()
    room = Application()
    room.agents = agents.AgentTrigger(None, tmp_path)
    entered = asyncio.Event()
    release = threading.Event()
    workers = []
    spool = agents._spool_trigger

    def held_write(queue, entry):
        workers.append(threading.current_thread())
        loop.call_soon_threadsafe(entered.set)
        assert release.wait(5)
        spool(queue, entry)

    executor = room.agents._wake_worker
    shutdown = executor.shutdown

    def drain(*, wait):
        assert wait
        release.set()
        shutdown(wait=wait)

    try:
        with patch.object(agents, "_spool_trigger", held_write), patch.object(executor, "shutdown", drain):
            async with room.app.router.lifespan_context(room.app):
                task = asyncio.create_task(room.agents.trigger("worker"))
                await asyncio.wait_for(entered.wait(), 3)
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
                assert task.cancelled()
            assert release.is_set(), "shutdown did not drain the worker"
            assert not workers[0].is_alive()
            assert len(list((tmp_path / "worker_queue.d").glob("*.json"))) == 1
    finally:
        release.set()
        shutdown(wait=True)


def test_late_wake_after_shutdown_is_written_once_inline(tmp_path):
    wakes = agents.AgentTrigger(None, tmp_path)
    wakes.shutdown()
    caller = threading.current_thread()
    original = wakes.trigger_sync

    def check_thread(*args, **kwargs):
        assert threading.current_thread() is caller
        original(*args, **kwargs)

    with patch.object(wakes, "trigger_sync", check_thread):
        asyncio.run(wakes.trigger("worker", message="late wake"))
    path, = (tmp_path / "worker_queue.d").glob("*.json")
    assert json.loads(path.read_text(encoding="utf-8"))["text"] == "late wake"


def test_agent_continue_reply_only_bypasses_guard_for_same_channel_status():
    store = Mock()
    parent = {"type": "chat", "channel": "dtu", "text": "/status"}
    store.get_by_id.return_value = parent
    broadcast = AsyncMock()
    dispatcher = MessageDispatcher(
        get_loop=Mock(), get_store=lambda: store, get_router=Mock(),
        get_registry=Mock(), get_agents=Mock(), get_agent_config=Mock(),
        list_active_jobs=Mock(), allowed_wake_target=Mock(), broadcast=broadcast,
        broadcast_clear=AsyncMock(), broadcast_status=AsyncMock(), record_activity=AsyncMock(),
        store_session_draft=Mock(), logger=Mock(),
    )
    msg = {"id": 2, "reply_to": 1, "sender": "one", "sender_kind": "agent", "channel": "dtu", "text": "@two /continue"}
    asyncio.run(dispatcher.dispatch(msg))
    broadcast.assert_awaited_once_with(msg)
    store.delete.assert_not_called()
    store.add.assert_not_called()

    parent["channel"] = "other"
    asyncio.run(dispatcher.dispatch(msg))
    broadcast.assert_awaited_once()
    store.delete.assert_called_once_with([2])
    store.add.assert_called_once_with(
        "system", "Loop guard: only humans can /continue. one tried to self-resume.", channel="dtu",
    )
