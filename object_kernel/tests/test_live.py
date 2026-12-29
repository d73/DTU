import json
import tempfile
import unittest
from pathlib import Path

from object_kernel.live import dispatch


class LiveObjects(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.teams = self.root / "teams.jsonc"
        self.teams.write_text(json.dumps({"teams": {
            name: {"members": {"Worker": {}}} for name in ("Blue", "Green")
        }}))
        data = self.root / "aiChat/data"
        data.mkdir(parents=True)
        self.data = data
        row = {"id": 0, "text": "excluded"}
        (data / "messages.jsonl").write_text(json.dumps(dict(row, channel="room")))
        (data / "jobs.json").write_text(json.dumps([
            {"id": i, "channel": "room", "messages": [row]} for i in (1, 2)
        ]))

    def call(self, op, host="termgrid", **args):
        return dispatch(self.root, self.teams, op, args, host=host)

    def test_scoped_zero(self):
        refs = []
        for context in ({"job": "1"}, {"job": "2"}, {"channel": "room"}):
            selection = self.call("locate", kind="Message", id="0", **context)
            refs.append(selection["ref"])
            dump = self.call("dump", **selection)
            self.assertNotIn("excluded", json.dumps(dump))
            self.assertFalse(dump["actions"])
        self.assertEqual(len(set(refs)), 3)

    def test_offline_members(self):
        target = {"kind": "Member", "id": "Worker"}
        with self.assertRaises(ValueError):
            self.call("locate", "builder", **target)
        blue = self.call("locate", "builder", team="Blue", **target)
        green = self.call("locate", "builder", team="Green", **target)
        self.assertNotEqual(blue, green)

    def test_cannot_supply_host_authority(self):
        ref = self.call("locate", kind="Job", id="1")
        with self.assertRaises(ValueError):
            self.call("invoke", action="complete", actor="operator", **ref)
        with self.assertRaises(ValueError):
            self.call("list", "aichat", actor="operator")
