import base64
import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(__file__))
import push  # noqa: E402

TOKEN = "ab" * 32
OTHER = "cd" * 32


class Run:
    """subprocess.run for curl: Apple's answer per token, and what was sent."""

    def __init__(self, answers=None):
        self.answers, self.calls = answers or {}, []

    def __call__(self, cmd, **kwargs):
        self.calls.append(cmd)
        if cmd[0] == "openssl":
            return subprocess.run(cmd, **kwargs)
        token = cmd[-1].rsplit("/", 1)[1]
        status, reason = self.answers.get(token, (200, ""))
        body = json.dumps({"reason": reason}) if reason else ""
        return subprocess.CompletedProcess(cmd, 0, stdout=f"{body}\n{status}")


def p256_key(folder):
    path = os.path.join(folder, "key.p8")
    subprocess.run(["openssl", "genpkey", "-algorithm", "EC", "-pkeyopt", "ec_paramgen_curve:P-256", "-out", path], check=True)
    with open(path, "rb") as f:
        return path, f.read()


class Tokens(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = folder.name
        self.path = os.path.join(self.folder, "push.json")
        self.admins = os.path.join(self.folder, "admins.json")

    def test_a_node_keeps_its_newest_tokens(self):
        for n, token in enumerate(["01" * 32, "02" * 32, "03" * 32, "04" * 32, "02" * 32]):
            push.subscribe("87597c5d08", token, "production", self.path, now=n)
        kept = push.load(self.path)["87597c5d08"]
        self.assertEqual([t["token"] for t in kept], ["02" * 32, "04" * 32, "03" * 32])

    def test_bad_tokens_and_environments_are_refused(self):
        for token, env in (("nope", "production"), (TOKEN, "staging"), (None, "sandbox")):
            with self.assertRaises(ValueError):
                push.subscribe("n", token, env, self.path)

    def test_the_admins_or_everyone(self):
        push.subscribe("admin00001", TOKEN, "production", self.path)
        push.subscribe("member0001", OTHER, "sandbox", self.path)
        self.assertEqual(len(push.audience("admins", self.path, self.admins)), 2, "no admin file: everyone")
        with open(self.admins, "w") as f:
            json.dump(["admin00001", 3], f)
        self.assertEqual(push.audience("admins", self.path, self.admins), [("admin00001", TOKEN, "production")])
        self.assertEqual(len(push.audience("all", self.path, self.admins)), 2)
        self.assertEqual(push.audience("admins", self.path, self.admins, {"member0001"}), [("member0001", OTHER, "sandbox")])

    def test_drop_forgets_a_node(self):
        topics = os.path.join(self.folder, "topics.json")
        push.subscribe("n", TOKEN, "production", self.path)
        push.follow("n", "ohara", True, topics)
        push.drop("n", self.path, topics)
        push.drop("gone", self.path)
        self.assertEqual(push.load(self.path), {})
        self.assertEqual(push.topics(topics), {})

    def test_a_topic_goes_to_its_followers_only(self):
        topics = os.path.join(self.folder, "topics.json")
        push.subscribe("admin00001", TOKEN, "production", self.path)
        push.subscribe("member0001", OTHER, "sandbox", self.path)
        self.assertEqual(push.audience("onepiece", self.path, self.admins, topics_path=topics), [], "nobody follows it yet")
        push.follow("member0001", "onepiece", True, topics)
        push.follow("member0001", "ohara", True, topics)
        push.follow("member0001", "ohara", True, topics)
        self.assertEqual(push.topics(topics), {"member0001": ["onepiece", "ohara"]})
        self.assertEqual(push.audience("onepiece", self.path, self.admins, topics_path=topics), [("member0001", OTHER, "sandbox")])
        push.follow("member0001", "onepiece", False, topics)
        push.follow("member0001", "ohara", False, topics)
        self.assertEqual(push.topics(topics), {})
        with open(topics, "w") as f:
            json.dump({"x": "notalist", "y": ["ohara", 3]}, f)
        self.assertEqual(push.topics(topics), {"y": ["ohara"]})

    def test_broken_files_are_empty(self):
        for text in ("{", "[1]"):
            with open(self.path, "w") as f:
                f.write(text)
            self.assertEqual(push.load(self.path), {})
        with open(self.admins, "w") as f:
            f.write('{"a": 1}')
        self.assertEqual(push.admins(self.admins), [])
        self.assertEqual(push.admins(os.path.join(self.folder, "none")), [])


class Signature(unittest.TestCase):
    def test_the_bearer_is_an_es256_token_openssl_verifies(self):
        with tempfile.TemporaryDirectory() as folder:
            path, key = p256_key(folder)
            token = push.bearer(key, "KEY123", "TEAM45", now=1000)
            head, claims, signature = token.split(".")
            pad = lambda s: s + "=" * (-len(s) % 4)
            self.assertEqual(json.loads(base64.urlsafe_b64decode(pad(head))), {"alg": "ES256", "kid": "KEY123"})
            self.assertEqual(json.loads(base64.urlsafe_b64decode(pad(claims))), {"iss": "TEAM45", "iat": 1000})
            raw = base64.urlsafe_b64decode(pad(signature))
            self.assertEqual(len(raw), 64)
            # back to DER, checked by openssl with the public half
            ints = [int.from_bytes(raw[:32], "big"), int.from_bytes(raw[32:], "big")]
            der_ints = b""
            for n in ints:
                b = n.to_bytes((n.bit_length() + 8) // 8, "big")
                der_ints += bytes([2, len(b)]) + b
            sig = os.path.join(folder, "sig")
            with open(sig, "wb") as f:
                f.write(bytes([0x30, len(der_ints)]) + der_ints)
            pub = os.path.join(folder, "pub.pem")
            subprocess.run(["openssl", "pkey", "-in", path, "-pubout", "-out", pub], check=True)
            checked = subprocess.run(["openssl", "dgst", "-sha256", "-verify", pub, "-signature", sig],
                                     input=f"{head}.{claims}".encode(), capture_output=True)
            self.assertEqual(checked.returncode, 0, checked.stdout + checked.stderr)

    def test_long_der_signatures_are_read(self):
        r, s = b"\x00" + b"\x81" * 32, b"\x7f" * 32
        der = bytes([0x30, 0x81, 2 + len(r) + 2 + len(s), 2, len(r)]) + r + bytes([2, len(s)]) + s
        self.assertEqual(push.raw_signature(der), b"\x81" * 32 + b"\x7f" * 32)


class Notify(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = os.path.join(folder.name, "push.json")
        _, key = p256_key(folder.name)
        self.env = {"APNS_KEY_P8_BASE64": base64.b64encode(key).decode(), "APNS_KEY_ID": "K", "APNS_TEAM_ID": "T",
                    "PUSH_FILE": self.path, "ADMINS_FILE": os.path.join(folder.name, "admins.json")}
        push.subscribe("phone00001", TOKEN, "production", self.path)
        push.subscribe("phone00002", OTHER, "sandbox", self.path)

    def test_each_phone_gets_it_from_its_apns(self):
        run = Run()
        self.assertEqual(push.notify("Gil attend l'app", "Envoie-la", "all", self.env, run), 2)
        curls = [c for c in run.calls if c[0] == "curl"]
        self.assertEqual(sorted(c[-1] for c in curls), [f"https://api.push.apple.com/3/device/{TOKEN}",
                                                         f"https://api.sandbox.push.apple.com/3/device/{OTHER}"])
        sent = curls[0]
        self.assertIn("apns-topic: com.l0rdd.mediaserver", sent)
        self.assertIn("--http2", sent)
        self.assertTrue(any(h.startswith("authorization: bearer ey") for h in sent))
        self.assertEqual(json.loads(sent[sent.index("-d") + 1]),
                         {"aps": {"alert": {"title": "Gil attend l'app", "body": "Envoie-la"}, "sound": "default"}})

    def test_tokens_apple_says_are_gone_are_forgotten(self):
        run = Run({TOKEN: (410, "Unregistered"), OTHER: (400, "BadDeviceToken")})
        self.assertEqual(push.notify("t", "b", "all", self.env, run), 0)
        self.assertEqual(push.load(self.path), {})

    def test_other_failures_keep_the_token(self):
        run = Run({TOKEN: (500, ""), OTHER: (0, "")})
        self.assertEqual(push.notify("t", "b", "all", self.env, run), 0)
        self.assertEqual(len(push.load(self.path)), 2)

    def test_a_token_among_others_is_forgotten_alone(self):
        push.subscribe("phone00001", "ef" * 32, "production", self.path)
        push.notify("t", "b", "all", self.env, Run({TOKEN: (410, "")}))
        self.assertEqual([t["token"] for t in push.load(self.path)["phone00001"]], ["ef" * 32])

    def test_nothing_without_a_key_or_a_phone(self):
        run = Run()
        self.assertEqual(push.notify("t", "b", "all", dict(self.env, APNS_KEY_P8_BASE64=""), run), 0)
        self.assertEqual(push.notify("t", "b", "all", dict(self.env, PUSH_FILE=self.path + ".none"), run), 0)
        self.assertEqual(run.calls, [])

    def test_unreadable_answers(self):
        bad = lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0, stdout="not json\n200")
        self.assertEqual(push.deliver(TOKEN, "production", "a", "t", {}, bad), (200, ""))
        empty = lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0, stdout="")
        self.assertEqual(push.deliver(TOKEN, "production", "a", "t", {}, empty), (0, ""))

    def test_the_command(self):
        with mock.patch.object(push, "notify", return_value=1) as notify:
            self.assertEqual(push.main(["--all", "T", "B"], self.env), 0)
            notify.assert_called_with("T", "B", "all", self.env)
            self.assertEqual(push.main(["T", "B"], self.env), 0)
            notify.assert_called_with("T", "B", "admins", self.env)
            self.assertEqual(push.main(["--topic", "onepiece", "T", "B"], self.env), 0)
            notify.assert_called_with("T", "B", "onepiece", self.env)
        with mock.patch("sys.stderr"):
            self.assertEqual(push.main(["T"]), 2)


if __name__ == "__main__":
    unittest.main()
