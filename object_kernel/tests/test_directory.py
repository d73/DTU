import json
import tempfile
import unittest
from pathlib import Path

from object_kernel.directory import load_directory


class DirectoryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "teams.jsonc"

    def test_missing(self):
        graph = load_directory(self.path)
        self.assertEqual(graph["Teams:directory"]["relations"]["items"], [])
        self.assertFalse(self.path.exists())

    def test_shared_agent_and_scoped_templates(self):
        team = {"groups": {"Bots": {}}, "agreement": "PRIVATE", "paneIds": {"A": "slot"},
                    "members": {"A": {"reportsTo": "Bots", "instructions": "PRIVATE", "jobTitle": "Dev"},
                             "B": {"reportsTo": "A"}}, "order": ["B", "A"]}
        data = {"agents": {"A": {"ai": "codex", "token": "PRIVATE"}, "Idle": {}},
                    "teams": {"First": team, "Second": dict(team, profileId="two")}}
        self.path.write_text("// directory\n" + json.dumps(data), encoding="utf-8-sig")
        graph = load_directory(self.path)
        self.assertNotIn("PRIVATE", json.dumps(graph))
        for obj in graph.values():
            for value in obj["relations"].values():
                for ref in value if isinstance(value, list) else [value]:
                    self.assertIn(ref, graph)

        def links(ref):
            return graph[ref]["relations"]

        agents = links(links("Teams:directory")["agents"])["items"]
        self.assertEqual(len(agents), 3)
        self.assertEqual(links(agents[1])["memberships"], [])
        first, second = links(agents[0])["memberships"]
        self.assertNotEqual(links(first)["template"], links(second)["template"])
        for member in (first, second):
            root = links(member)["team"]
            self.assertEqual(links(links(member)["template"])["member"], member)
            group = links(member)["reportsTo"]
            self.assertEqual(links(group)["members"], [member])
            self.assertEqual(links(group)["reportsTo"], links(root)["humanManager"])
            self.assertEqual(links(links(root)["members"])["items"],
                             [*links(member)["directReports"], member])
