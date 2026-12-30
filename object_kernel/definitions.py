"""Append-only definition layers. The caller owns transactions and scope order."""

import hashlib
import json
import sqlite3


def _encode(value):
    return json.dumps(value, allow_nan=False, separators=(",", ":"))


def _key(value):
    return isinstance(value, str) and bool(value.strip())


class Definitions:
    def __init__(self, db: sqlite3.Connection):
        self.db = db
        db.execute("""
            CREATE TABLE IF NOT EXISTS definition_history (
                scope TEXT NOT NULL,
                revision INTEGER NOT NULL,
                rules TEXT NOT NULL,
                view TEXT NOT NULL,
                PRIMARY KEY (scope, revision)
            )
        """)

    def resolve(self, scopes):
        if (not isinstance(scopes, list) or not all(map(_key, scopes))
                or len(set(scopes)) != len(scopes)):
            raise ValueError("expected ordered, distinct scopes")
        marks = ",".join("?" for _ in scopes)
        rows = self.db.execute(f"""
            SELECT scope, revision, rules, view FROM definition_history
            WHERE scope IN ({marks}) AND (scope, revision) IN (
                SELECT scope, max(revision) FROM definition_history GROUP BY scope
            )
        """, scopes)
        layers = {name: (rev, rules, view) for name, rev, rules, view in rows}
        rules, view = {}, {}
        origins = {"rules": {}, "view": {}}
        version = hashlib.sha256()
        for scope in scopes:
            layer = layers.get(scope, (0, "[]", "{}"))
            version.update(_encode([scope, *layer]).encode())
            for rule in json.loads(layer[1]):
                rules[rule["id"]] = rule
                origins["rules"][rule["id"]] = scope
            for key, value in json.loads(layer[2]).items():
                view[key] = value
                origins["view"][key] = scope
        return {"rules": list(rules.values()), "view": view, "origins": origins,
                    "version": version.hexdigest()}

    def save(self, scopes, scope, expected_version, rules, view=None):
        """Replace local rules. An omitted view preserves local presentation."""
        if not isinstance(rules, list):
            raise ValueError("expected a rule list")  # noqa: TRY004 - Keep the ValueError validation contract.
        ids = set()
        for rule in rules:
            if not isinstance(rule, dict) or not _key(rule.get("id")) or rule["id"] in ids:
                raise ValueError("expected unique nonempty rule ids")
            ids.add(rule["id"])
        if rules and scope.partition(":")[0].casefold() in ("user", "view"):
            raise ValueError("presentation only")
        if view is not None and (not isinstance(view, dict) or not all(map(_key, view))):
            raise ValueError("expected a view object")
        return self._publish(scopes, scope, expected_version, _encode(rules),
                             None if view is None else _encode(view))

    def reset(self, scopes, scope, expected_version):
        return self.save(scopes, scope, expected_version, [], {})

    def undo(self, scopes, scope, expected_version):
        return self._publish(scopes, scope, expected_version, None, None)

    def _publish(self, scopes, scope, expected_version, rules, view):
        # SQLite permits only one writer. Check the entire chain under that lock.
        if not self.db.in_transaction:
            self.db.execute("BEGIN IMMEDIATE")
        else:
            self.db.execute("UPDATE definition_history SET revision=revision WHERE 0")
        current = self.resolve(scopes)
        if scope not in scopes:
            raise ValueError("unknown scope")
        if current["version"] != expected_version:
            raise ValueError("stale definition version")
        history = self.db.execute("""
            SELECT revision, rules, view FROM definition_history
            WHERE scope=? ORDER BY revision DESC LIMIT 2
        """, (scope,)).fetchall()
        if rules is None:
            if not history:
                raise ValueError("nothing to undo")
            rules, view = history[1][1:] if len(history) > 1 else ("[]", "{}")
        elif view is None:
            view = history[0][2] if history else "{}"
        revision = history[0][0] + 1 if history else 1
        self.db.execute("INSERT INTO definition_history VALUES (?, ?, ?, ?)",
                        (scope, revision, rules, view))
        return self.resolve(scopes)
