import io
import json
import os
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from unittest import mock

sys.path.insert(0, os.path.dirname(__file__))
import devices  # noqa: E402

NETWORK = "233ccaac27a3aff2"
PI = "1eb1b19046"


def member(node, name="", authorized=True, ip=None, description="", seen=1798020000000):
    return {
        "nodeId": node,
        "name": name,
        "description": description,
        "lastSeen": seen,
        "config": {"authorized": authorized, "ipAssignments": [ip] if ip else []},
    }


class FakeCentral:
    """ZeroTier Central's member API, in memory: what was changed, and the list."""

    def __init__(self, members):
        self.members = {m["nodeId"]: m for m in members}
        self.changes = []
        self.down = False

    def __call__(self, path, body=None):
        if self.down:
            raise urllib.error.URLError("unreachable")
        if path == f"/network/{NETWORK}/member":
            return list(self.members.values())
        node = path.rsplit("/", 1)[1]
        self.changes.append((node, body))
        m = self.members[node]
        for key, value in body.items():
            if key == "config":
                m["config"].update(value)
            else:
                m[key] = value
        return m


class Setup(unittest.TestCase):
    def tmp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        return folder.name

    def setUp(self):
        self.central = FakeCentral([
            member(PI, "dpi", ip="172.28.165.96"),
            member("a5d5c7f244", "Mac", ip="172.28.115.163"),
            member("4c5cd4244b", authorized=False, seen=0),
            member("2e11346321", "iPhone", ip="172.28.150.190", description="d-mediaserver-mobile/0.1.0"),
        ])
        patches = [
            mock.patch.object(devices, "central", self.central),
            mock.patch.object(devices, "NETWORK", NETWORK),
            mock.patch.object(devices, "TOKEN", "secret"),
            mock.patch.object(devices, "SELF", PI),
            mock.patch.object(devices, "ADMINS_FILE", os.path.join(self.tmp(), "state", "admins.json")),
            mock.patch.object(devices, "VIEWS_FILE", os.path.join(self.tmp(), "state", "views.json")),
            mock.patch.object(devices, "PUSH_FILE", os.path.join(self.tmp(), "push.json")),
            mock.patch.object(devices, "TOPICS_FILE", os.path.join(self.tmp(), "topics.json")),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        devices.forget_cache()


class Status(Setup):
    def test_waiting_devices_first_then_the_server_then_by_name(self):
        listed = devices.status("172.28.150.190")["devices"]
        self.assertEqual([d["node"] for d in listed], ["4c5cd4244b", PI, "2e11346321", "a5d5c7f244"])

    def test_a_device_as_the_contract_has_it(self):
        listed = {d["node"]: d for d in devices.status("172.28.150.190")["devices"]}
        self.assertEqual(listed["2e11346321"], {
            "node": "2e11346321", "name": "iPhone", "authorized": True, "ip": "172.28.150.190",
            "app": "d-mediaserver-mobile/0.1.0", "lastSeen": 1798020000, "self": True, "server": False, "admin": False,
        })
        self.assertEqual(listed["4c5cd4244b"]["ip"], "")
        self.assertEqual(listed["4c5cd4244b"]["lastSeen"], 0)
        self.assertTrue(listed[PI]["server"])
        self.assertFalse(listed[PI]["self"])

    def test_a_description_that_is_not_the_app_is_no_app(self):
        self.central.members[PI]["description"] = "the Pi"
        listed = {d["node"]: d for d in devices.status("")["devices"]}
        self.assertEqual(listed[PI]["app"], "")

    def test_the_list_is_kept_a_moment(self):
        clock = iter([100.0, 100.0, 105.0, 200.0, 200.0])
        devices.forget_cache()
        with mock.patch.object(devices, "central", wraps=self.central) as spy:
            for _ in range(3):
                devices.members(now=lambda: next(clock))
        self.assertEqual(spy.call_count, 2)


class Actions(Setup):
    def test_the_app_names_its_own_device(self):
        devices.announce("172.28.150.190", {"name": " iPhone de David ", "app": "d-mediaserver-mobile/0.2.0"})
        self.assertEqual(self.central.changes, [("2e11346321", {"name": "iPhone de David", "description": "d-mediaserver-mobile/0.2.0"})])

    def test_an_unknown_address_or_no_name_is_refused(self):
        with self.assertRaises(devices.Refused) as refused:
            devices.announce("10.0.0.9", {"name": "x"})
        self.assertEqual(refused.exception.status, 404)
        with self.assertRaises(devices.Refused) as refused:
            devices.announce("172.28.150.190", {"name": "  "})
        self.assertEqual(refused.exception.status, 400)

    def test_authorize_rename_forget(self):
        devices.authorize({"node": "4c5cd4244b"})
        devices.rename({"node": "4c5cd4244b", "name": "Pixel"})
        devices.forget({"node": "a5d5c7f244"})
        self.assertEqual(self.central.changes, [
            ("4c5cd4244b", {"config": {"authorized": True}}),
            ("4c5cd4244b", {"name": "Pixel"}),
            ("a5d5c7f244", {"hidden": True, "config": {"authorized": False}}),
        ])

    def test_a_removed_device_does_not_come_back_as_waiting(self):
        devices.forget({"node": "a5d5c7f244"})
        self.central.members["a5d5c7f244"]["config"]["authorized"] = False  # still asking to join
        devices.forget_cache()
        self.assertNotIn("a5d5c7f244", [d["node"] for d in devices.status("")["devices"]])

    def test_the_server_cannot_be_forgotten(self):
        with self.assertRaises(devices.Refused) as refused:
            devices.forget({"node": PI})
        self.assertEqual(refused.exception.status, 400)

    def test_nodes_are_ten_hex_digits_of_a_member(self):
        for node, status in [("nope", 400), (12, 400), (None, 400), ("ffffffffff", 404)]:
            with self.assertRaises(devices.Refused) as refused:
                devices.authorize({"node": node})
            self.assertEqual(refused.exception.status, status, node)


class Admins(Setup):
    """With DEVICES_ADMINS, only those devices let in, rename and remove."""

    def setUp(self):
        super().setUp()
        p = mock.patch.object(devices, "ADMINS", {"a5d5c7f244"})
        p.start()
        self.addCleanup(p.stop)

    def test_an_admin_is_known_by_its_address(self):
        self.assertTrue(devices.admin("172.28.115.163"))
        self.assertFalse(devices.admin("172.28.150.190"), "a member, not an admin")
        self.assertFalse(devices.admin("192.168.1.20"), "the home network: unknown")
        self.assertTrue(devices.status("172.28.115.163")["admin"])
        self.assertFalse(devices.status("172.28.150.190")["admin"])

    def test_an_admin_taken_off_is_no_admin(self):
        self.central.members["a5d5c7f244"]["config"]["authorized"] = False
        self.assertFalse(devices.admin("172.28.115.163"))

    def test_without_a_list_any_device_may(self):
        with mock.patch.object(devices, "ADMINS", set()):
            self.assertTrue(devices.admin("192.168.1.20"))

    def test_the_list_the_card_changed_replaces_the_first_one(self):
        devices.save_admins({"2e11346321"})
        self.assertEqual(devices.admins(), {"2e11346321"})
        self.assertTrue(devices.admin("172.28.150.190"))
        self.assertFalse(devices.admin("172.28.115.163"))
        listed = {d["node"]: d["admin"] for d in devices.status("172.28.150.190")["devices"]}
        self.assertEqual((listed["2e11346321"], listed["a5d5c7f244"]), (True, False))

    def test_a_broken_file_falls_back_on_the_first_list(self):
        os.makedirs(os.path.dirname(devices.ADMINS_FILE), exist_ok=True)
        for broken in ("{", '{"a": 1}'):
            with open(devices.ADMINS_FILE, "w") as f:
                f.write(broken)
            self.assertEqual(devices.admins(), {"a5d5c7f244"})
        with open(devices.ADMINS_FILE, "w") as f:
            f.write('["2e11346321", "nope", 3]')
        self.assertEqual(devices.admins(), {"2e11346321"})


class AdminHttp(Admins):
    def setUp(self):
        super().setUp()
        self.server = devices.serve(port=0)
        self.addCleanup(self.server.shutdown)
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"

    def post(self, path, body, forwarded):
        request = urllib.request.Request(self.base + path, data=json.dumps(body).encode(), method="POST",
                                         headers={"X-Forwarded-For": forwarded})
        try:
            with urllib.request.urlopen(request) as answer:
                return answer.status
        except urllib.error.HTTPError as error:
            return error.code

    def test_only_an_admin_acts_and_every_member_names_itself(self):
        self.assertEqual(self.post("/devices/api/authorize", {"node": "4c5cd4244b"}, "172.28.150.190"), 403)
        self.assertEqual(self.post("/devices/api/forget", {"node": "2e11346321"}, "192.168.1.20"), 403)
        self.assertEqual(self.central.changes, [])
        self.assertEqual(self.post("/devices/api/authorize", {"node": "4c5cd4244b"}, "172.28.115.163"), 204)
        self.assertEqual(self.post("/devices/api/me", {"name": "iPhone", "app": "x"}, "172.28.150.190"), 204)

    def test_an_admin_makes_and_drops_admins_but_not_itself(self):
        mac, phone = "172.28.115.163", "172.28.150.190"
        self.assertEqual(self.post("/devices/api/admin", {"node": "2e11346321", "admin": True}, phone), 403)
        self.assertEqual(self.post("/devices/api/admin", {"node": "2e11346321", "admin": True}, mac), 204)
        self.assertEqual(devices.admins(), {"a5d5c7f244", "2e11346321"})
        self.assertEqual(self.post("/devices/api/admin", {"node": "a5d5c7f244", "admin": False}, mac), 400, "not itself")
        self.assertEqual(self.post("/devices/api/admin", {"node": "a5d5c7f244", "admin": False}, phone), 204)
        self.assertEqual(devices.admins(), {"2e11346321"})

    def test_a_waiting_device_or_a_bad_body_is_no_admin(self):
        mac = "172.28.115.163"
        self.assertEqual(self.post("/devices/api/admin", {"node": "4c5cd4244b", "admin": True}, mac), 400)
        self.assertEqual(self.post("/devices/api/admin", {"node": "2e11346321", "admin": "yes"}, mac), 400)
        self.assertEqual(self.post("/devices/api/admin", {"node": "zz", "admin": True}, mac), 400)
        self.assertEqual(devices.admins(), {"a5d5c7f244"})

    def test_a_removed_device_is_no_longer_an_admin(self):
        devices.save_admins({"a5d5c7f244", "2e11346321"})
        self.assertEqual(self.post("/devices/api/forget", {"node": "2e11346321"}, "172.28.115.163"), 204)
        self.assertEqual(devices.admins(), {"a5d5c7f244"})
        self.assertEqual(self.post("/devices/api/forget", {"node": "4c5cd4244b"}, "172.28.115.163"), 204)
        self.assertEqual(devices.admins(), {"a5d5c7f244"})


class Views(Admins):
    """Every app shows to everyone until an admin hides it from the members."""

    def test_by_default_nothing_is_hidden(self):
        self.assertEqual(devices.views(), {"member": [], "devices": {}})
        member = devices.status("172.28.150.190")
        self.assertEqual((member["role"], member["hidden"]), ("member", []))
        self.assertNotIn("views", member, "a member is not told what the others see")

    def test_an_admin_sees_everything_and_the_members_what_is_left(self):
        devices.save_views({"member": ["radarr", "prowlarr"]})
        admin = devices.status("172.28.115.163")
        self.assertEqual((admin["role"], admin["hidden"]), ("admin", []))
        self.assertEqual(admin["views"], {"member": ["prowlarr", "radarr"], "devices": {}})
        self.assertEqual(devices.status("192.168.1.20")["hidden"], ["prowlarr", "radarr"], "the home network is a member")

    def test_a_broken_file_hides_nothing(self):
        os.makedirs(os.path.dirname(devices.VIEWS_FILE), exist_ok=True)
        for broken in ("{", "[1]", '{"member": "radarr"}'):
            with open(devices.VIEWS_FILE, "w") as f:
                f.write(broken)
            self.assertEqual(devices.views(), {"member": [], "devices": {}}, broken)
        with open(devices.VIEWS_FILE, "w") as f:
            f.write('{"member": ["radarr", "Bad App", 3], "guest": ["x"], '
                    '"devices": {"2e11346321": ["kirby", 4], "nope": ["x"], "4c5cd4244b": "kirby", "a5d5c7f244": []}}')
        self.assertEqual(devices.views(), {"member": ["radarr"], "devices": {"2e11346321": ["kirby"]}})
        with open(devices.VIEWS_FILE, "w") as f:
            f.write('{"devices": [1]}')
        self.assertEqual(devices.views(), {"member": [], "devices": {}})

    def test_a_device_does_not_show_its_role_s_apps_nor_its_own(self):
        devices.save_views({"member": ["radarr"], "devices": {"2e11346321": ["kirby", "radarr"], "4c5cd4244b": ["ohara"]}})
        self.assertEqual(devices.status("172.28.150.190")["hidden"], ["kirby", "radarr"])
        self.assertEqual(devices.status("192.168.1.20")["hidden"], ["radarr"], "no device: only the role")
        self.assertEqual(devices.status("172.28.115.163")["hidden"], [], "an admin sees everything")


class ViewsHttp(AdminHttp):
    def test_an_admin_hides_and_shows_an_app_to_the_members(self):
        mac, phone = "172.28.115.163", "172.28.150.190"
        hide = {"app": "radarr", "role": "member", "shown": False}
        self.assertEqual(self.post("/devices/api/views", hide, phone), 403)
        self.assertEqual(devices.views(), {"member": [], "devices": {}})
        self.assertEqual(self.post("/devices/api/views", hide, mac), 204)
        self.assertEqual(self.post("/devices/api/views", hide, mac), 204, "twice is once")
        self.assertEqual(devices.views(), {"member": ["radarr"], "devices": {}})
        self.assertEqual(self.post("/devices/api/views", {**hide, "shown": True}, mac), 204)
        self.assertEqual(devices.views(), {"member": [], "devices": {}})

    def test_an_admin_hides_an_app_from_one_device(self):
        mac = "172.28.115.163"
        hide = {"app": "kirby", "node": "2e11346321", "shown": False}
        self.assertEqual(self.post("/devices/api/views", hide, "172.28.150.190"), 403)
        self.assertEqual(self.post("/devices/api/views", hide, mac), 204)
        self.assertEqual(self.post("/devices/api/views", {**hide, "app": "ohara"}, mac), 204)
        self.assertEqual(devices.views()["devices"], {"2e11346321": ["kirby", "ohara"]})
        self.assertEqual(devices.status("172.28.150.190")["hidden"], ["kirby", "ohara"])
        self.assertEqual(self.post("/devices/api/views", {**hide, "shown": True}, mac), 204)
        self.assertEqual(self.post("/devices/api/views", {**hide, "app": "ohara", "shown": True}, mac), 204)
        self.assertEqual(devices.views()["devices"], {}, "nothing left hidden: the device is dropped")
        self.assertEqual(self.post("/devices/api/views", {**hide, "node": "zz"}, mac), 400)
        self.assertEqual(self.post("/devices/api/views", {**hide, "node": "0000000000"}, mac), 404)

    def test_a_removed_device_takes_its_hidden_apps_with_it(self):
        devices.save_views({"member": [], "devices": {"2e11346321": ["kirby"], "4c5cd4244b": ["ohara"]}})
        self.assertEqual(self.post("/devices/api/forget", {"node": "2e11346321"}, "172.28.115.163"), 204)
        self.assertEqual(devices.views()["devices"], {"4c5cd4244b": ["ohara"]})
        self.assertEqual(self.post("/devices/api/forget", {"node": "a5d5c7f244"}, "172.28.150.190"), 403)

    def test_bad_bodies_change_nothing(self):
        mac = "172.28.115.163"
        for body in ({"app": "Radarr!", "role": "member", "shown": False}, {"app": "radarr", "role": "admin", "shown": False},
                     {"app": "radarr", "role": "member", "shown": "no"}, {"role": "member", "shown": False}):
            self.assertEqual(self.post("/devices/api/views", body, mac), 400, body)
        self.assertEqual(devices.views(), {"member": [], "devices": {}})


class OwnNode(unittest.TestCase):
    def test_read_from_the_identity_when_not_given(self):
        with tempfile.NamedTemporaryFile("w", delete=False) as f:
            f.write("1eb1b19046:0:abcdef")
        self.addCleanup(os.unlink, f.name)
        with mock.patch.object(devices, "SELF", ""):
            self.assertEqual(devices.own_node(f.name), PI)
            self.assertEqual(devices.own_node("/nonexistent"), "")


class Http(Setup):
    def setUp(self):
        super().setUp()
        self.server = devices.serve(port=0)
        self.addCleanup(self.server.shutdown)
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"

    def ask(self, path, body=None, forwarded="172.28.150.190", raw=None):
        data = raw if raw is not None else (None if body is None else json.dumps(body).encode())
        request = urllib.request.Request(self.base + path, data=data, method="GET" if data is None else "POST")
        if forwarded:
            request.add_header("X-Forwarded-For", forwarded)
        try:
            with urllib.request.urlopen(request) as answer:
                text = answer.read()
                return answer.status, json.loads(text) if text else None
        except urllib.error.HTTPError as error:
            return error.code, json.loads(error.read() or b"null")

    def test_status_knows_who_asks(self):
        code, payload = self.ask("/devices/api/status.json")
        self.assertEqual(code, 200)
        self.assertEqual(payload["network"], NETWORK)
        self.assertEqual([d["node"] for d in payload["devices"] if d["self"]], ["2e11346321"])

    def test_me_and_the_actions(self):
        self.assertEqual(self.ask("/devices/api/me", {"name": "Phone", "app": "d-mediaserver-mobile/0.1.0"})[0], 204)
        self.assertEqual(self.ask("/devices/api/authorize", {"node": "4c5cd4244b"})[0], 204)
        self.assertEqual(self.ask("/devices/api/forget", {"node": PI})[0], 400)
        self.assertEqual(self.ask("/devices/api/rename", {"node": "4c5cd4244b"})[0], 400)

    def test_without_forwarding_the_direct_address_counts(self):
        code, payload = self.ask("/devices/api/status.json", forwarded="")
        self.assertEqual(code, 200)
        self.assertFalse(any(d["self"] for d in payload["devices"]))
        self.assertEqual(self.ask("/devices/api/status.json", forwarded="not-an-ip")[0], 200)

    def test_bad_bodies_and_routes(self):
        self.assertEqual(self.ask("/devices/api/authorize", raw=b"{")[0], 400)
        self.assertEqual(self.ask("/devices/api/authorize", raw=b"[1]")[0], 400)
        self.assertEqual(self.ask("/devices/api/nope", {})[0], 404)
        self.assertEqual(self.ask("/devices/nope")[0], 404)

    def test_central_down(self):
        self.central.down = True
        code, payload = self.ask("/devices/api/status.json")
        self.assertEqual(code, 502)
        self.assertIn("ZeroTier Central", payload["error"])

    def test_not_set_up_answers_404_everywhere(self):
        with mock.patch.object(devices, "TOKEN", ""):
            self.assertEqual(self.ask("/devices/api/status.json")[0], 404)
            self.assertEqual(self.ask("/devices/api/me", {"name": "x"})[0], 404)


class Notifications(Http):
    TOKEN = "ab" * 32

    def test_the_app_gives_its_token_under_its_node(self):
        self.assertEqual(self.ask("/devices/api/push", {"token": self.TOKEN, "env": "production"})[0], 204)
        self.assertEqual(devices.push.load(devices.PUSH_FILE)["2e11346321"][0]["token"], self.TOKEN)
        self.assertEqual(self.ask("/devices/api/push", {"token": "x", "env": "production"})[0], 400)
        self.assertEqual(self.ask("/devices/api/push", {"token": self.TOKEN, "env": "production"}, "10.0.0.9")[0], 404)

    def test_a_chunked_body_is_read(self):
        import http.client

        body = json.dumps({"token": self.TOKEN, "env": "sandbox"}).encode()
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_address[1])
        conn.putrequest("POST", "/devices/api/push")
        conn.putheader("X-Forwarded-For", "172.28.150.190")
        conn.putheader("Transfer-Encoding", "chunked")
        conn.endheaders()
        for part in (body[:20], body[20:]):
            conn.send(b"%x\r\n%s\r\n" % (len(part), part))
        conn.send(b"0\r\n\r\n")
        self.assertEqual(conn.getresponse().status, 204)
        conn.close()
        self.assertEqual(devices.push.load(devices.PUSH_FILE)["2e11346321"][0]["env"], "sandbox")

    def test_a_removed_device_gets_no_more_notifications(self):
        self.ask("/devices/api/push", {"token": self.TOKEN, "env": "production"})
        self.ask("/devices/api/topics", {"topic": "ohara", "on": True})
        self.assertEqual(self.ask("/devices/api/forget", {"node": "2e11346321"})[0], 204)
        self.assertEqual(devices.push.load(devices.PUSH_FILE), {})
        self.assertEqual(devices.push.topics(devices.TOPICS_FILE), {})

    def test_a_phone_chooses_the_topics_it_follows(self):
        code, answer = self.ask("/devices/api/topics")
        self.assertEqual(code, 200)
        self.assertEqual(answer, {"push": False, "topics": [
            {"id": "onepiece", "name": "Nouveaux scans de One Piece", "on": False},
            {"id": "ohara", "name": "Nouveaux tomes dans Ohara", "on": False}]})
        self.ask("/devices/api/push", {"token": self.TOKEN, "env": "production"})
        self.assertEqual(self.ask("/devices/api/topics", {"topic": "onepiece", "on": True})[0], 204)
        code, answer = self.ask("/devices/api/topics")
        self.assertTrue(answer["push"])
        self.assertEqual([t["on"] for t in answer["topics"]], [True, False])
        self.assertEqual(self.ask("/devices/api/topics", {"topic": "onepiece", "on": False})[0], 204)
        self.assertEqual(devices.push.topics(devices.TOPICS_FILE), {})
        self.assertEqual(self.ask("/devices/api/topics", {"topic": "nope", "on": True})[0], 400)
        self.assertEqual(self.ask("/devices/api/topics", {"topic": "ohara", "on": "yes"})[0], 400)
        self.assertEqual(self.ask("/devices/api/topics", forwarded="10.0.0.9")[0], 404)

    def test_the_other_services_notify_through_their_own_door(self):
        door = devices.serve(port=0, handler=devices.Notify)
        self.addCleanup(door.shutdown)
        base = f"http://127.0.0.1:{door.server_address[1]}"

        def post(path, body):
            request = urllib.request.Request(base + path, data=json.dumps(body).encode(), method="POST")
            try:
                with urllib.request.urlopen(request) as answer:
                    return answer.status
            except urllib.error.HTTPError as error:
                return error.code

        sent = []
        real = devices.notify
        with mock.patch.object(devices, "notify", lambda body, to=None: real(body, to, send=lambda *a, **k: sent.append((a[:3], k)))):
            self.assertEqual(post("/notify", {"title": "Gil", "body": "attend l'app"}), 202)
            self.assertEqual(post("/notify", {"title": "v2", "body": "b", "to": "all"}), 202)
            self.assertEqual(post("/notify?to=ohara", {"title": "One Piece", "body": "T110"}), 202)
            self.assertEqual(post("/notify", {"title": "x", "body": "b", "to": "nobody"}), 400)
            self.assertEqual(post("/elsewhere", {}), 404)
        for _ in range(50):
            if len(sent) == 3:
                break
            time.sleep(0.01)
        self.assertEqual(sorted(a for a, _ in sent),
                         [("Gil", "attend l'app", "admins"), ("One Piece", "T110", "ohara"), ("v2", "b", "all")])
        self.assertEqual(sent[0][1], {"admin_nodes": devices.admins()})
        try:
            urllib.request.urlopen(base + "/notify")
        except urllib.error.HTTPError as error:
            self.assertEqual(error.code, 404)
        self.assertEqual(self.ask("/notify", {"title": "x", "body": "y"})[0], 404, "not on the public door")


class CentralCalls(unittest.TestCase):
    def test_get_and_post_with_the_token(self):
        seen = []

        class Answer(io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        def opener(request, timeout):
            seen.append((request.get_method(), request.full_url, request.get_header("Authorization"), request.data))
            self.assertEqual(request.get_header("User-agent"), "d-mediaserver-devices")
            return Answer(b'{"ok": true}')

        with mock.patch.object(devices, "TOKEN", "secret"), mock.patch.object(devices, "CENTRAL", "https://central"):
            self.assertEqual(devices.central("/network/x/member", opener=opener), {"ok": True})
            devices.central("/network/x/member/y", {"name": "n"}, opener=opener)
        self.assertEqual(seen[0], ("GET", "https://central/network/x/member", "token secret", None))
        self.assertEqual(seen[1][:3], ("POST", "https://central/network/x/member/y", "token secret"))
        self.assertEqual(json.loads(seen[1][3]), {"name": "n"})


class Contract(unittest.TestCase):
    """The service keeps to contracts/mobile.json"""

    def setUp(self):
        with open(os.path.join(os.path.dirname(__file__), "..", "contracts", "mobile.json")) as f:
            self.contract = json.load(f)

    def test_every_route_of_the_contract_is_served(self):
        routes = self.contract["devices"]["routes"]
        served = {"GET /devices/api/status.json", "POST /devices/api/me", "POST /devices/api/push",
                  "GET /devices/api/topics", "POST /devices/api/topics"} | {
            f"POST {p}" for p in devices.ACTIONS}
        self.assertEqual(set(routes), served)

    def test_a_device_has_the_fields_of_the_contract(self):
        fields = set(self.contract["devices"]["routes"]["GET /devices/api/status.json"]["answer"]["devices"][0])
        self.assertEqual(set(devices.device(member("2e11346321"), "", "")), fields)

    def test_the_status_says_whether_the_asking_device_is_an_admin(self):
        answer = self.contract["devices"]["routes"]["GET /devices/api/status.json"]["answer"]
        self.assertIn("admin", answer)

    def test_the_status_says_the_role_and_the_apps_hidden(self):
        answer = self.contract["devices"]["routes"]["GET /devices/api/status.json"]["answer"]
        for key in ("role", "hidden", "views"):
            self.assertIn(key, answer)

    def test_the_app_is_recognised_by_its_user_agent(self):
        self.assertEqual(devices.APP_PREFIX, self.contract["userAgent"]["prefix"])


if __name__ == "__main__":
    unittest.main()
