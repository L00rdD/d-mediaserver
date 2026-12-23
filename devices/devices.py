"""devices: the members of the ZeroTier network the server is on, for the home page's
"Devices" card and the d-mediaserver-mobile app. Through ZeroTier Central's API (a token
of the network's owner), it lists them, the ones waiting for authorization first, lets one
in, names it, or takes its authorization away. The app names the phone it runs on itself
(POST /devices/api/me): the member is found by the ZeroTier address the request comes
from, and its app is kept in the member's description.

Arrivals, for someone far away. The card makes an arrival link (one person, ARRIVAL_HOURS)
at the address of Portkey's tunnel, whose public door passes /j/<link>/… on to this
service's /devices/join/<link>/… and nothing else. The link opens a page that opens the app
already set up (dmediaserver://join, with the server, the network and the door). The app
starts its node and leaves a request with the person's name and mail; the card shows it,
"Send code" mails a code (SMTP_*, a Gmail app password), and the code typed in the app lets
the node in and names it. A request needs a node really waiting on the network; a code
lasts CODE_MINUTES, takes TRIES attempts and is only kept as its hash.

The routes are those of contracts/mobile.json ("devices", "arrival"), served on
DEVICES_PORT behind the home page (Caddy, /devices/). The server's own node (ZEROTIER_SELF,
or the identity of the host's ZeroTier mounted at /zerotier/identity.public) cannot be
forgotten. Standard library only."""

import hashlib
import hmac
import html
import ipaddress
import json
import os
import re
import secrets
import smtplib
import threading
import time
import urllib.error
import urllib.request
from email.message import EmailMessage
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlencode

CENTRAL = os.environ.get("ZEROTIER_CENTRAL", "https://api.zerotier.com/api/v1")
TOKEN = os.environ.get("ZEROTIER_API_TOKEN", "")
NETWORK = os.environ.get("ZEROTIER_NETWORK", "")
SELF = os.environ.get("ZEROTIER_SELF", "")
IDENTITY = os.environ.get("ZEROTIER_IDENTITY", "/zerotier/identity.public")
PORT = int(os.environ.get("DEVICES_PORT", "8591"))
CACHE = float(os.environ.get("DEVICES_CACHE", "10"))  # seconds the member list is reused
APP_PREFIX = "d-mediaserver-mobile/"  # contracts/mobile.json, userAgent.prefix
NODE = re.compile(r"^[0-9a-f]{10}$")

# arrivals
STATE = os.environ.get("DEVICES_STATE", "/state/devices.json")
TUNNEL = os.environ.get("PORTKEY_TUNNEL", "http://portkey-tunnel:2000/quicktunnel")
ARRIVAL_HOURS = float(os.environ.get("ARRIVAL_HOURS", "24"))
CODE_MINUTES = float(os.environ.get("CODE_MINUTES", "15"))
TRIES = 5
SMTP_HOST = os.environ.get("SMTP_HOST", "smtp.gmail.com")
SMTP_PORT = int(os.environ.get("SMTP_PORT", "587"))
SMTP_USER = os.environ.get("SMTP_USER", "")
SMTP_PASSWORD = os.environ.get("SMTP_PASSWORD", "")
SMTP_FROM = os.environ.get("SMTP_FROM", "") or SMTP_USER
SCHEME = "dmediaserver"  # contracts/mobile.json, arrival.app
LINK = re.compile(r"^/devices/join/([A-Za-z0-9_-]{20,64})(?:/(request|status|verify))?/?$")
MAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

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


def status(caller):
    own = own_node()
    listed = [device(m, caller, own) for m in members()]
    listed.sort(key=lambda d: (d["authorized"], not d["server"], d["name"].lower() or "~", d["node"]))
    return {"network": NETWORK, "devices": listed, **arrivals()}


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
    update(node, {"config": {"authorized": False}})


# ---------- arrivals ----------

state_lock = threading.Lock()


def load(path=None):
    try:
        with open(path or STATE) as f:
            state = json.load(f)
    except (OSError, ValueError):
        state = {}
    return {"links": state.get("links", {}), "requests": state.get("requests", {})}


def save(state, path=None):
    path = path or STATE
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path + ".tmp", "w") as f:
        json.dump(state, f, indent=1)
    os.replace(path + ".tmp", path)


def pruned(state, now):
    """The links still alive and unused, and the requests left on them."""
    links = {t: l for t, l in state["links"].items() if l["expires"] > now and not l.get("used")}
    requests = {n: r for n, r in state["requests"].items() if r["link"] in links}
    return {"links": links, "requests": requests}


def door(url=None, opener=urllib.request.urlopen):
    """The public address of Portkey's tunnel (https://…trycloudflare.com), "" without one."""
    try:
        with opener(url or TUNNEL, timeout=3) as answer:
            host = json.load(answer).get("hostname", "")
    except (OSError, ValueError):
        return ""
    return "https://" + host if host else ""


def mail_ready():
    return bool(SMTP_USER and SMTP_PASSWORD)


def arrivals(now=None, address=None):
    """The card's part: the links waiting for someone, the requests waiting for a code."""
    now = now or time.time()
    with state_lock:
        state = pruned(load(), now)
    base = door() if address is None else address
    links = [{"url": f"{base}/j/{t}" if base else "", "expires": int(l["expires"])} for t, l in state["links"].items()]
    requests = [
        {"node": n, "name": r["name"], "email": r["email"], "created": int(r["created"]), "sent": bool(r.get("hash"))}
        for n, r in state["requests"].items()
    ]
    return {"mail": mail_ready(), "links": sorted(links, key=lambda l: -l["expires"]),
            "requests": sorted(requests, key=lambda r: r["created"])}


def invite(now=None):
    """A new arrival link: its address (empty while the tunnel has none) and its end."""
    now = now or time.time()
    token = secrets.token_urlsafe(24)
    with state_lock:
        state = pruned(load(), now)
        state["links"][token] = {"created": now, "expires": now + ARRIVAL_HOURS * 3600}
        save(state)
    base = door()
    return {"url": f"{base}/j/{token}" if base else "", "expires": int(now + ARRIVAL_HOURS * 3600)}


def alive_link(state, token):
    if token not in state["links"]:
        raise Refused(404, "this arrival link does not exist or has expired")
    return state["links"][token]


def waiting(node):
    """node, when it is a member of the network not let in yet."""
    if not isinstance(node, str) or not NODE.match(node):
        raise Refused(400, "not a node")
    forget_cache()
    member = next((m for m in members() if m.get("nodeId") == node), None)
    if not member or (member.get("config") or {}).get("authorized"):
        raise Refused(409, "this node is not waiting on the network")
    return node


def ask(token, body, now=None):
    """The app's request: the person's name and mail, for its node waiting on the network."""
    now = now or time.time()
    email = body.get("email")
    if not isinstance(email, str) or not MAIL.match(email.strip()):
        raise Refused(400, "no mail address")
    name = name_of(body)
    node = waiting(body.get("node"))
    with state_lock:
        state = pruned(load(), now)
        alive_link(state, token)
        others = [n for n, r in state["requests"].items() if r["link"] == token and n != node]
        if others:
            raise Refused(409, "this link already has a request")
        state["requests"][node] = {"link": token, "name": name, "email": email.strip()[:128], "created": now}
        save(state)


def digest(code):
    return hashlib.sha256(code.encode()).hexdigest()


def send_mail(to, code, sender=None):
    """Mails the code (STARTTLS, the Gmail app password)."""
    message = EmailMessage()
    message["Subject"] = f"Ton code pour rejoindre le serveur : {code}"
    message["From"] = SMTP_FROM
    message["To"] = to
    message.set_content(
        f"Bonjour,\n\nVoici ton code pour rejoindre le serveur : {code}\n\n"
        f"Tape-le dans l'app Media Server. Il reste valable {int(CODE_MINUTES)} minutes.\n"
        "Si tu n'as rien demandé, ignore ce message.\n"
    )
    with (sender or smtplib.SMTP)(SMTP_HOST, SMTP_PORT, timeout=20) as smtp:
        smtp.starttls()
        smtp.login(SMTP_USER, SMTP_PASSWORD)
        smtp.send_message(message)


def send_code(body, now=None, mailer=None):
    """The card's "Send code": a new code for the request of body's node, mailed."""
    now = now or time.time()
    if not mail_ready():
        raise Refused(503, "no mail account: SMTP_USER and SMTP_PASSWORD in .env")
    node = body.get("node")
    code = f"{secrets.randbelow(10 ** 6):06d}"
    with state_lock:
        state = pruned(load(), now)
        request = state["requests"].get(node)
        if not request:
            raise Refused(404, "no such request")
        request.update(hash=digest(code), until=now + CODE_MINUTES * 60, tries=0)
        save(state)
    try:
        (mailer or send_mail)(request["email"], code)
    except (smtplib.SMTPException, OSError) as error:
        raise Refused(502, f"mail: {error}")


def where(token, node, now=None):
    """Where the app's request stands: "waiting" for the code, the code "sent"."""
    with state_lock:
        state = pruned(load(), now or time.time())
    alive_link(state, token)
    request = state["requests"].get(node)
    if not request or request["link"] != token:
        raise Refused(404, "no such request")
    return {"state": "sent" if request.get("hash") else "waiting"}


def check_code(request, code, now):
    if not request.get("hash") or now > request.get("until", 0):
        raise Refused(410, "no code, or it expired: ask for another one")
    if request["tries"] >= TRIES:
        raise Refused(429, "too many tries: ask for another code")
    request["tries"] += 1
    return isinstance(code, str) and hmac.compare_digest(digest(code.strip()), request["hash"])


def verify(token, body, now=None):
    """The app's code: right, the node is let in and named, and the link is used up."""
    now = now or time.time()
    node = body.get("node")
    with state_lock:
        state = pruned(load(), now)
        alive_link(state, token)
        request = state["requests"].get(node)
        if not request or request["link"] != token:
            raise Refused(404, "no such request")
        right = check_code(request, body.get("code"), now)
        if right:
            state["links"][token]["used"] = True
        save(state)
    if not right:
        raise Refused(403, f"wrong code, {TRIES - request['tries']} tries left")
    update(node, {"name": request["name"], "config": {"authorized": True}})


def server_address():
    """The server's own address on the network, for the app's setup."""
    own = own_node()
    member = next((m for m in members() if m.get("nodeId") == own), None)
    return (addresses(member) or [""])[0] if member else ""


def arrival_page(token, base):
    """The page an arrival link opens: install the app, then open it already set up."""
    query = urlencode({"door": base, "link": token, "network": NETWORK, "server": f"http://{server_address()}/"})
    app = html.escape(f"{SCHEME}://join?{query}")
    return f"""<!doctype html><html lang="fr"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>Rejoindre le serveur</title>
<style>body{{font:17px system-ui;background:#02070d;color:#e6f6ff;margin:0;padding:40px 24px;text-align:center}}
a.b{{display:inline-block;margin-top:28px;padding:14px 26px;border-radius:999px;background:#73e3ff;color:#02070d;
text-decoration:none;font-weight:600}}p{{color:#9fb6c3;max-width:30em;margin:14px auto}}</style></head><body>
<h1>Rejoindre le serveur</h1>
<p>Installe l'app Media Server sur ce téléphone, puis touche le bouton : elle s'ouvre déjà réglée.</p>
<a class="b" href="{app}">Ouvrir dans l'app</a>
<p>Tu y donneras ton nom et ton mail ; un code te sera envoyé pour finir.</p></body></html>"""


ACTIONS = {"/devices/api/authorize": authorize, "/devices/api/rename": rename, "/devices/api/forget": forget,
           "/devices/api/send-code": send_code}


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

    def page(self, text):
        data = text.encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        path, _, query = self.path.partition("?")
        join = LINK.match(path)
        if join:
            return self.serve(lambda: self.joining_get(join.group(1), join.group(2), parse_qs(query)))
        if path != "/devices/api/status.json":
            return self.answer(404, {"error": "no such route"})
        self.serve(lambda: self.answer(200, status(self.caller())))

    def joining_get(self, token, what, query):
        """The arrival link's page, or where the app's request stands."""
        if what == "status":
            return self.answer(200, where(token, (query.get("node") or [""])[0]))
        if what:
            raise Refused(404, "no such route")
        with state_lock:
            alive_link(pruned(load(), time.time()), token)
        self.page(arrival_page(token, door()))

    def do_POST(self):
        path = self.path.split("?")[0]
        join = LINK.match(path)
        if join and join.group(2) in ("request", "verify"):
            act = ask if join.group(2) == "request" else verify
            return self.serve(lambda: (act(join.group(1), self.body()), self.answer(204)))
        if path == "/devices/api/me":
            return self.serve(lambda: (announce(self.caller(), self.body()), self.answer(204)))
        if path == "/devices/api/invite":
            return self.serve(lambda: self.answer(200, invite()))
        if path not in ACTIONS:
            return self.answer(404, {"error": "no such route"})
        self.serve(lambda: (ACTIONS[path](self.body()), self.answer(204)))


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
