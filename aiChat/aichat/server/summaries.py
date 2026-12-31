"""Per-channel summary store — agents write, everyone reads."""

import json
import threading
import time
import uuid
from pathlib import Path

from aichat.common.atomic_io import atomic_write_text, repair_corrupt_json

MAX_CHARS = 1000


class _SummaryFile:
    """Own the JSON layout and recovery for a channel summary file."""

    def __init__(self, path: str | Path):
        self._path = Path(path)
        self._path.parent.mkdir(parents=True, exist_ok=True)

    def load(self) -> dict[str, dict]:
        try:
            raw = json.loads(self._path.read_text("utf-8"))
        except FileNotFoundError:
            return {}
        except ValueError as exc:
            repair_corrupt_json(self._path, type(exc).__name__, {})
            return {}
        if not isinstance(raw, dict):
            repair_corrupt_json(self._path, "expected a summary object", {})
            return {}
        summaries = {
            channel: entry for channel, entry in raw.items() if isinstance(entry, dict)
        }
        if len(summaries) != len(raw):
            repair_corrupt_json(self._path, "invalid summary records", summaries)
        return summaries

    def read_for_verification(self):
        # load() can repair a corrupt file. Failure reporting must never do so.
        data = json.loads(self._path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise TypeError("Expected channel summaries")
        return data

    def save(self, summaries: dict[str, dict]) -> None:
        atomic_write_text(
            self._path,
            json.dumps(summaries, indent=2, ensure_ascii=False) + "\n",
            "utf-8",
        )


def valid_summary_text(text: object) -> bool:
    return isinstance(text, str) and 0 < len(text.strip()) <= MAX_CHARS


class SummaryStore:
    def __init__(self, path: str):
        self._file = _SummaryFile(path)
        self._lock = threading.Lock()
        self._summaries = self._file.load()

    def get(self, channel: str) -> dict | None:
        with self._lock:
            entry = self._summaries.get(channel)
            return dict(entry) if entry else None

    def get_all(self) -> dict:
        with self._lock:
            return {ch: dict(s) for ch, s in self._summaries.items()}

    def write(
        self,
        channel: str,
        text: str,
        author: str,
        message_id: int = 0,
        uid: str | None = None,
        updated_at: float | None = None,
    ) -> dict | None:
        if not valid_summary_text(text):
            return None
        with self._lock:
            return self._write_locked(channel, text, author, message_id, uid, updated_at)

    def persisted_import_counts(self, attempted):
        """Match exact versions, including updates. Do not count skipped or concurrent writes."""
        with self._lock:
            saved = self._file.read_for_verification()
        channels = {ch for ch, versions in attempted.items() if saved.get(ch) in versions}
        return {"summaries": len(channels)}, channels

    def merge_archive(self, channel: str, text: str, author: str,
                      uid: str | None, updated_at: float | None, *, attempted=None) -> str:
        """Compare and replace under one lock so a newer live write wins."""
        if not valid_summary_text(text):
            return "skipped"
        with self._lock:
            existing = self._summaries.get(channel)
            if existing:
                previous = existing.get("updated_at", 0)
                if not isinstance(previous, (int, float)) or (updated_at or 0) <= previous:
                    return "skipped"
            self._write_locked(channel, text, author, 0, uid, updated_at, attempted=attempted)
            return "updated" if existing else "created"

    def _write_locked(self, channel, text, author, message_id, uid, updated_at, *, attempted=None):
        entry = {
            "uid": uid or str(uuid.uuid4()),
            "text": text.strip(),
            "author": author,
            "updated_at": updated_at if updated_at is not None else time.time(),
            "message_id": message_id,
        }
        if attempted is not None:
            attempted.setdefault(channel, []).append(entry)
        self._summaries[channel] = entry
        self._file.save(self._summaries)
        return dict(entry)

    def delete(self, channel: str) -> bool:
        with self._lock:
            if channel not in self._summaries:
                return False
            del self._summaries[channel]
            self._file.save(self._summaries)
            return True
