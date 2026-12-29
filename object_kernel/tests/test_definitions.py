import sqlite3
import unittest
from typing import ClassVar

from object_kernel.definitions import Definitions


class DefinitionTests(unittest.TestCase):
    scopes: ClassVar[list[str]] = ["Shipped", "User", "Team", "Channel:dtu", "View:one"]

    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.store = Definitions(self.db)
        self.base = self.store.resolve(self.scopes)["version"]

    def test_layers(self):
        s = self.store
        a = s.save(self.scopes, "Shipped", self.base, [{"id": "a"}, {"id": "b"}], {"x": 1})
        b = s.save(self.scopes, "User", a["version"], [], {"x": 2})
        c = s.save(self.scopes, "Team", b["version"], [{"id": "a", "new": True}])
        self.assertEqual(c["rules"], [{"id": "a", "new": True}, {"id": "b"}])
        self.assertEqual(c["view"], {"x": 2})
        self.assertEqual(c["origins"], {"rules": {"a": "Team", "b": "Shipped"},
                                        "view": {"x": "User"}})
        with self.assertRaisesRegex(ValueError, "stale"):
            s.save(self.scopes, "Channel:dtu", b["version"], [])
        self.db.rollback()
        self.assertEqual(s.resolve(self.scopes)["version"], self.base)

    def test_history(self):
        s = self.store
        a = s.save(self.scopes, "Team", self.base, [{"id": "a"}])
        b = s.reset(self.scopes, "Team", a["version"])
        self.assertEqual(b["rules"], [])
        c = s.undo(self.scopes, "Team", b["version"])
        self.assertEqual(c["rules"], a["rules"])
        self.assertNotEqual(c["version"], a["version"])
        self.assertEqual(self.db.execute("SELECT count(*) FROM definition_history").fetchone()[0], 3)
        for method in (s.undo, s.reset):
            with self.assertRaisesRegex(ValueError, "stale"):
                method(self.scopes, "Team", a["version"])

    def test_validation(self):
        for rules in ({}, [1], [{}], [{"id": " "}], [{"id": "a"}] * 2):
            with self.assertRaises(ValueError):
                self.store.save(self.scopes, "Team", self.base, rules)
        for scope in ("User", "View:one", "Unknown"):
            with self.assertRaises(ValueError):
                self.store.save(self.scopes, scope, self.base, [{"id": "a"}])
        with self.assertRaises(ValueError):
            self.store.resolve(["Team", "Team"])
