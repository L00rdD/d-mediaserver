"""devices: the members of the ZeroTier network the server is on, for the home page's
"Devices" card and the d-mediaserver-mobile app. Through ZeroTier Central's API (a token
of the network's owner), it lists them, the ones waiting for authorization first, lets one
in, names it, or removes it for good: its authorization is taken away and it is hidden
(Central's "hidden" member flag), so that a phone still asking to join does not come back
as waiting. The app names the phone it runs on itself
(POST /devices/api/me): the member is found by the ZeroTier address the request comes
from, and its app is kept in the member's description.

Only admin devices let in, rename and remove: DEVICES_ADMINS lists their nodes, and a device
is known by the ZeroTier address it asks from (Caddy's X-Forwarded-For), so the home page must
be opened at the server's ZeroTier address to administer. By the node and not by the name:
a phone names itself. Without DEVICES_ADMINS, any device may.

The routes are those of contracts/mobile.json ("devices"), served on DEVICES_PORT behind
the home page (Caddy, /devices/). The server's own node (ZEROTIER_SELF, or the identity of
the host's ZeroTier mounted at /zerotier/identity.public) cannot be forgotten.
Standard library only."""

import ipaddress
import json
import os
import re
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

CENTRAL = os.environ.get("ZEROTIER_CENTRAL", "https://api.zerotier.com/api/v1")
TOKEN = os.environ.get("ZEROTIER_API_TOKEN", "")
NETWORK = os.environ.get("ZEROTIER_NETWORK", "")
SELF = os.environ.get("ZEROTIER_SELF", "")
IDENTITY = os.environ.get("ZEROTIER_IDENTITY", "/zerotier/identity.public")
PORT = int(os.environ.get("DEVICES_PORT", "8591"))
CACHE = float(os.environ.get("DEVICES_CACHE", "10"))  # seconds the member list is reused
APP_PREFIX = "d-mediaserver-mobile/"  # contracts/mobile.json, userAgent.prefix
NODE = re.compile(r"^[0-9a-f]{10}$")
ADMINS = {n.strip().lower() for n in os.environ.get("DEVICES_ADMINS", "").split(",") if n.strip()}

cache = {"at": 0.0, "members": []}
lock = threading.Lock()


class Refused(Exception):
    """An answer to send back: an HTTP status and why."""

    def __init__(self, status, why):
        super().__init__(why)
        self.status = status


# ---------- ZeroTier Central ----------

def central(path, body=None, opener=urllib.request.urlopen):
    """The JSON Central answers to a GET (or a POST of body) on path."""
    data = None if body is None else json.dumps(body).encode()
    request = urllib.request.Request(CENTRAL + path, data=data, method="GET" if body is None else "POST")
    request.add_header("Authorization", f"token {TOKEN}")
    # the firewall in front of the API answers 403 to Python's default user agent
    request.add_header("User-Agent", "d-mediaserver-devices")
    if data is not None:
        request.add_header("Content-Type", "application/json")
    with opener(request, timeout=10) as answer:
        return json.loads(answer.read() or b"null")


def members(now=time.time):
    """The network's members, read again when the last read is older than CACHE."""
    with lock:
        if now() - cache["at"] > CACHE:
            cache["members"] = central(f"/network/{NETWORK}/member")
            cache["at"] = now()
        return cache["members"]


def forget_cache():
    with lock:
        cache["at"] = 0.0


def update(node, change):
    """Changes a member in Central (name, description, config) and reads the list again."""
    central(f"/network/{NETWORK}/member/{node}", change)
    forget_cache()


# ---------- who is who ----------

def own_node(path=IDENTITY):
    """The server's node: ZEROTIER_SELF, or the address that starts its public identity."""
    if SELF:
        return SELF
    try:
        with open(path) as f:
            return f.read().split(":", 1)[0].strip()
    except OSError:
        return ""


def addresses(member):
    return (member.get("config") or {}).get("ipAssignments") or []


def device(member, caller, own):
    """A member as the card and the app see it (contracts/mobile.json)."""
    config = member.get("config") or {}
    description = member.get("description") or ""
    seen = member.get("lastSeen") or member.get("lastOnline") or 0
    node = member.get("nodeId", "")
    return {
        "node": node,
        "name": member.get("name") or "",
        "authorized": bool(config.get("authorized")),
        "ip": (addresses(member) or [""])[0],
        "app": description if description.startswith(APP_PREFIX) else "",
        "lastSeen": int(seen / 1000),
        "self": caller in addresses(member),
        "server": node == own,
    }


def admin(caller):
    """Whether the device at the address caller may let in, rename and remove."""
    if not ADMINS:
        return True
    return any(caller in addresses(m) and m.get("nodeId") in ADMINS and (m.get("config") or {}).get("authorized")
               for m in members())


def status(caller):
    own = own_node()
    listed = [device(m, caller, own) for m in members() if not m.get("hidden")]
    listed.sort(key=lambda d: (d["authorized"], not d["server"], d["name"].lower() or "~", d["node"]))
    return {"network": NETWORK, "admin": admin(caller), "devices": listed}


def member_at(caller):
    """The member the address caller is assigned to."""
    for member in members():
        if caller in addresses(member):
            return member
    raise Refused(404, "this address is no member of the network")


def known(node):
    if not isinstance(node, str) or not NODE.match(node):
        raise Refused(400, "not a node")
    if not any(m.get("nodeId") == node for m in members()):
        raise Refused(404, "no such member")
    return node


def name_of(body):
    name = body.get("name")
    if not isinstance(name, str) or not name.strip():
        raise Refused(400, "no name")
    return name.strip()[:64]


# ---------- what the card and the app ask ----------

def announce(caller, body):
    member = member_at(caller)
    app = body.get("app") if isinstance(body.get("app"), str) else ""
    update(member["nodeId"], {"name": name_of(body), "description": app[:64]})


def authorize(body):
    update(known(body.get("node")), {"config": {"authorized": True}})


def rename(body):
    update(known(body.get("node")), {"name": name_of(body)})


def forget(body):
    node = known(body.get("node"))
    if node == own_node():
        raise Refused(400, "the server itself")
    update(node, {"hidden": True, "config": {"authorized": False}})


ACTIONS = {"/devices/api/authorize": authorize, "/devices/api/rename": rename, "/devices/api/forget": forget}


class Api(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def caller(self):
        """The asking device's address: Caddy passes it in X-Forwarded-For."""
        forwarded = self.headers.get("X-Forwarded-For", "").split(",")[0].strip()
        candidate = forwarded or self.client_address[0]
        try:
            return str(ipaddress.ip_address(candidate))
        except ValueError:
            return ""

    def answer(self, code, payload=None):
        data = b"" if payload is None else json.dumps(payload).encode()
        self.send_response(code)
        self.send_header("Cache-Control", "no-store")
        if payload is not None:
            self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def serve(self, act):
        if not (TOKEN and NETWORK):
            return self.answer(404, {"error": "the devices service is not set up"})
        try:
            act()
        except Refused as refused:
            self.answer(refused.status, {"error": str(refused)})
        except (urllib.error.URLError, OSError, ValueError) as error:
            self.answer(502, {"error": f"ZeroTier Central: {error}"})

    def body(self):
        size = int(self.headers.get("Content-Length") or 0)
        try:
            body = json.loads(self.rfile.read(min(size, 4096)) or b"{}")
        except ValueError:
            raise Refused(400, "not JSON")
        if not isinstance(body, dict):
            raise Refused(400, "not an object")
        return body

    def do_GET(self):
        if self.path.split("?")[0] != "/devices/api/status.json":
            return self.answer(404, {"error": "no such route"})
        self.serve(lambda: self.answer(200, status(self.caller())))

    def do_POST(self):
        path = self.path.split("?")[0]
        if path == "/devices/api/me":
            return self.serve(lambda: (announce(self.caller(), self.body()), self.answer(204)))
        if path not in ACTIONS:
            return self.answer(404, {"error": "no such route"})
        self.serve(lambda: self.act(ACTIONS[path]))

    def act(self, action):
        """An admin device's action; any other device is refused."""
        if not admin(self.caller()):
            raise Refused(403, "only an admin device may do this (DEVICES_ADMINS)")
        action(self.body())
        self.answer(204)


def serve(port=None):
    server = ThreadingHTTPServer(("", PORT if port is None else port), Api)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def main():
    print(f"devices: network {NETWORK or '(none)'}, {'token set' if TOKEN else 'no token: every route answers 404'}, port {PORT}")
    server = ThreadingHTTPServer(("", PORT), Api)
    server.serve_forever()


if __name__ == "__main__":
    main()
