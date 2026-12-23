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
        from unittest import mock

        sent = []
        self.addCleanup(mock.patch.stopall)
        mock.patch.object(builds, "TOKEN", "x").start()
        mock.patch.object(builds, "MAC", "").start()
        builds.start("t" * 16, {"kind": "invite", "path": "x", "device": {"udid": "u"}}, now=1,
                     call=lambda path, body=None: (sent.append(body), (204, None, None))[1])
        self.assertEqual(set(sent[0]["inputs"]), set(self.workflow["inputs"]))
        self.assertEqual(self.workflow["runName"], "adhoc <request>")

    def test_the_artifact_it_takes(self):
        source = open(os.path.join(HERE, "builds.py")).read()
        self.assertIn(f'a.get("name") == "{self.workflow["artifact"]["name"]}"', source)
        for name in self.workflow["artifact"]["files"]:
            self.assertIn(f'"{name}"', source)


class MacContract(unittest.TestCase):
    def test_the_routes_portkey_asks_the_mac(self):
        with open(os.path.join(HERE, "..", "contracts", "mobile.json")) as f:
            routes = json.load(f)["adhoc"]["macBuilder"]["routes"]
        source = open(os.path.join(HERE, "builds.py")).read()
        for route in ('"/health"', '"/build"', 'f"/build/{build[\'request\']}"', 'f"/build/{build[\'request\']}/{name}"'):
            self.assertIn(route, source)
        self.assertEqual(set(routes), {"GET /health", "POST /build", "GET /build/<request>",
                                       "GET /build/<request>/app.ipa", "GET /build/<request>/app.json"})


class UpdatesContract(unittest.TestCase):
    """What the installed apps read keeps to contracts/mobile.json, "updates"."""

    def setUp(self):
        with open(os.path.join(HERE, "..", "contracts", "mobile.json")) as f:
            self.updates = json.load(f)["updates"]

    def test_the_answer_has_the_fields_and_its_link(self):
        import tempfile

        import invites

        with tempfile.TemporaryDirectory() as folder:
            answer = invites.update({"version": "9", "short": "0.1.0"}, "https://door.example", os.path.join(folder, "k"))
        self.assertEqual(set(answer), set(self.updates["answer"]))
        self.assertTrue(answer["install"].startswith("itms-services://?action=download-manifest&url=https://door.example/u/"))

    def test_the_home_page_passes_the_route_to_portkey(self):
        caddy = open(os.path.join(HERE, "..", "home", "Caddyfile")).read()
        path = self.updates["route"].split()[1]
        self.assertIn(f"handle {path} {{\n\t\trewrite * /api/app.json\n\t\treverse_proxy portkey:8589", caddy)


if __name__ == "__main__":
    unittest.main()
