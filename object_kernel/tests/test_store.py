import sqlite3
import tempfile
import unittest
from pathlib import Path

from object_kernel.store import Conflict, Store


def state(revision):
    return {"Job:1": {"type": "Job", "id": "1", "revision": revision, "fields": {}, "relations": {}}}


class StoreTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[2])
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "test.db"
        self.store = self.open()
        self.store.seed(state(1))

    def open(self):
        db = sqlite3.connect(self.path)
        self.addCleanup(db.close)
        return Store(db)

    def write(self, store, effects=()):
        return store.commit("agent", "r", {"Job:1": 1}, state(2), {"ok": True}, effects)

    def test_restart_duplicate_and_delivery(self):
        self.write(self.store, ["post", "notify"])
        first, second = self.store.pending()
        self.store.finish(first["id"])
        self.store.fail(second["id"], "timeout")
        self.store.db.close()
        store = self.open()
        store.seed(state(1))
        self.assertEqual(store.commit("agent", "r", {}, {}, {}, ["duplicate"]), {"ok": True})
        self.assertEqual(store.objects(), state(2))
        self.assertEqual(store.pending(), [second])
        event, = store.history("Job:1")
        self.assertEqual(event["old"], state(1)["Job:1"])
        self.assertEqual(event["new"], state(2)["Job:1"])
        for _ in range(2):
            store.fail(second["id"], "unknown")
        self.assertEqual(store.pending(), [])
        self.assertEqual(self.open().failed(), [dict(second, reason="unknown")])

    def test_partial_effect_rollback(self):
        with self.assertRaises(TypeError):
            self.write(self.store, ["post", object()])
        other = self.open()
        self.assertEqual(other.objects(), state(1))
        self.assertEqual(other.history("Job:1"), [])
        self.assertIsNone(other.result("agent", "r"))
        self.assertEqual(other.pending(), [])
        self.write(other)

    def test_guard_and_actor_scope(self):
        other = self.open()
        self.write(self.store)
        with self.assertRaises(Conflict):
            other.commit("peer", "r", {"Job:1": 1, "new": 0},
                         {"new": {"revision": 1}}, {}, ["post"])
        self.assertIsNone(other.result("peer", "r"))
        self.assertEqual(other.pending(), [])
        other.commit("peer", "r", {"new": 0}, {"new": {"revision": 1}}, {}, [])
        self.assertEqual(other.result("peer", "r"), {})

    def test_unchecked_or_skipped_revision(self):
        for expected in ({}, {"Job:1": 1}):
            with self.assertRaises(Conflict):
                self.store.commit("agent", "r", expected, state(3), {}, [])
        self.assertEqual(self.store.objects(), state(1))
