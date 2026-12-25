"""devices: the members of the ZeroTier network the server is on, for the home page's
"Devices" card and the d-mediaserver-mobile app. Through ZeroTier Central's API (a token
of the network's owner), it lists them, the ones waiting for authorization first, lets one
in, names it, or removes it for good: its authorization is taken away and it is hidden
(Central's "hidden" member flag), so that a phone still asking to join does not come back
as waiting. The app names the phone it runs on itself
(POST /devices/api/me): the member is found by the ZeroTier address the request comes
from, and its app is kept in the member's description.

Only admin devices let in, rename, remove and make or drop admins. Their nodes are kept in
ADMINS_FILE, started from DEVICES_ADMINS the first time; a device is known by the ZeroTier
address it asks from (Caddy's X-Forwarded-For), so the home page must be opened at the
server's ZeroTier address to administer. By the node and not by the name: a phone names
itself. With no admin at all, any device may. An admin cannot drop itself: there is always
one left.

A device is of the role "admin" or "member". Every app of the home page shows to everyone
until an admin hides it from all the members, or from one device (POST /devices/api/views); a
device does not show the apps hidden from its role and the ones hidden from itself. They are
kept in VIEWS_FILE and status.json tells each device the ones it does not show. An admin
sees everything. Only the page hides them: their ports stay open on the network.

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
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import push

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
# the admin nodes as the card changes them; ADMINS until the first change
ADMINS_FILE = os.environ.get("DEVICES_ADMINS_FILE", "/state/admins.json")
# the apps of the home page hidden from each role but admin, and from single devices:
# {"member": ["radarr", ...], "devices": {"2e11346321": ["kirby", ...]}}
VIEWS_FILE = os.environ.get("DEVICES_VIEWS_FILE", "/state/views.json")
ROLES = ("member",)  # the roles an app can be hidden from: an admin sees everything
APP = re.compile(r"^[a-z0-9-]{1,32}$")
# the app's push tokens by node (push.py), and the door the other services notify through:
# POST /notify {"title", "body", "to": "admins" | "all"}, on the stack's network only
PUSH_FILE = os.environ.get("PUSH_FILE", "/state/push.json")
# what a phone can follow, chosen with the bells of the home page's cards (notify.js):
# "id=what it brings,..."; a service notifies a topic with "to": its id (or ?to=)
TOPICS_FILE = os.environ.get("TOPICS_FILE", "/state/topics.json")
TOPICS = dict(t.split("=", 1) for t in os.environ.get(
    "NOTIFY_TOPICS", "onepiece=Nouveaux scans de One Piece,ohara=Nouveaux tomes dans Ohara").split(",") if "=" in t)
NOTIFY_PORT = int(os.environ.get("NOTIFY_PORT", "8592"))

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


def device(member, caller, own, nodes=frozenset()):
    """A member as the card and the app see it (contracts/mobile.json); nodes: the admins."""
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
        "admin": node in nodes,
    }


def admins(path=None):
    """The admin nodes: the file the card changes, DEVICES_ADMINS before its first change."""
    try:
        with open(path or ADMINS_FILE) as f:
            nodes = json.load(f)
    except (OSError, ValueError):
        return set(ADMINS)
    return {n for n in nodes if isinstance(n, str) and NODE.match(n)} if isinstance(nodes, list) else set(ADMINS)


def save_admins(nodes, path=None):
    path = path or ADMINS_FILE
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path + ".tmp", "w") as f:
        json.dump(sorted(nodes), f)
    os.replace(path + ".tmp", path)


def admin(caller):
    """Whether the device at the address caller may let in, rename, remove and make admins."""
    nodes = admins()
    if not nodes:
        return True
    return any(caller in addresses(m) and m.get("nodeId") in nodes and (m.get("config") or {}).get("authorized")
               for m in members())


def app_list(apps):
    """The valid app names of a saved list, sorted; nothing when it is no list."""
    return sorted({a for a in apps if isinstance(a, str) and APP.match(a)}) if isinstance(apps, list) else []


def views(path=None):
    """The apps hidden from each role and from single devices: {"member": [...], "devices":
    {node: [...]}}; nothing hidden without the file."""
    try:
        with open(path or VIEWS_FILE) as f:
            saved = json.load(f)
    except (OSError, ValueError):
        saved = {}
    saved = saved if isinstance(saved, dict) else {}
    nodes = saved.get("devices") if isinstance(saved.get("devices"), dict) else {}
    hidden = {role: app_list(saved.get(role)) for role in ROLES}
    hidden["devices"] = {n: app_list(apps) for n, apps in nodes.items() if NODE.match(n) and app_list(apps)}
    return hidden


def hidden_from(caller, hidden):
    """The apps a member does not show: its role's, and its own when it is a device of the network."""
    own = set()
    for member in members():
        if caller in addresses(member):
            own = set(hidden["devices"].get(member.get("nodeId"), []))
    return sorted(set(hidden["member"]) | own)


def save_views(hidden, path=None):
    path = path or VIEWS_FILE
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path + ".tmp", "w") as f:
        json.dump(hidden, f)
    os.replace(path + ".tmp", path)


def status(caller):
    own, nodes = own_node(), admins()
    listed = [device(m, caller, own, nodes) for m in members() if not m.get("hidden")]
    listed.sort(key=lambda d: (d["authorized"], not d["server"], d["name"].lower() or "~", d["node"]))
    hidden = views()
    if admin(caller):
        return {"network": NETWORK, "admin": True, "role": "admin", "hidden": [], "views": hidden, "devices": listed}
    return {"network": NETWORK, "admin": False, "role": "member", "hidden": hidden_from(caller, hidden), "devices": listed}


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


def subscribe(caller, body):
    """Keeps the push token of the app asking, under its node (push.py)."""
    member = member_at(caller)
    try:
        push.subscribe(member["nodeId"], body.get("token"), body.get("env"), PUSH_FILE)
    except ValueError as error:
        raise Refused(400, str(error))


def subscriptions(caller):
    """What the asking phone can follow, and whether it gets notifications at all (it gave a token)."""
    node = member_at(caller)["nodeId"]
    on = set(push.topics(TOPICS_FILE).get(node, []))
    return {"push": node in push.load(PUSH_FILE),
            "topics": [{"id": topic, "name": name, "on": topic in on} for topic, name in TOPICS.items()]}


def subscribe_topic(caller, body):
    """The asking phone follows a topic, or stops."""
    topic, on = body.get("topic"), body.get("on")
    if topic not in TOPICS or not isinstance(on, bool):
        raise Refused(400, f"topic: {' or '.join(TOPICS)}; on: true or false")
    push.follow(member_at(caller)["nodeId"], topic, on, TOPICS_FILE)


def notify(body, to=None, send=push.notify):
    """A notification from another service: to the admins, to all the phones, or to the
    followers of a topic; to comes from the body, else from the door's ?to=."""
    title, text, to = body.get("title"), body.get("body"), body.get("to") or to or "admins"
    if not isinstance(title, str) or not isinstance(text, str) or (to not in ("admins", "all") and to not in TOPICS):
        raise Refused(400, f"title and body: text; to: admins, all or {' or '.join(TOPICS)}")
    env = dict(os.environ, PUSH_FILE=PUSH_FILE, TOPICS_FILE=TOPICS_FILE)
    threading.Thread(target=send, args=(title[:120], text[:400], to, env),
                     kwargs={"admin_nodes": admins()}, daemon=True).start()


def authorize(body):
    update(known(body.get("node")), {"config": {"authorized": True}})


def rename(body):
    update(known(body.get("node")), {"name": name_of(body)})


def forget(body):
    node = known(body.get("node"))
    if node == own_node():
        raise Refused(400, "the server itself")
    update(node, {"hidden": True, "config": {"authorized": False}})


def make_admin(body, caller):
    """Makes a let-in device an admin, or drops one; not the device asking."""
    node = known(body.get("node"))
    wanted = body.get("admin")
    if not isinstance(wanted, bool):
        raise Refused(400, "admin: true or false")
    member = next(m for m in members() if m.get("nodeId") == node)
    if wanted and not (member.get("config") or {}).get("authorized"):
        raise Refused(400, "let it in first")
    if not wanted and caller in addresses(member):
        raise Refused(400, "an admin cannot drop itself")
    with lock:
        nodes = admins()
        save_admins(nodes | {node} if wanted else nodes - {node})


def forget_admin(body, _caller):
    """Removing a device takes its admin right away too, the apps hidden from it and its
    notifications."""
    forget(body)
    push.drop(body["node"], PUSH_FILE, TOPICS_FILE)
    with lock:
        nodes = admins()
        if body["node"] in nodes:
            save_admins(nodes - {body["node"]})
        hidden = views()
        if hidden["devices"].pop(body["node"], None) is not None:
            save_views(hidden)


def shown_to(body):
    """Who an app is shown to or hidden from: a role, or a device by its node."""
    if "node" in body:
        return "devices", known(body["node"])
    if body.get("role") not in ROLES:
        raise Refused(400, f"role: {' or '.join(ROLES)}, or a node")
    return body["role"], None


def show_app(body, _caller):
    """Shows an app of the home page to a role or a device, or hides it from them."""
    app, shown = body.get("app"), body.get("shown")
    if not isinstance(app, str) or not APP.match(app):
        raise Refused(400, "not an app")
    if not isinstance(shown, bool):
        raise Refused(400, "shown: true or false")
    group, node = shown_to(body)
    with lock:
        hidden = views()
        lists = hidden["devices"] if node else hidden
        key = node or group
        apps = set(lists.get(key, []))
        lists[key] = sorted(apps - {app} if shown else apps | {app})
        if node and not lists[key]:
            del lists[key]
        save_views(hidden)


# each action takes the request's body and the address of the admin device asking
ACTIONS = {"/devices/api/authorize": lambda body, _: authorize(body), "/devices/api/rename": lambda body, _: rename(body),
           "/devices/api/forget": forget_admin, "/devices/api/admin": make_admin,
           "/devices/api/views": show_app}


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

    def raw_body(self, limit=4096):
        """The request's body, sent with its length or in chunks (Dart's HttpClient), at most limit bytes."""
        if "chunked" not in self.headers.get("Transfer-Encoding", "").lower():
            return self.rfile.read(min(int(self.headers.get("Content-Length") or 0), limit))
        data = b""
        while len(data) <= limit:
            size = int(self.rfile.readline().split(b";")[0].strip() or b"0", 16)
            if size == 0:
                break
            data += self.rfile.read(size)
            self.rfile.readline()
        return data[:limit]

    def body(self):
        try:
            body = json.loads(self.raw_body() or b"{}")
        except ValueError:
            raise Refused(400, "not JSON")
        if not isinstance(body, dict):
            raise Refused(400, "not an object")
        return body

    def do_GET(self):
        path = self.path.split("?")[0]
        if path == "/devices/api/topics":
            return self.serve(lambda: self.answer(200, subscriptions(self.caller())))
        if path != "/devices/api/status.json":
            return self.answer(404, {"error": "no such route"})
        self.serve(lambda: self.answer(200, status(self.caller())))

    def do_POST(self):
        path = self.path.split("?")[0]
        if path == "/devices/api/me":
            return self.serve(lambda: (announce(self.caller(), self.body()), self.answer(204)))
        if path == "/devices/api/push":
            return self.serve(lambda: (subscribe(self.caller(), self.body()), self.answer(204)))
        if path == "/devices/api/topics":
            return self.serve(lambda: (subscribe_topic(self.caller(), self.body()), self.answer(204)))
        if path not in ACTIONS:
            return self.answer(404, {"error": "no such route"})
        self.serve(lambda: self.act(ACTIONS[path]))

    def act(self, action):
        """An admin device's action; any other device is refused."""
        caller = self.caller()
        if not admin(caller):
            raise Refused(403, "only an admin device may do this")
        action(self.body(), caller)
        self.answer(204)


class Notify(Api):
    """The internal door: other services of the stack notify the phones. Never behind Caddy."""

    def do_GET(self):
        self.answer(404, {"error": "no such route"})

    def do_POST(self):
        url = urllib.parse.urlsplit(self.path)
        if url.path != "/notify":
            return self.answer(404, {"error": "no such route"})
        try:
            notify(self.body(), (urllib.parse.parse_qs(url.query).get("to") or [None])[0])
        except Refused as refused:
            return self.answer(refused.status, {"error": str(refused)})
        self.answer(202)


def serve(port=None, handler=Api):
    server = ThreadingHTTPServer(("", (PORT if handler is Api else NOTIFY_PORT) if port is None else port), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def main():
    print(f"devices: network {NETWORK or '(none)'}, {'token set' if TOKEN else 'no token: every route answers 404'}, port {PORT}, "
          f"notifications {'on' if os.environ.get('APNS_KEY_P8_BASE64') else 'off (no APNs key)'} on port {NOTIFY_PORT}")
    serve(handler=Notify)
    server = ThreadingHTTPServer(("", PORT), Api)
    server.serve_forever()


if __name__ == "__main__":
    main()
