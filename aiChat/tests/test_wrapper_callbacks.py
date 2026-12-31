"""Drive wrapper callbacks synchronously with no child processes or live services."""

import io
import json
import urllib.error
from unittest.mock import Mock

import pytest
from aichat.common import config_loader
from aichat.wrappers import managed, mcp_proxy, wrapper


class StopLoop(BaseException):
    pass


@pytest.fixture
def launch(tmp_path, monkeypatch):
    config = {"server": {"port": 18400}, "agents": {"claude": {}}}
    monkeypatch.setattr(config_loader, "load_config", lambda root: config)
    monkeypatch.setattr(wrapper, "ROOT", tmp_path)
    monkeypatch.setattr(wrapper.sys, "argv", ["wrapper.py", "claude", "--managed-runtime", "--inherit-cwd"])
    monkeypatch.setattr(wrapper, "_termgrid_bridge_enabled", lambda: True)
    monkeypatch.setattr(wrapper.shutil, "which", lambda command: command)
    monkeypatch.setattr(wrapper, "_register_at_startup", Mock(return_value={
        "name": "first", "base": "claude", "slot": 1, "identity_id": "initial", "token": "",
    }))
    monkeypatch.setattr(wrapper, "_retire_registration", Mock(return_value=False))
    monkeypatch.setattr(wrapper, "_notify_recovery", Mock())
    monkeypatch.setattr(wrapper.threading, "Thread", Mock())
    monkeypatch.setattr(mcp_proxy, "McpIdentityProxy", Mock(return_value=Mock(url="http://localhost")))
    monkeypatch.setattr(managed, "run_managed", Mock())
    monkeypatch.setattr(urllib.request, "urlopen", Mock())
    return config["agents"]["claude"]


def test_managed_heartbeat_rename_and_conflict(launch, monkeypatch):
    wrapper.main()
    heartbeat = wrapper.threading.Thread.call_args_list[0].kwargs["target"]
    identity = managed.run_managed.call_args.args[3]
    monkeypatch.setattr(wrapper.time, "sleep", Mock())
    conflict = urllib.error.HTTPError("http://localhost", 409, "", {}, None)
    urllib.request.urlopen.side_effect = [
        OSError(), io.BytesIO(b'{"name":"renamed"}'), conflict, StopLoop,
    ]
    heartbeat()
    assert identity() == ""
    assert mcp_proxy.McpIdentityProxy.return_value.agent_name == "renamed"
    assert urllib.request.urlopen.call_args.args[0].selector.endswith("/renamed")


def test_managed_readiness_reporting_and_watcher_recovery(launch, monkeypatch, tmp_path):
    wrapper.main()
    threads = wrapper.threading.Thread
    monitor, activity = [c.kwargs["target"] for c in threads.call_args_list[1:3]]
    _, start, set_checker, _, _ = managed.run_managed.call_args.args
    checker = Mock(return_value=False)
    checker.label.return_value = "ready"
    checker.needs_input.return_value = False
    checker.pending.return_value = None
    checker.state = {}
    checker.resolve.return_value = False
    set_checker(checker)
    inject = Mock()
    start(inject)
    callbacks = threads.call_args.kwargs["kwargs"]
    assert not callbacks["input_ready"]()
    assert callbacks["chat_ready"]()
    monkeypatch.setattr(wrapper.time, "sleep", Mock(side_effect=[None, None, StopLoop]))
    monkeypatch.setattr(wrapper.time, "monotonic", Mock(side_effect=[10, 12, 12]))
    urllib.request.urlopen.return_value = io.BytesIO(b'{"runtime_answer":"changed"}')
    with pytest.raises(StopLoop):
        activity()
    checker.resolve.assert_called_with("changed")
    assert callbacks["input_ready"]()
    data = json.loads(urllib.request.urlopen.call_args.args[0].data)
    assert data["managed_status"] == "ready" and data["activity_known"] is True
    set_checker(None)
    assert not callbacks["input_ready"]()
    threads.return_value.is_alive.return_value = False
    wrapper.time.sleep.side_effect = [None, StopLoop]
    with pytest.raises(StopLoop):
        monitor()
    assert threads.call_args.kwargs["args"][1] is inject
    wrapper._notify_recovery.assert_called_once_with(tmp_path / "data", "first")


def test_cleanup_failure_after_success_propagates(launch):
    mcp_proxy.McpIdentityProxy.return_value.stop.side_effect = OSError("stop failed")
    wrapper._retire_registration.side_effect = OSError("retire failed")
    with pytest.raises(OSError, match="stop failed"):
        wrapper.main()


def test_bad_recipe_and_failed_registration(launch):
    launch["args"] = ["unexpected"]
    with pytest.raises(ValueError, match="matching TermGrid"):
        wrapper.main()
    launch.clear()
    wrapper._register_at_startup.side_effect = OSError("offline")
    with pytest.raises(SystemExit) as stopped:
        wrapper.main()
    assert stopped.value.code == 1
    managed.run_managed.assert_not_called()


@pytest.mark.parametrize("error", [True, False])
def test_invalid_connection_stops_before_registration(launch, monkeypatch, error):
    inject = Mock(side_effect=ValueError("bad config")) if error else Mock(return_value={"mcp_inject": "bad"})
    monkeypatch.setattr(wrapper, "_resolve_mcp_inject", inject)
    with pytest.raises(SystemExit) as stopped:
        wrapper.main()
    assert stopped.value.code == 1
    wrapper._register_at_startup.assert_not_called()


def test_queue_reports_survive_failed_exchanges_and_clear_old_rules(monkeypatch, tmp_path):
    flags = [False]
    def identity():
        return "first", tmp_path / "queue"

    inject = Mock()
    take = Mock(side_effect=[{"prompt": "  custom  ", "mention_id": 1}, None, None,
                             {"channel": "dev"}, OSError(), StopLoop])
    exchange = Mock(side_effect=[OSError(), OSError(), (None, False)])
    monkeypatch.setattr(wrapper, "take_trigger", take)
    monkeypatch.setattr(wrapper, "_exchange_mention_recovery", exchange)
    monkeypatch.setattr(wrapper.time, "sleep", Mock())
    monkeypatch.setattr(wrapper, "_fetch_role", lambda *_: "")
    monkeypatch.setattr(wrapper, "_fetch_active_rules", Mock(side_effect=[
        {"epoch": 1, "rules": ["one"]}, {"epoch": 2, "rules": []},
    ]))
    ticks = iter(range(0, 300, 10))
    monkeypatch.setattr(wrapper.time, "monotonic", lambda: next(ticks))
    with pytest.raises(StopLoop):
        wrapper._queue_watcher(identity, inject, trigger_flag=flags, get_token_fn=lambda: "",
                               get_identity_id_fn=lambda: "id")
    assert flags == [True]
    assert exchange.call_count == 3
    assert all(c.args[4][0]["message_id"] == 1 for c in exchange.call_args_list)
    assert inject.call_args_list[0].args[0] == "custom  RULES: one"
    assert inject.call_args.args[0].endswith("RULES: No active rules apply.")


def test_managed_queue_skips_missing_and_changed_identity(monkeypatch, tmp_path):
    take = Mock(return_value={"prompt": "custom"})
    monkeypatch.setattr(wrapper, "take_trigger", take)
    monkeypatch.setattr(wrapper, "_fetch_role", lambda *_: "")
    monkeypatch.setattr(wrapper, "_fetch_active_rules", lambda *_: None)
    monkeypatch.setattr(wrapper.time, "sleep", Mock())
    inject = Mock()
    with pytest.raises(StopLoop):
        wrapper._queue_watcher(lambda: ("first", tmp_path / "queue"), inject, managed=True,
                               input_ready=lambda: True, get_identity_id_fn=Mock(side_effect=["", "a", "b", StopLoop]))
    take.assert_called_once()
    inject.assert_not_called()
