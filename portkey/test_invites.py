import http.server
import json
import os
import plistlib
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from unittest import mock

sys.path.insert(0, os.path.dirname(__file__))
import invites  # noqa: E402
import portkey  # noqa: E402
from test_portkey import Base, serve  # noqa: E402

UDID = "00008140-0006741A0A32801C"


def answer_of(udid=UDID, **more):
    """What iOS posts back from the profile: a CMS signature around the device's plist."""
    attributes = {"UDID": udid, "PRODUCT": "iPhone17,5", "VERSION": "23H24", "DEVICE_NAME": "iPhone de Léa", **more}
    return b"0\x82\x0b\x01\x06\x09*\x86H\x86\xf7\r\x01\x07\x02" + plistlib.dumps(attributes) + b"\xa0\x82\x08\x00junk"


def put_build(folder, udids, version="3"):
    os.makedirs(folder, exist_ok=True)
    with open(os.path.join(folder, "app.ipa"), "wb") as f:
        f.write(b"PK\x03\x04 an ipa")
    with open(os.path.join(folder, "app.json"), "w") as f:
        json.dump({"version": version, "bundle": "com.l0rdd.mediaserver", "udids": udids}, f)


class Pieces(unittest.TestCase):
    def test_the_profile_asks_iOS_for_the_udid_at_the_link(self):
        profile = plistlib.loads(invites.profile("t" * 32, "https://door.example"))
        self.assertEqual(profile["PayloadType"], "Profile Service")
        self.assertEqual(profile["PayloadContent"]["URL"], f"https://door.example/i/{'t' * 32}/udid")
        self.assertIn("UDID", profile["PayloadContent"]["DeviceAttributes"])

    def test_the_device_is_read_from_the_signed_answer(self):
        self.assertEqual(invites.device_from(answer_of()), {
            "udid": UDID, "product": "iPhone17,5", "version": "23H24", "name": "iPhone de Léa"})

    def test_answers_without_a_good_udid_are_no_device(self):
        self.assertIsNone(invites.device_from(b"nothing here"))
        self.assertIsNone(invites.device_from(answer_of(udid="nope")))
        self.assertIsNone(invites.device_from(b"<?xml version='1.0'?><plist>broken</plist>"))

    def test_a_build_needs_its_ipa_and_its_udids(self):
        with tempfile.TemporaryDirectory() as folder:
            self.assertIsNone(invites.build(folder))
            put_build(folder, [UDID])
            self.assertEqual(invites.build(folder)["udids"], [UDID])
            os.remove(os.path.join(folder, "app.ipa"))
            self.assertIsNone(invites.build(folder))

    def test_installable_only_for_an_iphone_the_build_knows(self):
        link = {"device": {"udid": UDID.lower()}}
        self.assertTrue(invites.installable(link, {"udids": [UDID]}))
        self.assertFalse(invites.installable(link, {"udids": ["other"]}))
        self.assertFalse(invites.installable({"device": None}, {"udids": [UDID]}))
        self.assertFalse(invites.installable(link, None))

    def test_a_registered_iphone_sees_where_its_app_stands(self):
        link = {"path": "Gil", "device": {"udid": UDID, "product": "iPhone15,5"}}
        page = invites.page("t" * 32, link, None, "https://door.example", now=1000)
        self.assertIn("pas encore lancée", page)
        self.assertIn('http-equiv="refresh"', page)
        link["build"] = {"state": "running", "where": "mac", "since": 1000}
        self.assertIn("sur le Mac : elle vient de démarrer", invites.page("t" * 32, link, None, "", now=1030))
        link["build"] = {"state": "running", "where": "github", "since": 1000}
        self.assertIn("sur GitHub : elle a démarré il y a 3 min", invites.page("t" * 32, link, None, "", now=1200))
        link["build"] = {"state": "failed", "since": 1000}
        self.assertIn("a échoué", invites.page("t" * 32, link, None, "", now=1200))
        ready = invites.page("t" * 32, link, {"udids": [UDID]}, "https://door.example")
        self.assertIn("Installer l'app", ready)
        self.assertNotIn('http-equiv="refresh"', ready)
        self.assertNotIn('http-equiv="refresh"', invites.page("t" * 32, {"path": "Gil"}, None, ""))

    def test_the_manifest_points_at_the_ipa(self):
        items = plistlib.loads(invites.manifest("https://door.example/x/app.ipa", {"version": "3", "bundle": "b"}))["items"]
        self.assertEqual(items[0]["assets"][0]["url"], "https://door.example/x/app.ipa")
        self.assertEqual(items[0]["metadata"]["bundle-version"], "3")

    def test_an_update_token_is_kept_per_build_and_changes_with_it(self):
        with tempfile.TemporaryDirectory() as folder:
            key = os.path.join(folder, "state", "update.key")
            self.assertIsNone(invites.update_token(None, key))
            first = invites.update_token({"version": "3"}, key)
            self.assertRegex(first, "^[0-9a-f]{32}$")
            self.assertEqual(invites.update_token({"version": "3"}, key), first)
            self.assertNotEqual(invites.update_token({"version": "4"}, key), first)
            os.remove(key)
            self.assertNotEqual(invites.update_token({"version": "3"}, key), first, "a new secret, new tokens")

    def test_an_update_says_the_build_and_its_install_link(self):
        with tempfile.TemporaryDirectory() as folder:
            key = os.path.join(folder, "update.key")
            info = {"version": "2612232130", "short": "0.1.0", "udids": []}
            token = invites.update_token(info, key)
            self.assertEqual(invites.update(info, "https://door.example", key), {
                "version": "2612232130", "short": "0.1.0",
                "install": f"itms-services://?action=download-manifest&url=https://door.example/u/{token}/manifest.plist"})
            self.assertEqual(invites.update(info, "", key)["install"], "", "no tunnel, no link")


class Doors(Base):
    def setUp(self):
        super().setUp()
        self.app = os.path.join(self.tmp.name, "app")
        patcher = mock.patch.object(invites, "APP_DIR", self.app)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.public = f"http://127.0.0.1:{serve(self, portkey.Public)}"
        self.token = portkey.create("invite", " Léa ", 48)

    def ask(self, path, body=None):
        request = urllib.request.Request(self.public + path, data=body, method="POST" if body else "GET",
                                         headers={"Host": "door.example"})

        class NoRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, *a):
                return None

        try:
            with urllib.request.build_opener(NoRedirect).open(request) as reply:
                return reply.status, reply.headers, reply.read()
        except urllib.error.HTTPError as error:
            return error.code, error.headers, error.read()

    def test_an_invitation_is_for_someone(self):
        link = portkey.alive(self.token)
        self.assertEqual((link["kind"], link["path"], link["title"]), ("invite", "Léa", "Invitation · Léa"))
        with self.assertRaises(ValueError):
            portkey.create("invite", "  ", 48)

    def test_from_the_page_to_the_app(self):
        code, _, page = self.ask(f"/i/{self.token}")
        self.assertEqual(code, 200)
        self.assertIn("Enregistrer mon iPhone".encode(), page)
        code, headers, profile = self.ask(f"/i/{self.token}/profile.mobileconfig")
        self.assertEqual(headers["Content-Type"], "application/x-apple-aspen-config")
        self.assertEqual(plistlib.loads(profile)["PayloadContent"]["URL"], f"https://door.example/i/{self.token}/udid")
        # the app is not there for this iPhone yet
        self.assertEqual(self.ask(f"/i/{self.token}/manifest.plist")[0], 404)

        code, headers, _ = self.ask(f"/i/{self.token}/udid", answer_of())
        self.assertEqual((code, headers["Location"]), (301, f"https://door.example/i/{self.token}"))
        self.assertEqual(portkey.alive(self.token)["device"]["udid"], UDID)
        self.assertIn("est enregistré".encode(), self.ask(f"/i/{self.token}")[2])

        put_build(self.app, [UDID])
        page = self.ask(f"/i/{self.token}")[2]
        self.assertIn(b"itms-services://?action=download-manifest", page)
        manifest = plistlib.loads(self.ask(f"/i/{self.token}/manifest.plist")[2])
        self.assertEqual(manifest["items"][0]["assets"][0]["url"], f"https://door.example/i/{self.token}/app.ipa")
        code, _, ipa = self.ask(f"/i/{self.token}/app.ipa")
        self.assertEqual((code, ipa), (200, b"PK\x03\x04 an ipa"))
        self.assertEqual(portkey.alive(self.token)["downloads"], 1)

    def test_the_status_names_the_iphones_waiting_for_their_app(self):
        waiting = lambda: portkey.status()["waiting"]
        with mock.patch.object(portkey, "address", return_value=""), mock.patch.object(portkey, "apps", return_value=[]):
            self.assertEqual(waiting(), [], "no iPhone registered yet")
            self.ask(f"/i/{self.token}/udid", answer_of())
            self.assertEqual(waiting(), [{"name": "Léa", "build": ""}])
            portkey.building(self.token, {"state": "running", "since": 1})
            self.assertEqual(waiting(), [{"name": "Léa", "build": "running"}])
            put_build(self.app, [UDID])
            self.assertEqual(waiting(), [], "its app is there")

    def test_the_admins_hear_of_each_step_and_everyone_of_a_new_version(self):
        with mock.patch.object(portkey, "notify") as notify:
            self.ask(f"/i/{self.token}/udid", answer_of())
            self.ask(f"/i/{self.token}/udid", answer_of())  # the same iPhone again
            notify.assert_called_once_with("Léa attend l'app", mock.ANY)
            portkey.building(self.token, {"state": "running"})
            portkey.building(self.token, {"state": "done"})
            self.assertEqual(notify.call_args.args[0], "L'app de Léa est prête")
            portkey.building(self.token, {"state": "running"})
            portkey.building(self.token, {"state": "failed", "why": "GitHub a refusé"})
            self.assertEqual(notify.call_args.args, ("L'app de Léa n'a pas pu être construite", "GitHub a refusé"))
            portkey.building("unknown", {"state": "done"})
            portkey.received("unknown", {"udid": "x"})
            self.assertEqual(notify.call_count, 3)

            release = os.path.join(self.tmp.name, "release.json")
            put_build(self.app, [], version="5")
            with open(os.path.join(self.app, "app.json"), "w") as f:
                json.dump({"version": "5", "short": "0.1.31", "udids": []}, f)
            with mock.patch.object(portkey, "RELEASE", release):
                portkey.releasing({"state": "running"})
                portkey.releasing({"state": "done"})
                self.assertEqual(notify.call_args.args, ("Nouvelle version de l'app 0.1.31", "Ouvre l'app pour l'installer.", "all"))
                portkey.releasing({"state": "done"})  # seen again: no second one
                portkey.releasing({"state": "running"})
                portkey.releasing({"state": "failed"})
                self.assertEqual(notify.call_args.args[0], "La nouvelle version n'a pas pu être construite")
            self.assertEqual(notify.call_count, 5)

    def test_notifications_go_to_the_devices_service(self):
        got = []

        class Door(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                got.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
                self.send_response(202)
                self.end_headers()

            def log_message(self, *a):
                pass

        door = http.server.HTTPServer(("127.0.0.1", 0), Door)
        threading.Thread(target=door.serve_forever, daemon=True).start()
        self.addCleanup(door.shutdown)
        with mock.patch.object(portkey, "NOTIFY", f"http://127.0.0.1:{door.server_address[1]}/notify"):
            portkey.notify("T", "B", "all")
            for _ in range(100):
                if got:
                    break
                time.sleep(0.01)
        self.assertEqual(got, [{"title": "T", "body": "B", "to": "all"}])
        with mock.patch.object(portkey, "NOTIFY", ""), mock.patch.object(portkey.threading, "Thread") as thread:
            portkey.notify("T", "B")
            thread.assert_not_called()
        with mock.patch.object(portkey, "NOTIFY", "http://127.0.0.1:9/notify"), mock.patch("builtins.print") as said:
            portkey.notify("T", "B")
            for _ in range(200):
                if said.called:
                    break
                time.sleep(0.01)
            self.assertIn("notify:", said.call_args.args[0])

    def test_a_build_for_other_iphones_installs_nothing(self):
        self.ask(f"/i/{self.token}/udid", answer_of())
        put_build(self.app, ["11111111-1111111111111111"])
        self.assertEqual(self.ask(f"/i/{self.token}/app.ipa")[0], 404)
        self.assertNotIn(b"itms-services", self.ask(f"/i/{self.token}")[2])

    def test_an_answer_in_chunks_is_read(self):
        import http.client

        body = answer_of()
        conn = http.client.HTTPConnection(self.public.split("//")[1])
        conn.putrequest("POST", f"/i/{self.token}/udid", skip_host=True)
        conn.putheader("Host", "door.example")
        conn.putheader("Transfer-Encoding", "chunked")
        conn.endheaders()
        for part in (body[:40], body[40:]):
            conn.send(f"{len(part):x}\r\n".encode() + part + b"\r\n")
        conn.send(b"0\r\n\r\n")
        self.assertEqual(conn.getresponse().status, 301)
        self.assertEqual(portkey.alive(self.token)["device"]["udid"], UDID)

    def test_a_bad_answer_is_refused(self):
        self.assertEqual(self.ask(f"/i/{self.token}/udid", b"nope")[0], 400)
        self.assertIsNone(portkey.alive(self.token)["device"])

    def test_an_update_link_installs_the_newest_build_until_the_next(self):
        put_build(self.app, [UDID], version="5")
        token = invites.update_token(invites.build())
        manifest = plistlib.loads(self.ask(f"/u/{token}/manifest.plist")[2])
        self.assertEqual(manifest["items"][0]["assets"][0]["url"], f"https://door.example/u/{token}/app.ipa")
        self.assertEqual(manifest["items"][0]["metadata"]["bundle-version"], "5")
        self.assertEqual(self.ask(f"/u/{token}/app.ipa")[:3:2], (200, b"PK\x03\x04 an ipa"))
        self.assertEqual(self.ask(f"/u/{'0' * 32}/app.ipa")[0], 404)
        put_build(self.app, [UDID], version="6")
        self.assertEqual(self.ask(f"/u/{token}/manifest.plist")[0], 404, "an older build's link is gone")
        os.remove(os.path.join(self.app, "app.ipa"))
        self.assertEqual(self.ask(f"/u/{token}/app.ipa")[0], 404)

    def test_dead_or_wrong_links_lead_nowhere(self):
        self.assertEqual(self.ask(f"/i/{'z' * 32}")[0], 404)
        self.assertEqual(self.ask(f"/d/{self.token}")[0], 404)
        self.assertEqual(self.ask(f"/a/{self.token}")[0], 404)
        self.assertEqual(self.ask(f"/i/{self.token}/profile.mobileconfig", b"x")[0], 404)
        portkey.withdraw(self.token)
        self.assertEqual(self.ask(f"/i/{self.token}")[0], 404)


if __name__ == "__main__":
    unittest.main()
