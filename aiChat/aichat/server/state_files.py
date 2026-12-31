"""Recoverable JSON configuration shared by room settings and agent hats."""

import json
import logging
import shutil
import time
from pathlib import Path

log = logging.getLogger("aichat.server.app")  # Preserve the room recovery log category.


class SettingsReadError(OSError):
    """Existing state may still be valid. Never replace it with defaults."""

    def __init__(self, path: Path, error: OSError):
        winerror = getattr(error, "winerror", None)
        code = f"WinError {winerror}" if winerror is not None else f"errno {error.errno}"
        detail = error.strerror or str(error)
        suffix = f" ({code})" if winerror is not None or error.errno is not None else ""
        super().__init__(f"Cannot read {path}: {detail}{suffix}")


class StateFile:
    """Prevent writes after an I/O failure until this instance reloads."""

    def __init__(self):
        self._error: SettingsReadError | None = None

    def load(self, path: Path) -> dict:
        try:
            value = read_object(path)
        except SettingsReadError as exc:
            self._error = exc
            raise
        self._error = None
        return value

    def check_writable(self):
        if self._error is not None:
            raise OSError(f"Cannot save until a successful reload. {self._error}") from self._error


def read_object(path: Path) -> dict:
    try:
        try:
            stream = path.open("rb")
        except FileNotFoundError:
            return {}
        with stream:
            raw = stream.read()
    except OSError as exc:
        raise SettingsReadError(path, exc) from exc

    try:
        value = json.loads(raw.decode("utf-8"))
        if not isinstance(value, dict):
            raise ValueError("expected a JSON object")  # noqa: TRY004 - Keep the ValueError validation contract.
        return value
    except (ValueError, RecursionError) as exc:
        _quarantine_corrupt(path, type(exc).__name__)
        return {}


def _quarantine_corrupt(p: Path, reason) -> None:
    """Keep a malformed state file for recovery instead of silently dropping it.

    The next save would otherwise overwrite it with defaults and lose the
    original contents for good.
    """
    try:
        dest = p.with_name(f"{p.name}.corrupt-{time.strftime('%Y%m%d-%H%M%S')}")
        shutil.copy2(p, dest)
        log.warning("Could not read %s (%s); kept a copy at %s and using defaults", p, reason, dest)
    except OSError as exc:
        log.warning("Could not read %s (%s); backup failed too: %s", p, reason, exc)
