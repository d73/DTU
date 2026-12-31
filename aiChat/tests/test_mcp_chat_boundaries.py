"""MCP routing and read responses at the public tool boundary."""

import json
from unittest.mock import Mock

import pytest
from aichat.server import mcp_bridge as bridge


@pytest.fixture(autouse=True)
def isolate(monkeypatch):
    actor = ("worker", {"identity_id": "id", "base": "worker"}, None)
    monkeypatch.setattr(bridge, "_resolve_tool_actor", Mock(return_value=actor))
    for attr in ("store", "job_service", "jobs", "reads", "agents", "presence", "registry"):
        monkeypatch.setattr(bridge, attr, Mock())
    bridge.registry.get_bases.return_value = []
    bridge.registry.is_pending.return_value = False
    bridge.registry.is_agent_family.return_value = False
    bridge.registry.is_registered.return_value = False
    bridge.jobs.get.return_value = {"channel": "dev", "uid": "uid", "messages": []}
    bridge.reads.reply_target.return_value = (None, None)
    bridge.reads.cursor.return_value = None
    bridge.store.get_recent.return_value = []
    bridge.store.add.return_value = {"id": 4}


def test_default_destinations_and_decision_metadata():
    bridge.reads.reply_target.side_effect = [(None, "dev"), (2, "ignored")]
    assert bridge.chat_send("worker", "answer", choices=["yes", " "]) == "Sent (id=4)"
    sent = bridge.store.add.call_args.kwargs
    assert sent["channel"] == "dev" and sent["msg_type"] == "decision"
    assert sent["metadata"] == {"choices": ["yes"], "resolved": False}
    post = bridge.job_service.post_message_sync
    post.return_value = {"id": 3}
    assert bridge.chat_send("worker", " [Suggestion] vote ") == "Sent to job #2 (msg_id=3) [suggestion]"
    assert post.call_args.args == (2, "worker", "vote")


def test_sender_checks_precede_empty_message():
    registry = bridge.registry
    registry.is_pending.return_value = True
    assert "identity not confirmed" in bridge.chat_send("worker", "")
    registry.is_pending.return_value = False
    registry.get_bases.return_value = ["worker"]
    registry.family_instance_count.return_value = 2
    registry.get_instance.return_value = None
    assert "multiple worker instances" in bridge.chat_send("worker", "")
    registry.get_instance.return_value = {"state": "active"}
    registry.is_agent_family.return_value = True
    assert "not registered" in bridge.chat_send("worker", "")
    registry.is_registered.return_value = True
    assert bridge.chat_send("worker", "") == "Empty message, not sent."
    bridge.store.add.assert_not_called()


def test_missing_and_read_only_targets(monkeypatch):
    bridge.jobs.get.return_value = None
    assert "outside this sender's scope" in bridge.chat_send("worker", "a", job_id=2, job_uid="uid")
    assert bridge.chat_send("worker", "a", job_id=2) == "Error: job #2 not found."
    bridge.jobs.get.return_value = {"channel": "system"}
    assert bridge.chat_send("worker", "a", job_id=2) == f"Error: {bridge.SYSTEM_READ_ONLY}"
    bridge.store.get_by_id.return_value = None
    assert bridge.chat_send("worker", "a", reply_to=0) == "Message #0 not found."
    monkeypatch.setattr(bridge, "store", None)
    assert bridge.chat_send("worker", "a") == "Error: the message store is unavailable."
    assert bridge.chat_read() == "Error: the message store is unavailable."
    bridge._resolve_tool_actor.return_value = ("", None, "bad actor")
    assert bridge.chat_read() == "bad actor"


def test_attachment_error_and_cleanup_when_job_disappears(monkeypatch, tmp_path):
    path = tmp_path / "copy"
    path.touch()
    copy = Mock(side_effect=[OSError(), ({"name": "copy"}, path), ({"name": "copy"}, None)])
    monkeypatch.setattr(bridge, "copy_image_attachment", copy)
    bridge.job_service.post_message_sync.side_effect = [None, bridge.AssignmentConflict("conflict")]
    def send():
        return bridge.chat_send("worker", "file", job_id=2, image_path="source")
    assert send() == "Could not read or store the image attachment."
    assert send() == "Error: job #2 not found."
    assert not path.exists()
    assert send() == "Error: conflict"


def test_job_details_survive_receipt_error():
    offer = {"assignee_identity_id": "id", "assignment_id": "offer", "state": "pending"}
    job = bridge.jobs.get.return_value
    job.update(body=" details ", quota_offer=offer, quota_fallback={"status": "paused"},
               reopen_requests=[1], messages=[{"id": 3, "sender": "dev", "text": "ok", "type": "decision",
                                               "resolved": True}])
    bridge.agents.mentions.history.observe.side_effect = OSError()
    header, entry = json.loads(bridge.chat_read("worker", job_id=2))
    assert header["text"] == "Job #2\nDescription: details"
    assert header["assignment"] == {"assignment_id": "offer", "state": "pending"}
    assert header["quota_fallback"] == job["quota_fallback"]
    assert header["reopen_requests"] == [1]
    assert entry["type"] == "decision" and entry["resolved"] is True


def test_empty_read_feedback_without_instance_label():
    assert bridge.chat_read(limit=0) == "Error: limit must be positive."
    bridge.registry.is_registered.return_value = True
    bridge.registry.family_instance_count.side_effect = [1, 2]
    bridge.registry.get_instance.return_value = None
    bridge.reads.record_read.side_effect = [2, 3]
    assert "twice" in bridge.chat_read("worker")
    assert "STOP" in bridge.chat_read("worker")
