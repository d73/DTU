"""SQLite persistence for JSON objects. Use one connection per worker."""
import json
from contextlib import contextmanager


class Conflict(ValueError):
    """A revision changed since the action was planned."""


class Store:
    MAX_FAILURES = 3

    def __init__(self, db):
        self.db = db
        db.execute("""CREATE TABLE IF NOT EXISTS objects(
            ref TEXT PRIMARY KEY, body TEXT NOT NULL)""")
        db.execute("""CREATE TABLE IF NOT EXISTS requests(
            actor TEXT NOT NULL, request_id TEXT NOT NULL, response TEXT NOT NULL,
            PRIMARY KEY(actor, request_id))""")
        db.execute("""CREATE TABLE IF NOT EXISTS events(
            id INTEGER PRIMARY KEY, ref TEXT NOT NULL, actor TEXT, request_id TEXT,
            stamp TEXT DEFAULT CURRENT_TIMESTAMP, old TEXT, new TEXT NOT NULL)""")
        db.execute("CREATE INDEX IF NOT EXISTS events_ref ON events(ref, id)")
        db.execute("""CREATE TABLE IF NOT EXISTS effects(
            id INTEGER PRIMARY KEY, actor TEXT, request_id TEXT, payload TEXT NOT NULL,
            failures INTEGER DEFAULT 0, reason TEXT, done INTEGER DEFAULT 0)""")

    @contextmanager
    def _atomic(self):
        # Release commits a standalone savepoint and respects caller transactions.
        self.db.execute("SAVEPOINT kernel_write")
        try:
            yield
            self.db.execute("RELEASE kernel_write")
        except BaseException:
            self.db.execute("ROLLBACK TO kernel_write")
            self.db.execute("RELEASE kernel_write")
            raise

    def seed(self, objects):
        with self._atomic():
            self.db.executemany(
                "INSERT INTO objects VALUES (?, ?) ON CONFLICT(ref) DO NOTHING",
                ((ref, json.dumps(obj)) for ref, obj in objects.items()))

    def objects(self):
        return {ref: json.loads(body) for ref, body in
                self.db.execute("SELECT ref, body FROM objects")}

    def result(self, actor, request_id):
        row = self.db.execute(
            "SELECT response FROM requests WHERE actor=? AND request_id=?",
            (actor, request_id)).fetchone()
        return json.loads(row[0]) if row else None

    def commit(self, actor, request_id, expected, changes, response, effects):
        with self._atomic():
            # Reserve the writer before checking revisions, including read-only guards.
            inserted = self.db.execute(
                "INSERT INTO requests VALUES (?, ?, ?) ON CONFLICT DO NOTHING",
                (actor, request_id, json.dumps(response)))
            if not inserted.rowcount:
                return self.result(actor, request_id)
            if changes.keys() - expected.keys():
                raise Conflict("Missing expected revision")
            before = {}
            for ref, revision in expected.items():
                row = self.db.execute("SELECT body FROM objects WHERE ref=?", (ref,)).fetchone()
                before[ref] = row[0] if row else None
                if (json.loads(row[0])["revision"] if row else 0) != revision:
                    raise Conflict(ref)
            for ref, obj in changes.items():
                if obj["revision"] != expected[ref] + 1:
                    raise Conflict(ref)
                body = json.dumps(obj)
                self.db.execute("INSERT OR REPLACE INTO objects VALUES (?, ?)", (ref, body))
                self.db.execute(
                    "INSERT INTO events(ref, actor, request_id, old, new) VALUES (?, ?, ?, ?, ?)",
                    (ref, actor, request_id, before[ref], body))
            self.db.executemany(
                "INSERT INTO effects(actor, request_id, payload) VALUES (?, ?, ?)",
                ((actor, request_id, json.dumps(effect)) for effect in effects))
        return response

    def history(self, ref):
        rows = self.db.execute(
            "SELECT id, stamp, actor, request_id, old, new FROM events WHERE ref=? ORDER BY id",
            (ref,))
        events = []
        for key, stamp, actor, request, old, new in rows:
            obj = json.loads(new)
            events.append({"eventId": key, "time": stamp, "actor": actor, "requestId": request,
                               "revision": obj["revision"], "old": json.loads(old) if old else None,
                               "new": obj})
        return events

    def pending(self):
        rows = self.db.execute(
            "SELECT id, payload FROM effects WHERE done=0 AND failures<? ORDER BY id",
            (self.MAX_FAILURES,))
        return [{"id": key, "effect": json.loads(body)} for key, body in rows]

    def finish(self, id):
        with self._atomic():
            self.db.execute("UPDATE effects SET done=1 WHERE id=?", (id,))

    def fail(self, id, reason):
        with self._atomic():
            self.db.execute(
                "UPDATE effects SET failures=failures+1, reason=? "
                "WHERE id=? AND done=0 AND failures<?", (reason, id, self.MAX_FAILURES))

    def failed(self):
        rows = self.db.execute(
            "SELECT id, payload, reason FROM effects WHERE done=0 AND failures>=? ORDER BY id",
            (self.MAX_FAILURES,))
        return [{"id": key, "effect": json.loads(body), "reason": reason}
                for key, body, reason in rows]
