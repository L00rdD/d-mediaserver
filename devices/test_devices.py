import io
import json
import os
import sys
import tempfile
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
    def setUp(self):
        self.central = FakeCentral([
            member(PI, "dpi", ip="172.28.165.96"),
            member("a5d5c7f244", "Mac", ip="172.28.115.163"),
            member("4c5cd4244b", authorized=False, seen=0),
            member("2e11346321", "iPhone", ip="172.28.150.190", description="d-mediaserver-mobile/0.1.0"),
        ])
        self.state = tempfile.mkdtemp()
        patches = [
            mock.patch.object(devices, "central", self.central),
            mock.patch.object(devices, "NETWORK", NETWORK),
            mock.patch.object(devices, "TOKEN", "secret"),
            mock.patch.object(devices, "SELF", PI),
            mock.patch.object(devices, "STATE", os.path.join(self.state, "devices.json")),
            mock.patch.object(devices, "door", lambda *a, **k: "https://door.example"),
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
            "app": "d-mediaserver-mobile/0.1.0", "lastSeen": 1798020000, "self": True, "server": False,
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
            ("a5d5c7f244", {"config": {"authorized": False}}),
        ])

    def test_the_server_cannot_be_forgotten(self):
        with self.assertRaises(devices.Refused) as refused:
            devices.forget({"node": PI})
        self.assertEqual(refused.exception.status, 400)

    def test_nodes_are_ten_hex_digits_of_a_member(self):
        for node, status in [("nope", 400), (12, 400), (None, 400), ("ffffffffff", 404)]:
            with self.assertRaises(devices.Refused) as refused:
                devices.authorize({"node": node})
            self.assertEqual(refused.exception.status, status, node)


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


class Arrivals(Setup):
    """Someone far away: a link, a request from the app, a code by mail, the node let in."""

    WAITING = "4c5cd4244b"

    def setUp(self):
        super().setUp()
        self.mails = []
        for name, value in (("SMTP_USER", "me@gmail.com"), ("SMTP_PASSWORD", "app-password")):
            p = mock.patch.object(devices, name, value)
            p.start()
            self.addCleanup(p.stop)
        self.token = devices.invite(now=1000)["url"].rsplit("/", 1)[1]

    def mailer(self, to, code):
        self.mails.append((to, code))

    def request(self, node=WAITING, **body):
        devices.ask(self.token, {"node": node, "name": "Pixel de Léa", "email": "lea@example.org", **body}, now=1100)

    def code(self):
        devices.send_code({"node": self.WAITING}, now=1200, mailer=self.mailer)
        return self.mails[-1][1]

    def refused(self, status, act):
        with self.assertRaises(devices.Refused) as refused:
            act()
        self.assertEqual(refused.exception.status, status)

    def test_the_whole_way_in(self):
        self.request()
        self.assertEqual(devices.where(self.token, self.WAITING, now=1150), {"state": "waiting"})
        code = self.code()
        self.assertEqual(self.mails, [("lea@example.org", code)])
        self.assertRegex(code, r"^\d{6}$")
        self.assertEqual(devices.where(self.token, self.WAITING, now=1250), {"state": "sent"})
        devices.verify(self.token, {"node": self.WAITING, "code": code}, now=1300)
        self.assertEqual(self.central.changes[-1], (self.WAITING, {"name": "Pixel de Léa", "config": {"authorized": True}}))
        self.refused(404, lambda: devices.where(self.token, self.WAITING, now=1400))

    def test_the_card_sees_the_link_and_the_request(self):
        part = devices.arrivals(now=1100)
        self.assertTrue(part["mail"])
        self.assertEqual(part["links"], [{"url": f"https://door.example/j/{self.token}", "expires": 1000 + 24 * 3600}])
        self.request()
        self.code()
        self.assertEqual(devices.arrivals(now=1300)["requests"], [
            {"node": self.WAITING, "name": "Pixel de Léa", "email": "lea@example.org", "created": 1100, "sent": True}])
        self.assertIn("requests", devices.status(""))

    def test_a_request_needs_a_live_link_a_waiting_node_a_name_and_a_mail(self):
        self.refused(400, lambda: self.request(email="nope"))
        self.refused(400, lambda: self.request(name=" "))
        self.refused(400, lambda: self.request(node="xyz"))
        self.refused(409, lambda: self.request(node="a5d5c7f244"))  # already in
        self.refused(409, lambda: self.request(node="ffffffffff"))  # not on the network
        with self.assertRaises(devices.Refused):
            devices.ask("b" * 32, {"node": self.WAITING, "name": "x", "email": "a@b.c"}, now=1100)

    def test_one_link_is_for_one_person(self):
        self.central.members["5555555555"] = member("5555555555", authorized=False)
        self.request()
        self.request()  # the same node asking again is fine
        self.refused(409, lambda: self.request(node="5555555555"))

    def test_a_wrong_code_counts_and_too_many_stop(self):
        self.request()
        code = self.code()
        wrong = "000000" if code != "000000" else "111111"
        for left in range(devices.TRIES - 1, -1, -1):
            with self.assertRaises(devices.Refused) as refused:
                devices.verify(self.token, {"node": self.WAITING, "code": wrong}, now=1300)
            self.assertEqual(refused.exception.status, 403)
            self.assertIn(f"{left} tries left", str(refused.exception))
        self.refused(429, lambda: devices.verify(self.token, {"node": self.WAITING, "code": code}, now=1300))
        self.code()  # a new code starts the count again

    def test_a_code_expires_and_none_is_no_code(self):
        self.request()
        self.refused(410, lambda: devices.verify(self.token, {"node": self.WAITING, "code": "123456"}, now=1150))
        code = self.code()
        self.refused(410, lambda: devices.verify(self.token, {"node": self.WAITING, "code": code}, now=1200 + 16 * 60))

    def test_no_code_without_a_request_or_a_mail_account(self):
        self.refused(404, lambda: devices.send_code({"node": self.WAITING}, now=1200, mailer=self.mailer))
        with mock.patch.object(devices, "SMTP_PASSWORD", ""):
            self.refused(503, lambda: devices.send_code({"node": self.WAITING}, now=1200, mailer=self.mailer))

    def test_an_expired_link_is_gone_with_its_request(self):
        self.request()
        later = 1000 + 25 * 3600
        self.assertEqual(devices.arrivals(now=later), {"mail": True, "links": [], "requests": []})
        self.refused(404, lambda: devices.where(self.token, self.WAITING, now=later))

    def test_the_page_opens_the_app_set_up(self):
        page = devices.arrival_page(self.token, "https://door.example")
        self.assertIn("dmediaserver://join?", page)
        self.assertIn(f"link={self.token}", page)
        self.assertIn(f"network={NETWORK}", page)
        self.assertIn("server=http%3A%2F%2F172.28.165.96%2F", page)
        self.assertIn("door=https%3A%2F%2Fdoor.example", page)

    def test_the_mail_goes_through_starttls_with_the_account(self):
        calls = []

        class Smtp:
            def __init__(self, host, port, timeout):
                calls.append(("open", host, port))

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def starttls(self):
                calls.append(("starttls",))

            def login(self, user, password):
                calls.append(("login", user, password))

            def send_message(self, message):
                calls.append(("send", message["To"], message["Subject"], "123456" in message.get_content()))

        with mock.patch.object(devices, "SMTP_FROM", "me@gmail.com"):
            devices.send_mail("lea@example.org", "123456", sender=Smtp)
        self.assertEqual(calls, [("open", "smtp.gmail.com", 587), ("starttls",), ("login", "me@gmail.com", "app-password"),
                                 ("send", "lea@example.org", "Ton code pour rejoindre le serveur : 123456", True)])


class Door(unittest.TestCase):
    def test_the_tunnel_gives_its_hostname_or_nothing(self):
        class Answer(io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        self.assertEqual(devices.door(opener=lambda url, timeout: Answer(b'{"hostname": "x.trycloudflare.com"}')),
                         "https://x.trycloudflare.com")
        self.assertEqual(devices.door(opener=lambda url, timeout: Answer(b'{"hostname": ""}')), "")

        def down(url, timeout):
            raise OSError("no tunnel")

        self.assertEqual(devices.door(opener=down), "")


class ArrivalHttp(Arrivals):
    """The arrival routes as the door passes them on."""

    def setUp(self):
        super().setUp()
        clock = mock.patch.object(devices.time, "time", return_value=1150.0)  # the links' time
        clock.start()
        self.addCleanup(clock.stop)
        self.server = devices.serve(port=0)
        self.addCleanup(self.server.shutdown)
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"

    def http(self, path, body=None):
        data = None if body is None else json.dumps(body).encode()
        request = urllib.request.Request(self.base + path, data=data, method="GET" if data is None else "POST")
        try:
            with urllib.request.urlopen(request) as answer:
                return answer.status, answer.read().decode()
        except urllib.error.HTTPError as error:
            return error.code, error.read().decode()

    def test_page_request_status_verify(self):
        code, page = self.http(f"/devices/join/{self.token}")
        self.assertEqual(code, 200)
        self.assertIn("Ouvrir dans l'app", page)
        self.assertEqual(self.http(f"/devices/join/{self.token}/request",
                                   {"node": self.WAITING, "name": "Léa", "email": "lea@example.org"})[0], 204)
        self.assertEqual(json.loads(self.http(f"/devices/join/{self.token}/status?node={self.WAITING}")[1]), {"state": "waiting"})
        self.assertEqual(self.http(f"/devices/join/{self.token}/verify", {"node": self.WAITING, "code": "1"})[0], 410)
        self.assertEqual(self.http(f"/devices/join/{self.token}/nope")[0], 404)
        self.assertEqual(self.http("/devices/join/short")[0], 404)

    def test_the_card_invites_and_sends_the_code(self):
        code, made = self.http("/devices/api/invite", {})
        self.assertEqual(code, 200)
        self.assertTrue(json.loads(made)["url"].startswith("https://door.example/j/"))
        self.request()
        with mock.patch.object(devices, "send_mail", self.mailer):
            self.assertEqual(self.http("/devices/api/send-code", {"node": self.WAITING})[0], 204)
        self.assertEqual(len(self.mails), 1)

    def test_a_mail_that_fails_is_a_502(self):
        self.request()

        def broken(to, code):
            raise devices.smtplib.SMTPAuthenticationError(535, b"bad password")

        with mock.patch.object(devices, "send_mail", broken):
            code, answer = self.http("/devices/api/send-code", {"node": self.WAITING})
        self.assertEqual(code, 502)
        self.assertIn("mail", answer)

    def test_a_page_for_a_dead_link_is_a_404(self):
        self.assertEqual(self.http(f"/devices/join/{'c' * 32}")[0], 404)


class Contract(unittest.TestCase):
    """The service keeps to contracts/mobile.json"""

    def setUp(self):
        with open(os.path.join(os.path.dirname(__file__), "..", "contracts", "mobile.json")) as f:
            self.contract = json.load(f)

    def test_every_route_of_the_contract_is_served(self):
        routes = self.contract["devices"]["routes"]
        served = {"GET /devices/api/status.json", "POST /devices/api/me", "POST /devices/api/invite"} | {
            f"POST {p}" for p in devices.ACTIONS}
        self.assertEqual(set(routes), served)

    def test_a_device_has_the_fields_of_the_contract(self):
        fields = set(self.contract["devices"]["routes"]["GET /devices/api/status.json"]["answer"]["devices"][0])
        self.assertEqual(set(devices.device(member("2e11346321"), "", "")), fields)

    def test_the_app_is_recognised_by_its_user_agent(self):
        self.assertEqual(devices.APP_PREFIX, self.contract["userAgent"]["prefix"])


if __name__ == "__main__":
    unittest.main()
