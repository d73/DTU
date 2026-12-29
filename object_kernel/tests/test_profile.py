import json
import tempfile
import unittest
from pathlib import Path

from object_kernel.profile import load_profile


class SnapshotTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "Team"
        self.write("teams.jsonc", {"teams": {"Team": {
            "members": {"A": {"reportsTo": "Bots"}}, "groups": {"Bots": {}},
            "paneIds": {"A": "template"}}}})
        self.write("TermGrid/start.jsonc", {"profile": "p", "workspaces": [
            {"id": "w", "destination": "chat", "panes": [
                {"id": "placement", "template": "template"}]}]})

    def write(self, path, value):
        file = self.root / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(json.dumps(value))

    def load(self):
        self.graph = load_profile(self.root, self.root / "teams.jsonc")
        for obj in self.graph.values():
            for link in obj["relations"].values():
                for ref in link if isinstance(link, list) else [link]:
                    self.assertIn(ref, self.graph)
        self.assertNotIn("PRIVATE", json.dumps(self.graph))

    def objects(self, kind):
        return [v for v in self.graph.values() if v["type"] == kind]

    def test_threads(self):
        self.write("aiChat/data/jobs.json", [
            {"id": i, "uid": str(i), "status": status, "channel": "chat",
                 "wait_target": {"kind": "job", "job_id": 2} if i == 1 else None,
                 "messages": [{"id": 0, "sender_identity": "PRIVATE", "metadata": {
                     "choices": ["a", "b"], "resolved": False}},
                     {"id": 1, "reply_to": 0}, {"id": 2, "reply_to": 9}]}
            for i, status in enumerate(["open", "done", "archived"])])
        self.load()
        self.assertEqual([j["fields"]["state"] for j in self.objects("Job")],
                         ["Todo", "Active", "Closed"])
        self.assertEqual(len(self.objects("Reply")), 3)
        self.assertEqual(len(self.objects("Decision")), 3)
        self.assertEqual(self.objects("WaitTarget")[0]["relations"]["job"], "Job:p/2")

    def test_session_scope(self):
        self.write("TermGrid/layout-session.json", {
            "workspaces": [{"id": "web", "url": "https://example.com/?PRIVATE"}],
            "sessions": {"w": [{"id": i, "agent": "A", "active": True} for i in range(2)]}})
        self.load()
        self.assertEqual([w["fields"]["connected"] for w in self.objects("Workspace")],
                         [1, None])
        self.assertEqual(self.objects("Pane")[0]["relations"]["template"],
                         self.objects("Member")[0]["relations"]["template"])
        self.assertEqual(len(self.objects("Group")[0]["relations"]["members"]), 1)

    def test_missing_and_empty(self):
        self.load()
        self.assertIsNone(self.objects("Workspace")[0]["fields"]["connected"])
        self.write("TermGrid/layout-session.json", {"sessions": {"w": []}})
        self.load()
        self.assertEqual(self.objects("Workspace")[0]["fields"]["connected"], 0)
