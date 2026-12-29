import sqlite3
import unittest

from object_kernel.__main__ import api, checked_api
from object_kernel.kernel import Kernel
from object_kernel.packages import DEFAULT, demo


class Proof(unittest.TestCase):
    def setUp(self):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        self.k = Kernel(db, demo(), DEFAULT)

    def request(self, ref="Job:112", action="complete", **inputs):
        obj = self.k.dump(ref)
        return {"ref": ref, "revision": obj["revision"], "version": obj["definition"]["version"],
                    "requestId": ref + str(obj["revision"]), "action": action, "input": inputs}

    def install(self, ref):
        data = self.request(ref)
        return api(self.k, "activate", {**data, **api(self.k, "examples", data)})

    def test_review(self):
        stale = self.request()
        self.install("Job:112")
        with self.assertRaises(ValueError):
            api(self.k, "invoke", stale)
        data = self.request()
        preview = api(self.k, "preview", data)
        self.assertEqual(preview["changes"]["stage"], "Review")
        self.assertFalse(self.k.store.history(data["ref"]))
        for _ in range(2):
            self.assertEqual(api(self.k, "invoke", data), preview)
        self.assertFalse(self.k.store.pending())
        self.assertEqual(len(self.k.dump("Messages:112")["relations"]["items"]), 2)
        self.assertEqual(api(self.k, "preview", self.request())["before"][0]["decision"], "DENY")
        with self.assertRaises(ValueError):
            api(self.k, "reset", self.request())
        approve = self.request(action="approve")
        with self.assertRaises(ValueError):
            self.k.execute(approve, preview=False, actor="author", grants={("Job:112", "approve")})
        self.assertEqual(api(self.k, "invoke", approve)["changes"]["state"], "Closed")
        api(self.k, "undo", self.request())
        self.assertEqual(api(self.k, "invoke", self.request("Job:113"))["changes"]["state"], "Closed")

    def test_replay(self):
        data = self.request()
        api(self.k, "invoke", data)
        self.install("Job:112")
        event = self.k.store.history("Job:112")[0]
        replay = api(self.k, "preview", dict(self.request(), eventId=event["eventId"]))
        self.assertEqual(replay["changes"]["stage"], "Review")
        self.assertFalse(replay["partial"])
        self.assertEqual(replay["recorded"]["state"], "Closed")
        self.assertTrue(api(self.k, "preview", self.request("Job:110"))["partial"])
        self.assertEqual(len(self.k.store.history("Job:112")), 1)

    def test_handoff(self):
        ref = "Workspace:lead"
        self.install(ref)
        for expected in (1, 0):
            data = self.request(ref, "presence", connected=0)
            result = api(self.k, "invoke", data)
            self.assertEqual(len(result["effects"]), expected)
        self.assertEqual(self.k.dump("Message:effect-1")["fields"]["text"],
                         "Open work waiting for you: Job:112")

    def test_restricted(self):
        with self.assertRaises(ValueError):
            self.k.execute(self.request(), preview=False, actor="outsider")
        self.assertFalse(self.k.dump("Job:112", visible={"Job:112"})["relations"])
        with self.assertRaises(ValueError):
            api(self.k, "invoke", dict(self.request(), rules=[]))

    def test_edit_invalidates_approval(self):
        self.install("Job:112")
        api(self.k, "invoke", self.request())
        api(self.k, "invoke", self.request(action="edit", title="New work"))
        with self.assertRaises(ValueError):
            api(self.k, "invoke", self.request(action="approve"))
        self.assertEqual(api(self.k, "invoke", self.request(action="cancel"))["changes"]["outcome"],
                         "cancelled")

    def test_reporting(self):
        data = self.request("Member:author", "reportTo", manager="HumanManager:owner")
        api(self.k, "preview", data)
        self.assertEqual(self.k.dump("Group:leads")["relations"]["members"], ["Member:author"])
        with self.assertRaises(ValueError):
            api(self.k, "invoke", self.request("Group:leads", "reportTo", manager="Member:author"))
        api(self.k, "invoke", data)
        self.assertFalse(self.k.dump("Group:leads")["relations"]["members"])
        self.assertIn("Member:author", self.k.dump("HumanManager:owner")["relations"]["directReports"])

    def test_activation_gate(self):
        data = self.request()
        data.update(api(self.k, "examples", data))
        with self.assertRaises(ValueError):
            checked_api(self.k, "activate", data)
        checked_api(self.k, "preview", data)
        api(self.k, "invoke", self.request("Job:113"))
        with self.assertRaises(ValueError):
            checked_api(self.k, "activate", data)
        checked_api(self.k, "preview", data)
        checked_api(self.k, "activate", data)

    def test_restart_after_commit(self):
        self.install("Job:112")
        request = self.request()
        self.k.deliver = lambda: None
        api(self.k, "invoke", request)
        self.assertEqual(len(self.k.store.pending()), 1)
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        self.k.db.backup(db)
        restored = Kernel(db, {}, DEFAULT)
        api(restored, "invoke", request)
        self.assertEqual(len(restored.dump("Messages:112")["relations"]["items"]), 2)
        self.assertEqual(restored.dump("Job:112")["fields"]["stage"], "Review")
        self.assertFalse(restored.store.pending())

    def test_unknown_presence(self):
        ref = "Workspace:lead"
        objects = demo()
        objects[ref]["fields"]["connected"] = None
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        self.k = Kernel(db, objects, DEFAULT)
        self.install(ref)
        result = api(self.k, "invoke", self.request(ref, "presence", connected=0))
        self.assertFalse(result["effects"])

    def test_destination(self):
        ref = "Workspace:lead"
        with self.assertRaises(ValueError):
            api(self.k, "invoke", self.request(ref, "route", channel="Job:112"))
        api(self.k, "invoke", self.request(ref, "route", channel="Channel:other"))
        self.install(ref)
        result = api(self.k, "preview", self.request(ref, "presence", connected=0))
        self.assertEqual(result["effects"][0]["target"], "Messages:other")
        self.assertIn("Job:113", result["effects"][0]["text"])
