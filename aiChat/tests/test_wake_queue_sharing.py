"""Windows sharing during atomic wake publication."""

import json
import os
from contextlib import contextmanager

import pytest
from aichat.jobs import wake_queue

pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows file sharing")


@contextmanager
def held(path, access, share):
    import _winapi

    handle = _winapi.CreateFile(str(path), access, share, 0, _winapi.OPEN_EXISTING, 0, 0)
    try:
        yield
    finally:
        _winapi.CloseHandle(handle)


def test_claim_during_rename(tmp_path):
    entry = {"text": "ready ✓"}
    wake_queue.spool_trigger(tmp_path, entry)
    path, = tmp_path.glob("*.json")
    # A rename handle requests DELETE access but allows readers.
    with held(path, 0x10000, 7):
        assert json.loads(wake_queue._take_spooled_trigger(tmp_path)) == entry
    assert not path.exists()


def test_exclusive_lock_is_reported(tmp_path):
    import _winapi

    wake_queue.spool_trigger(tmp_path, {"text": "locked"})
    path, = tmp_path.glob("*.json")
    with held(path, _winapi.GENERIC_READ, 0):
        with pytest.raises(PermissionError) as error:
            wake_queue._take_spooled_trigger(tmp_path)
        assert error.value.winerror == 32
    assert path.exists()


@pytest.mark.parametrize("name", ["gone.json", "gone/file.json"])
def test_missing_wake(tmp_path, name):
    with pytest.raises(FileNotFoundError):
        wake_queue.read_spooled_trigger(tmp_path / name)
