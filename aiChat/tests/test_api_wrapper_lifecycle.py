"""Exercise the API wrapper at its CLI boundary without starting a thread or server."""

import io
import json
import urllib.error
from unittest.mock import Mock

import pytest
from aichat.common import config_loader
from aichat.wrappers import wrapper, wrapper_api


@pytest.fixture
def agent(tmp_path, monkeypatch):
    settings = {"type": "api", "base_url": "http://example.invalid"}
    config = {"server": {"port": 18400}, "agents": {"fixture": settings}}
    monkeypatch.setattr(wrapper_api, "ROOT", tmp_path)
    monkeypatch.setattr(config_loader, "load_config", lambda root: config)
    monkeypatch.setattr(wrapper_api.sys, "argv", ["wrapper_api.py", "fixture"])
    monkeypatch.setattr(wrapper_api.threading, "Thread", Mock())
    monkeypatch.setattr(wrapper, "_register_instance", Mock(return_value={
        "name": "first", "base": "fixture", "slot": 1, "token": "", "identity_id": "old",
    }))
    monkeypatch.setattr(wrapper, "_retire_registration", Mock(return_value=False))
    monkeypatch.setattr(wrapper_api, "take_trigger", Mock(return_value={}))
    monkeypatch.setattr(wrapper_api.time, "sleep", Mock(side_effect=KeyboardInterrupt))
    return settings


@pytest.mark.parametrize(("failure", "message"), [
    ("absent", "No API agents found in config."),
    ("endpoint", "must have base_url"),
    ("provider", "Expected one non-empty provider key setting"),
    ("registration", "Registration failed (offline)."),
])
def test_startup_errors_exit_before_polling(agent, failure, message, capsys):
    if failure == "absent":
        agent.clear()
    elif failure == "endpoint":
        agent.pop("base_url")
    elif failure == "provider":
        agent["api_key_name"] = "missing"
    else:
        wrapper._register_instance.side_effect = OSError("offline")
    with pytest.raises(SystemExit) as stopped:
        wrapper_api.main()
    assert stopped.value.code == 1
    output = capsys.readouterr()
    assert message in (output.err if failure == "provider" else output.out)
    wrapper_api.take_trigger.assert_not_called()


@pytest.mark.parametrize("named", [False, True])
def test_heartbeat_rename_conflict_and_retirement(agent, monkeypatch, named, tmp_path):
    if named:
        monkeypatch.setattr(wrapper_api.sys, "argv", ["wrapper_api.py", "fixture", "--name", "first"])
    initial = wrapper._register_instance.return_value
    new = dict(initial, name="replacement", identity_id="new")
    wrapper._register_instance.side_effect = [initial, OSError("busy"), new]
    conflict = urllib.error.HTTPError("http://example.invalid", 409, "", {}, None)
    requests = Mock(side_effect=[
        io.BytesIO(b'{"name":"renamed"}'), OSError(), conflict, conflict, io.BytesIO(b'{}'),
    ])
    monkeypatch.setattr(wrapper_api.urllib.request, "urlopen", requests)

    class EndHeartbeat(BaseException):
        pass

    def run(*, target, daemon):
        assert daemon
        def start():
            wrapper_api.time.sleep.side_effect = [None] * 4 + [EndHeartbeat, KeyboardInterrupt]
            with pytest.raises(EndHeartbeat):
                target()
        return Mock(start=start)

    monkeypatch.setattr(wrapper_api.threading, "Thread", run)
    wrapper_api.take_trigger.side_effect = OSError()
    wrapper._retire_registration.side_effect = OSError()
    wrapper_api.main()
    assert [c.args[0].selector for c in requests.call_args_list] == [
        "/api/heartbeat/first", *(["/api/heartbeat/renamed"] * 3), "/api/heartbeat/replacement",
    ]
    assert wrapper._register_instance.call_count == 3
    assert wrapper._register_instance.call_args.args[-1] == ("renamed" if named else None)
    wrapper_api.take_trigger.assert_called_once_with(tmp_path / "data/replacement_queue.jsonl", "new")
    wrapper._retire_registration.assert_called_once_with(18400, "replacement", "")


@pytest.mark.parametrize(("temperature", "expected", "reply"), [
    (None, None, "plain"), (-1, 0.01, "first:plain"), (3, 2.0, "plain"),
])
def test_optional_model_fields_and_status_failures(agent, monkeypatch, temperature, expected, reply):
    agent["temperature"] = temperature
    requests = Mock(side_effect=[
        io.BytesIO(b'[{"text":"hi"}]'), OSError(), OSError(),
        io.BytesIO(json.dumps({"choices": [{"message": {"content": reply}}]}).encode()),
        OSError("send failed"),
    ])
    monkeypatch.setattr(wrapper_api.urllib.request, "urlopen", requests)
    wrapper_api.main()
    model = json.loads(requests.call_args_list[3].args[0].data)
    assert "model" not in model
    assert model.get("temperature") == expected
    assert ("temperature" in model) == (expected is not None)
    assert json.loads(requests.call_args.args[0].data) == {"text": "plain", "channel": "general"}
    wrapper._retire_registration.assert_called_once()


def test_no_trigger_stays_idle(agent, monkeypatch):
    wrapper_api.take_trigger.return_value = None
    request = Mock()
    monkeypatch.setattr(wrapper_api.urllib.request, "urlopen", request)
    wrapper_api.main()
    request.assert_not_called()
