"""Startup must not turn an inaccessible state file into empty saved settings."""

import errno
import json
import os
import socket
import subprocess
import sys
from contextlib import contextmanager
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

import pytest

from aichat.server import state_files
from aichat.server.agent_hats import AgentHats
from aichat.server.app import Application


@contextmanager
def held_replacement(path, contents):
    import win32con
    import win32file

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"{}")
    staged = path.with_suffix(".tmp")
    staged.write_bytes(contents)
    handle = win32file.CreateFile(
        str(staged), win32con.DELETE,
        win32con.FILE_SHARE_READ | win32con.FILE_SHARE_WRITE | win32con.FILE_SHARE_DELETE,
        None, win32con.OPEN_EXISTING, win32con.FILE_ATTRIBUTE_NORMAL, None,
    )
    try:
        os.replace(staged, path)
        yield
    finally:
        handle.Close()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows sharing violation")
def test_held_settings_cannot_be_replaced_with_defaults(tmp_path):
    app = Application()
    app.config = {"server": {"data_dir": str(tmp_path / "data")}}
    path = app._settings_path()
    original = b'{"subtitle":"preserve"}\n'
    with held_replacement(path, original):
        try:
            app._load_settings()
        except OSError as error:
            failure = error
        else:
            failure = None
    if failure is None:
        app._save_settings()
        pytest.fail(f"Loaded defaults and overwrote settings: {path.read_bytes() != original}")
    assert isinstance(failure, state_files.SettingsReadError)
    with pytest.raises(OSError, match="Cannot save") as blocked:
        app._save_settings()
    assert blocked.value.__cause__ is failure
    assert path.read_bytes() == original
    assert not list(path.parent.glob("settings.json.corrupt-*"))
    app._load_settings()
    app._save_settings()
    assert json.loads(path.read_bytes())["subtitle"] == "preserve"


@pytest.mark.skipif(sys.platform != "win32", reason="Windows sharing violation")
def test_held_hats_block_writes_until_reloaded(tmp_path):
    path = tmp_path / "hats.json"
    original = b'{"alice":"<svg/>"}'
    hats = AgentHats(lambda: path)
    with held_replacement(path, original), pytest.raises(state_files.SettingsReadError) as failure:
        hats.load()
    with pytest.raises(OSError, match="Cannot save") as blocked:
        hats.set("bob", "<svg/>")
    assert blocked.value.__cause__ is failure.value
    with pytest.raises(OSError, match="Cannot save"):
        hats.clear("alice")
    assert path.read_bytes() == original
    assert not list(tmp_path.glob("hats.json.corrupt-*"))
    hats.load()
    hats.set("bob", "<svg/>")
    assert json.loads(path.read_bytes()) == {"alice": "<svg/>", "bob": "<svg/>"}


def test_missing_state_uses_defaults(tmp_path):
    assert state_files.read_object(tmp_path / "settings.json") == {}


def test_open_denied_never_quarantines(tmp_path):
    path = tmp_path / "settings.json"
    denied = PermissionError(errno.EACCES, "Access denied")
    with (
        patch.object(Path, "open", side_effect=denied),
        patch.object(state_files.shutil, "copy2") as copy,
        pytest.raises(state_files.SettingsReadError) as caught,
    ):
        state_files.read_object(path)
    assert caught.value.__cause__ is denied
    assert str(caught.value) == f"Cannot read {path}: Access denied (errno {errno.EACCES})"
    copy.assert_not_called()


@pytest.mark.parametrize("code", [errno.EIO, errno.ENOENT])
def test_read_failure_is_not_a_missing_file(tmp_path, code):
    path = tmp_path / "settings.json"
    failure = OSError(code, "read failed")
    with patch.object(Path, "open") as opened, pytest.raises(state_files.SettingsReadError) as caught:
        opened.return_value.read.side_effect = failure
        state_files.read_object(path)
    assert caught.value.__cause__ is failure
    assert str(path) in str(caught.value)


@pytest.mark.parametrize("data", [b'{"broken":', b"[]", b"\xff"])
def test_malformed_file_keeps_original_and_copy(tmp_path, data, caplog):
    path = tmp_path / "settings.json"
    path.write_bytes(data)
    assert state_files.read_object(path) == {}
    [saved] = tmp_path.glob("settings.json.corrupt-*")
    assert path.read_bytes() == saved.read_bytes() == data
    assert "kept a copy" in caplog.text


def test_malformed_file_with_unavailable_backup_still_uses_defaults(tmp_path, caplog):
    path = tmp_path / "settings.json"
    path.write_bytes(b"invalid")
    with patch.object(state_files.shutil, "copy2", side_effect=PermissionError(errno.EACCES, "denied")):
        assert state_files.read_object(path) == {}
    assert path.read_bytes() == b"invalid"
    assert "backup failed" in caplog.text


def test_settings_read_failure_preserves_live_object(tmp_path):
    app = Application()
    app.config = {"server": {"data_dir": str(tmp_path / "data")}}
    live = app.room_settings
    live.update(subtitle="old", hidden_controls=["pill"], idle_away_minutes=20)
    before = deepcopy(live)
    with patch.object(Path, "open", side_effect=PermissionError(errno.EACCES, "denied")), pytest.raises(
        state_files.SettingsReadError, match="settings.json",
    ):
        app._load_settings()
    assert app.room_settings is live and live == before
    with pytest.raises(OSError, match="Cannot save"):
        app._save_settings()
    fresh = Application()
    fresh.config = {"server": {"data_dir": str(tmp_path / "fresh" / "data")}}
    fresh._save_settings()
    assert fresh._settings_path().is_file()


def test_unreadable_hats_abort_before_write(tmp_path):
    path = tmp_path / "hats.json"
    original = b'{"alice":"<svg/>"}'
    path.write_bytes(original)
    hats = AgentHats(lambda: path)
    hats.load()
    with patch.object(Path, "open", side_effect=PermissionError(errno.EACCES, "denied")), pytest.raises(
        state_files.SettingsReadError, match="hats.json",
    ):
        hats.load()
    assert hats.snapshot() == {"alice": "<svg/>"}
    assert path.read_bytes() == original


@pytest.mark.skipif(sys.platform != "win32", reason="Windows sharing violation")
def test_unreadable_settings_abort_server(tmp_path):
    path = tmp_path / "config" / "settings.json"
    original = b'{"subtitle":"preserve"}\n'
    with socket.socket() as first, socket.socket() as second:
        first.bind(("127.0.0.1", 0))
        second.bind(("127.0.0.1", 0))
        web, mcp = first.getsockname()[1], second.getsockname()[1]
    with held_replacement(path, original):
        result = subprocess.run(
            [sys.executable, "-B", "scripts/run.py", "--port", str(web), "--mcp-http-port", str(mcp),
             "--data-dir", str(tmp_path / "data"), "--upload-dir", str(tmp_path / "uploads")],
            cwd=Path(__file__).resolve().parents[1], creationflags=subprocess.CREATE_NO_WINDOW,
            env={k: v for k, v in os.environ.items() if not k.startswith("AICHAT_")},
            stdin=subprocess.DEVNULL, capture_output=True, text=True, errors="replace", timeout=30, check=False,
        )
    assert result.returncode == 1, result.stderr
    assert f"SettingsReadError: Cannot read {path}:" in result.stderr, result.stderr
    assert "preserve" not in result.stderr
    assert path.read_bytes() == original
    assert not list(path.parent.glob("settings.json.corrupt-*"))
    for port in (web, mcp):
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", port))
