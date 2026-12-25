"""push: notifications to the d-mediaserver-mobile app's iPhones, through Apple's push service
(APNs). The app sends its device token to the devices service (POST /devices/api/push), which
keeps it here by the phone's ZeroTier node; a notification goes to the admin devices (the
nodes of the devices service's admins file; all devices when it names none) or to all.

Used by the devices service (its internal /notify door, for Portkey) and by the watchdog on
the host, which must alert even when Docker is down: so standard library only, and the two
things it lacks come from the system's tools, `openssl` (the ES256 signature of the token
APNs asks for) and `curl` (APNs speaks only HTTP/2).

Settings, from the environment (or the project's .env for the watchdog):
  APNS_KEY_P8_BASE64  the APNs key (AuthKey_<id>.p8 from the Apple developer account, Keys),
                      base64; without it nothing is sent
  APNS_KEY_ID         its key ID
  APNS_TEAM_ID        the developer team's ID
  APNS_TOPIC          the app's bundle ID (com.l0rdd.mediaserver)
  PUSH_FILE           where the tokens are kept (/state/push.json)
  ADMINS_FILE         the devices service's admins (/state/admins.json)

Also a command: python3 push.py [--all] TITLE BODY"""

import base64
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time

HOSTS = {"production": "https://api.push.apple.com", "sandbox": "https://api.sandbox.push.apple.com"}
TOKEN = re.compile(r"^[0-9a-f]{32,200}$")
KEEP = 3  # tokens kept per node: an app reinstalled gets a new one
STALE = {"BadDeviceToken", "Unregistered", "DeviceTokenNotForTopic"}
lock = threading.Lock()


def setting(env, name, default=""):
    return env.get(name) or default


def load(path):
    try:
        with open(path) as f:
            tokens = json.load(f)
    except (OSError, ValueError):
        return {}
    return tokens if isinstance(tokens, dict) else {}


def save(tokens, path):
    folder = os.path.dirname(path) or "."
    with tempfile.NamedTemporaryFile("w", dir=folder, delete=False) as f:
        json.dump(tokens, f, indent=1)
    os.replace(f.name, path)


def subscribe(node, token, env, path, now=None):
    """Keeps a phone's token under its node, newest first."""
    if not TOKEN.match(token or "") or env not in HOSTS:
        raise ValueError("token: hex digits; env: production or sandbox")
    with lock:
        tokens = load(path)
        kept = [t for t in tokens.get(node, []) if t.get("token") != token]
        tokens[node] = [{"token": token, "env": env, "at": int(now or time.time())}, *kept][:KEEP]
        save(tokens, path)


def drop(node, path):
    """Forgets a node's tokens (the device was removed)."""
    with lock:
        tokens = load(path)
        if tokens.pop(node, None) is not None:
            save(tokens, path)


def admins(path):
    try:
        with open(path) as f:
            nodes = json.load(f)
    except (OSError, ValueError):
        return []
    return [n for n in nodes if isinstance(n, str)] if isinstance(nodes, list) else []


def audience(who, push_path, admins_path, admin_nodes=None):
    """(node, token, env) of the phones to notify: the admins' (all when there is no admin), or all."""
    tokens = load(push_path)
    nodes = (admins(admins_path) if admin_nodes is None else list(admin_nodes)) if who == "admins" else []
    return [(node, t["token"], t["env"]) for node, kept in tokens.items() if not nodes or node in nodes
            for t in kept if isinstance(t, dict) and TOKEN.match(t.get("token", "")) and t.get("env") in HOSTS]


def b64url(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def raw_signature(der):
    """ECDSA's DER signature (SEQUENCE of two INTEGERs) as JWT's 64 bytes r || s."""
    numbers, at = [], 2 if der[1] < 0x80 else 3
    for _ in range(2):
        size = der[at + 1]
        numbers.append(int.from_bytes(der[at + 2:at + 2 + size], "big"))
        at += 2 + size
    return b"".join(n.to_bytes(32, "big") for n in numbers)


def bearer(key_p8, key_id, team_id, now=None, run=subprocess.run):
    """The signed token APNs takes as authorization (valid one hour)."""
    head = b64url(json.dumps({"alg": "ES256", "kid": key_id}).encode())
    claims = b64url(json.dumps({"iss": team_id, "iat": int(now or time.time())}).encode())
    signed = f"{head}.{claims}"
    with tempfile.NamedTemporaryFile("wb", suffix=".p8") as key:
        key.write(key_p8)
        key.flush()
        der = run(["openssl", "dgst", "-sha256", "-sign", key.name], input=signed.encode(),
                  capture_output=True, check=True).stdout
    return f"{signed}.{b64url(raw_signature(der))}"


def deliver(token, env, auth, topic, payload, run=subprocess.run):
    """One notification to one phone: (HTTP status, Apple's reason or "")."""
    answer = run(["curl", "-s", "--http2", "-m", "15", "-w", "\n%{http_code}",
                  "-H", f"authorization: bearer {auth}", "-H", f"apns-topic: {topic}",
                  "-H", "apns-push-type: alert", "-H", "apns-priority: 10",
                  "-d", json.dumps(payload), f"{HOSTS[env]}/3/device/{token}"],
                 capture_output=True, text=True)
    body, _, status = answer.stdout.rpartition("\n")
    try:
        reason = json.loads(body).get("reason", "") if body else ""
    except ValueError:
        reason = ""
    return int(status) if status.isdigit() else 0, reason


def notify(title, body, who="admins", env=None, run=subprocess.run, now=None, admin_nodes=None):
    """Sends title and body to the chosen phones; forgets the tokens Apple says are gone.
    admin_nodes: the admins when the caller knows them better than the file. Returns how
    many phones Apple took it for."""
    env = os.environ if env is None else env
    key = setting(env, "APNS_KEY_P8_BASE64")
    push_path = setting(env, "PUSH_FILE", "/state/push.json")
    phones = audience(who, push_path, setting(env, "ADMINS_FILE", "/state/admins.json"), admin_nodes)
    if not key or not phones:
        return 0
    auth = bearer(base64.b64decode(key), setting(env, "APNS_KEY_ID"), setting(env, "APNS_TEAM_ID"), now, run)
    payload = {"aps": {"alert": {"title": title, "body": body}, "sound": "default"}}
    topic = setting(env, "APNS_TOPIC", "com.l0rdd.mediaserver")
    sent = 0
    for node, token, kind in phones:
        status, reason = deliver(token, kind, auth, topic, payload, run)
        sent += status == 200
        if status == 410 or reason in STALE:
            forget_token(node, token, push_path)
    return sent


def forget_token(node, token, path):
    with lock:
        tokens = load(path)
        kept = [t for t in tokens.get(node, []) if t.get("token") != token]
        if kept:
            tokens[node] = kept
        else:
            tokens.pop(node, None)
        save(tokens, path)


def main(args, env=None):
    who = "all" if args[:1] == ["--all"] else "admins"
    args = args[1:] if who == "all" else args
    if len(args) != 2:
        print("usage: push.py [--all] TITLE BODY", file=sys.stderr)
        return 2
    print(f"sent to {notify(args[0], args[1], who, env)} phone(s)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
