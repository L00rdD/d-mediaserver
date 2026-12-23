import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(__file__))
import builds  # noqa: E402

HERE = os.path.dirname(__file__)


class Contract(unittest.TestCase):
    """Portkey's builds keep to contracts/mobile.json, "adhoc"."""

    def setUp(self):
        with open(os.path.join(HERE, "..", "contracts", "mobile.json")) as f:
            self.workflow = json.load(f)["adhoc"]["workflow"]

    def test_the_workflow_portkey_starts(self):
        self.assertEqual(builds.WORKFLOW, os.path.basename(self.workflow["file"]))

    def test_the_inputs_it_sends_and_the_run_it_looks_for(self):
        sent = []
        builds.start("t" * 16, {"kind": "invite", "path": "x", "device": {"udid": "u"}}, now=1,
                     call=lambda path, body=None: (sent.append(body), (204, None, None))[1])
        self.assertEqual(set(sent[0]["inputs"]), set(self.workflow["inputs"]))
        self.assertEqual(self.workflow["runName"], "adhoc <request>")

    def test_the_artifact_it_takes(self):
        source = open(os.path.join(HERE, "builds.py")).read()
        self.assertIn(f'a.get("name") == "{self.workflow["artifact"]["name"]}"', source)
        for name in self.workflow["artifact"]["files"]:
            self.assertIn(f'"{name}"', source)


if __name__ == "__main__":
    unittest.main()
