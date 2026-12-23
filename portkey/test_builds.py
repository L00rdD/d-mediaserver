import io
import json
import os
import sys
import tempfile
import unittest
import urllib.error
import zipfile
from unittest import mock

sys.path.insert(0, os.path.dirname(__file__))
import builds  # noqa: E402
import portkey  # noqa: E402
from test_portkey import Base  # noqa: E402

LINK = {"kind": "invite", "path": "Léa", "device": {"udid": "00008140-0006741A0A32801C", "name": "iPhone de Léa"}}
REPO = "/repos/L00rdD/d-mediaserver-mobile"


class FakeGitHub:
    """GitHub's API as the build uses it: dispatch, runs, artifacts, the artifact's redirect."""

    def __init__(self, runs=(), artifacts=(), dispatch=204, zip_status=302):
        self.runs, self.artifacts, self.dispatch, self.zip_status = list(runs), list(artifacts), dispatch, zip_status
        self.calls = []

    def __call__(self, path, body=None, method=None):
        self.calls.append((path, body))
        if path.endswith("/dispatches"):
            return self.dispatch, None, None
        if "/runs?" in path:
            return 200, {"workflow_runs": self.runs}, None
        if path.endswith("/artifacts"):
            return 200, {"artifacts": self.artifacts}, None
        if path.endswith("/zip"):
            return self.zip_status, None, "https://storage.example/app.zip"
        return 404, None, None


def artifact_zip():
    raw = io.BytesIO()
    with zipfile.ZipFile(raw, "w") as z:
        z.writestr("app.ipa", b"PK ipa")
        z.writestr("app.json", json.dumps({"version": "9", "udids": [LINK["device"]["udid"]]}))
    raw.seek(0)
    return raw


class Download(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class Start(unittest.TestCase):
    def test_dispatches_the_workflow_with_the_iphone(self):
        github = FakeGitHub()
        build = builds.start("abcdefghijklmnop", LINK, now=1000, call=github)
        self.assertEqual(build, {"request": "abcdefghij-1000", "state": "running", "since": 1000})
        path, body = github.calls[0]
        self.assertEqual(path, f"{REPO}/actions/workflows/adhoc.yml/dispatches")
        self.assertEqual(body, {"ref": "main", "inputs": {"request": "abcdefghij-1000", "udid": LINK["device"]["udid"],
                                                          "name": "iPhone de Léa"}})

    def test_no_iphone_yet_or_github_refusing_is_an_error(self):
        with self.assertRaises(ValueError):
            builds.start("t" * 16, {"kind": "invite", "path": "x", "device": None}, call=FakeGitHub())
        with self.assertRaises(ValueError):
            builds.start("t" * 16, LINK, call=FakeGitHub(dispatch=401))


class Follow(unittest.TestCase):
    build = {"request": "r1", "state": "running", "since": 1000}

    def run_named(self, **more):
        return {"id": 7, "display_title": "adhoc r1", "html_url": "https://github.com/run/7", **more}

    def test_not_started_yet_then_given_up(self):
        github = FakeGitHub(runs=[{"display_title": "adhoc other"}])
        self.assertEqual(builds.follow(self.build, now=1100, call=github), self.build)
        self.assertEqual(builds.follow(self.build, now=1000 + builds.TOO_LONG + 1, call=github)["state"], "failed")

    def test_under_way_then_failed(self):
        running = builds.follow(self.build, now=1100, call=FakeGitHub(runs=[self.run_named(status="in_progress")]))
        self.assertEqual((running["state"], running["run"]), ("running", "https://github.com/run/7"))
        failed = builds.follow(self.build, call=FakeGitHub(runs=[self.run_named(status="completed", conclusion="failure")]))
        self.assertEqual(failed["state"], "failed")

    def test_succeeded_the_app_is_brought_back(self):
        fetched = []
        github = FakeGitHub(runs=[self.run_named(status="completed", conclusion="success")])
        done = builds.follow(self.build, now=2000, call=github, fetch=lambda run, call: fetched.append(run["id"]))
        self.assertEqual((done["state"], done["at"], fetched), ("done", 2000, [7]))

    def test_a_fetch_that_fails_is_a_failed_build(self):
        def broken(run, call):
            raise ValueError("la construction n'a rien laissé")

        github = FakeGitHub(runs=[self.run_named(status="completed", conclusion="success")])
        failed = builds.follow(self.build, call=github, fetch=broken)
        self.assertEqual((failed["state"], failed["why"]), ("failed", "la construction n'a rien laissé"))

    def test_runs_github_does_not_give_are_no_run(self):
        self.assertIsNone(builds.find_run("r1", call=lambda path: (500, None, None)))


class Fetch(unittest.TestCase):
    def test_the_artifact_lands_in_the_app_folder(self):
        with tempfile.TemporaryDirectory() as folder:
            github = FakeGitHub(artifacts=[{"id": 3, "name": "app"}])
            builds.fetch_app({"id": 7}, folder, call=github, download=lambda url, timeout: Download(artifact_zip().read()))
            self.assertEqual(open(os.path.join(folder, "app.ipa"), "rb").read(), b"PK ipa")
            self.assertEqual(json.load(open(os.path.join(folder, "app.json")))["version"], "9")
            self.assertEqual(github.calls[-1][0], f"{REPO}/actions/artifacts/3/zip")

    def test_no_artifact_or_no_redirect_is_an_error(self):
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaises(ValueError):
                builds.fetch_app({"id": 7}, folder, call=FakeGitHub())
            with self.assertRaises(ValueError):
                builds.fetch_app({"id": 7}, folder, call=FakeGitHub(artifacts=[{"id": 3, "name": "app"}], zip_status=404))


class Api(unittest.TestCase):
    def test_a_request_with_the_token_and_github_headers(self):
        seen = []

        class Answer(io.BytesIO):
            status = 204
            headers = {}

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        def opener(request, timeout):
            seen.append(request)
            return Answer(b"")

        with mock.patch.object(builds, "TOKEN", "secret"):
            self.assertEqual(builds.github("/x", {"a": 1}, opener=opener)[0], 204)
        self.assertEqual(seen[0].get_header("Authorization"), "Bearer secret")
        self.assertEqual(seen[0].get_method(), "POST")

    def test_an_error_answer_is_given_back(self):
        def opener(request, timeout):
            raise urllib.error.HTTPError(request.full_url, 302, "Found", {"Location": "https://s/x"}, io.BytesIO(b""))

        self.assertEqual(builds.github("/zip", opener=opener), (302, None, "https://s/x"))


class Portkey(Base):
    """The admin door's "Envoyer l'app" and the follower."""

    def setUp(self):
        super().setUp()
        self.token = portkey.create("invite", "Léa", 48)
        portkey.received(self.token, LINK["device"])

    def test_follow_builds_updates_the_running_ones(self):
        portkey.building(self.token, {"request": "r1", "state": "running", "since": 1})
        portkey.follow_builds(follow=lambda build: dict(build, state="done"))
        self.assertEqual(portkey.alive(self.token)["build"]["state"], "done")
        portkey.follow_builds(follow=lambda build: self.fail("a finished build is left alone"))

    def test_ready_only_with_a_token(self):
        with mock.patch.object(builds, "TOKEN", ""):
            self.assertFalse(builds.ready())
        with mock.patch.object(builds, "TOKEN", "x"):
            self.assertTrue(builds.ready())


if __name__ == "__main__":
    unittest.main()
