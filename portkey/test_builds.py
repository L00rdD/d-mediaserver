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


def with_builders(test, token="x", mac=""):
    for name, value in (("TOKEN", token), ("MAC", mac)):
        p = mock.patch.object(builds, name, value)
        p.start()
        test.addCleanup(p.stop)


class Start(unittest.TestCase):
    def setUp(self):
        with_builders(self)

    def test_dispatches_the_workflow_with_the_iphone(self):
        github = FakeGitHub()
        build = builds.start("abcdefghijklmnop", LINK, now=1000, call=github)
        self.assertEqual(build, {"request": "abcdefghij-1000", "udid": LINK["device"]["udid"], "name": "iPhone de Léa",
                                 "state": "running", "since": 1000, "where": "github"})
        path, body = github.calls[0]
        self.assertEqual(path, f"{REPO}/actions/workflows/adhoc.yml/dispatches")
        self.assertEqual(body, {"ref": "main", "inputs": {"request": "abcdefghij-1000", "udid": LINK["device"]["udid"],
                                                          "name": "iPhone de Léa"}})

    def test_no_iphone_yet_or_github_refusing_is_an_error(self):
        with_builders(self)
        with self.assertRaises(ValueError):
            builds.start("t" * 16, {"kind": "invite", "path": "x", "device": None}, call=FakeGitHub())
        with self.assertRaises(ValueError):
            builds.start("t" * 16, LINK, call=FakeGitHub(dispatch=401))


class Release(unittest.TestCase):
    def setUp(self):
        with_builders(self, mac="http://mac:8597")

    def test_a_new_version_registers_no_iphone(self):
        mac = FakeMac()
        build = builds.release(now=1000, call=FakeGitHub(), ask_mac=mac)
        self.assertEqual(build, {"request": "release-1000", "udid": "", "name": "", "state": "running", "since": 1000,
                                 "where": "mac", "seen": 1000})
        self.assertEqual(mac.calls[1], ("/build", {"request": "release-1000", "udid": "", "name": ""}))
        github = FakeGitHub()
        self.assertEqual(builds.release(now=1, call=github, ask_mac=FakeMac(health=(0, None)))["where"], "github")
        self.assertEqual(github.calls[0][1]["inputs"], {"request": "release-1", "udid": "", "name": ""})


class FakeMac:
    """The Mac's build service: its health, a build's state, its files."""

    def __init__(self, health=(200, {"ok": True, "busy": False}), start=202, state=None, files=200):
        self.health, self.start, self.state, self.files = health, start, state, files
        self.calls = []

    def __call__(self, path, body=None, timeout=30):
        self.calls.append((path, body))
        if path == "/health":
            return self.health
        if path == "/build":
            return self.start, {}
        if path.endswith(("app.ipa", "app.json")):
            return (self.files, b"PK ipa" if path.endswith("ipa") else {"udids": []})
        return self.state or (0, None)


class Mac(unittest.TestCase):
    build = {"request": "r1", "udid": "u", "name": "n", "state": "running", "since": 1000, "where": "mac", "seen": 1000}

    def setUp(self):
        with_builders(self, mac="http://mac:8597")

    def test_the_mac_first_when_it_is_free(self):
        mac = FakeMac()
        build = builds.start("abcdefghijklmnop", LINK, now=1000, call=FakeGitHub(), ask_mac=mac)
        self.assertEqual((build["where"], build["seen"]), ("mac", 1000))
        self.assertEqual(mac.calls[1], ("/build", {"request": "abcdefghij-1000", "udid": LINK["device"]["udid"],
                                                  "name": "iPhone de Léa"}))

    def test_github_when_the_mac_sleeps_or_is_busy(self):
        for mac in (FakeMac(health=(0, None)), FakeMac(health=(200, {"busy": True})), FakeMac(start=409)):
            self.assertEqual(builds.start("t" * 16, LINK, now=1, call=FakeGitHub(), ask_mac=mac)["where"], "github")

    def test_neither_builder_is_an_error(self):
        with mock.patch.object(builds, "TOKEN", ""), self.assertRaises(ValueError):
            builds.start("t" * 16, LINK, call=FakeGitHub(), ask_mac=FakeMac(health=(0, None)))

    def test_under_way_then_done_and_brought_back(self):
        running = builds.follow(self.build, now=1100, ask_mac=FakeMac(state=(200, {"state": "running"})))
        self.assertEqual((running["state"], running["seen"]), ("running", 1100))
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(builds.invites, "APP_DIR", folder):
            done = builds.follow(self.build, now=1200, ask_mac=FakeMac(state=(200, {"state": "done"})))
            self.assertEqual(open(os.path.join(folder, "app.ipa"), "rb").read(), b"PK ipa")
            self.assertEqual(json.load(open(os.path.join(folder, "app.json"))), {"udids": []})
        self.assertEqual((done["state"], done["at"]), ("done", 1200))

    def test_failed_quiet_or_unfetchable_goes_to_github(self):
        github = FakeGitHub()
        failed = builds.follow(self.build, now=1100, call=github, ask_mac=FakeMac(state=(200, {"state": "failed", "why": "archive"})))
        self.assertEqual((failed["where"], failed["mac"], failed["request"]), ("github", "archive", "r1-gh"))
        quiet = builds.follow(self.build, now=1000 + builds.MAC_GRACE + 1, call=github, ask_mac=FakeMac())
        self.assertEqual((quiet["where"], quiet["mac"]), ("github", "le Mac ne répond plus"))
        self.assertEqual(builds.follow(self.build, now=1100, call=github, ask_mac=FakeMac()), self.build, "quiet a moment")
        broken = builds.follow(self.build, now=1100, call=github, ask_mac=FakeMac(state=(200, {"state": "done"}), files=500))
        self.assertEqual(broken["where"], "github")

    def test_without_github_a_mac_failure_is_the_end(self):
        with mock.patch.object(builds, "TOKEN", ""):
            failed = builds.follow(self.build, now=1100, call=FakeGitHub(), ask_mac=FakeMac(state=(200, {"state": "failed"})))
        self.assertEqual(failed["state"], "failed")

    def test_the_mac_is_asked_with_the_key(self):
        seen = []

        class Answer(io.BytesIO):
            status = 200

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        def opener(request, timeout):
            seen.append((request.full_url, request.get_header("X-build-key"), timeout))
            return Answer(b'{"ok": true}')

        with mock.patch.object(builds, "MAC_KEY", "secret"):
            self.assertEqual(builds.mac("/health", timeout=3, opener=opener), (200, {"ok": True}))
        self.assertEqual(seen, [("http://mac:8597/health", "secret", 3)])

        def refusing(request, timeout):
            raise urllib.error.HTTPError(request.full_url, 403, "no", {}, io.BytesIO(b'{"error": "no key"}'))

        self.assertEqual(builds.mac("/x", opener=refusing), (403, {"error": "no key"}))
        self.assertEqual(builds.mac("/x", opener=lambda r, timeout: (_ for _ in ()).throw(OSError())), (0, None))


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

    def test_follow_builds_follows_a_new_version_too(self):
        portkey.releasing({"request": "release-1", "state": "running", "since": 1})
        portkey.follow_builds(follow=lambda build: dict(build, state="done"))
        self.assertEqual(portkey.release()["state"], "done")
        portkey.follow_builds(follow=lambda build: self.fail("a finished build is left alone"))

    def test_a_broken_release_file_is_no_release(self):
        os.makedirs(os.path.dirname(portkey.RELEASE), exist_ok=True)
        for broken in ("{", "[]"):
            with open(portkey.RELEASE, "w") as f:
                f.write(broken)
            self.assertEqual(portkey.release(), {})

    def test_ready_with_a_builder(self):
        with mock.patch.object(builds, "TOKEN", ""), mock.patch.object(builds, "MAC", ""):
            self.assertFalse(builds.ready())
        with mock.patch.object(builds, "TOKEN", ""), mock.patch.object(builds, "MAC", "http://mac"):
            self.assertTrue(builds.ready())


class AdminDoor(Base):
    """"Publier une nouvelle version" and what the installed apps read."""

    def setUp(self):
        super().setUp()
        from test_invites import put_build
        from test_portkey import serve

        self.put_build = put_build
        self.app = os.path.join(self.tmp.name, "app")
        for target, name, value in ((portkey.invites, "APP_DIR", self.app), (portkey, "address", lambda: "https://door.example")):
            p = mock.patch.object(target, name, value)
            p.start()
            self.addCleanup(p.stop)
        self.admin = f"http://127.0.0.1:{serve(self, portkey.Admin)}"

    def ask(self, path, method="GET"):
        request = urllib.request.Request(self.admin + path, method=method, data=b"" if method == "POST" else None)
        try:
            with urllib.request.urlopen(request) as reply:
                return reply.status, json.load(reply)
        except urllib.error.HTTPError as error:
            return error.code, json.load(error)

    def test_publishing_starts_one_build_at_a_time(self):
        with_builders(self, token="", mac="")
        self.assertEqual(self.ask("/api/release", "POST")[0], 404, "no builder")
        with_builders(self)
        with mock.patch.object(builds, "release", lambda: {"request": "release-1", "state": "running", "since": 1}):
            self.assertEqual(self.ask("/api/release", "POST"), (202, {"request": "release-1", "state": "running", "since": 1}))
            self.assertEqual(self.ask("/api/release", "POST")[0], 409)
            self.assertEqual(self.ask("/api/links")[1]["release"]["request"], "release-1")
        portkey.releasing({"state": "done"})
        with mock.patch.object(builds, "release", mock.Mock(side_effect=ValueError("non"))):
            self.assertEqual(self.ask("/api/release", "POST"), (400, {"error": "non"}))

    def test_the_apps_read_the_newest_build(self):
        self.assertEqual(self.ask("/api/app.json")[0], 404)
        self.assertIsNone(self.ask("/api/links")[1]["app"])
        self.put_build(self.app, [], version="7")
        code, update = self.ask("/api/app.json")
        self.assertEqual((code, update["version"]), (200, "7"))
        self.assertIn("https://door.example/u/", update["install"])
        self.assertEqual(self.ask("/api/links")[1]["app"], {"version": "7", "short": ""})


if __name__ == "__main__":
    unittest.main()
