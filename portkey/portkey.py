"""portkey: links to send what the server holds to anyone, for a while. On the home
network (ADMIN_PORT) a page lists what can be sent: a film, a series or one of its
seasons, an anime, a manga, a game, or one of the server's apps (Jellyfin, Ohara…).
Pick one and how long the link lasts, and portkey gives an address on trycloudflare.com
that opens it from anywhere, with no account, until it expires or is withdrawn.

Two doors. The admin one (ADMIN_PORT, published on the Pi) makes and withdraws links.
The public one (PUBLIC_PORT, reached only by the Cloudflare tunnel, never published)
answers:
- /d/<token>: a small page naming what the link sends, /d/<token>/<n> its files (a
  film's video then its subtitles, a season's episodes, a series' tomes…) and
  /d/<token>/poster. Downloads resume (HTTP Range).
- /a/<token>: an app link. It leaves a cookie and sends the browser to /; from then on
  the door passes that browser's requests to the app (websockets too), until the link
  expires or is withdrawn.
- /i/<token>: an invitation, for one person's iPhone: it registers the iPhone (its UDID,
  through a configuration profile), then installs the d-mediaserver-mobile app once a build
  for it is there (see invites.py).
- /u/<token>/manifest.plist and app.ipa: an installed app's update to the newest build; the
  app learns the token from the admin door's /api/app.json, through the home page.
Anything else is a 404.

What is offered follows what the server has. A kind of file shows when its folder is
under DATA (films in movies/, series in shows/…). An app shows when its container runs
and publishes a port (services.json, written every 30 s by the stack's services
container) that answers HTTP; it is reached through the host (HOST), so the other
projects of the Pi count too.

The tunnel's address changes when the tunnel restarts: the links keep their token and
the admin page shows them under the new address.
Radarr and Sonarr give the films and series their title, summary and poster (their API
keys read from their config); a manga's poster is its first page; the rest keep their
folder's name. The hub's card reads /api/status.json on the admin door.
Standard library only. Links are kept in STATE (a JSON file)."""

import hmac
import html
import http.client
import json
import os
import re
import secrets
import select
import socket
import threading
import time
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, unquote, urljoin, urlsplit

import builds
import invites

DATA = os.environ.get("PORTKEY_DATA", "/data")
STATE = os.environ.get("PORTKEY_STATE", "/state/links.json")
# "Publier une nouvelle version": where its build stands
RELEASE = os.environ.get("PORTKEY_RELEASE", "/state/release.json")
# the devices service's door for notifications to the app's iPhones (devices/push.py), "" for none
NOTIFY = os.environ.get("NOTIFY_URL", "")
ADMIN_PORT = int(os.environ.get("PORTKEY_ADMIN_PORT", "8589"))
PUBLIC_PORT = int(os.environ.get("PORTKEY_PUBLIC_PORT", "8590"))
# cloudflared's metrics server says the quick tunnel's address on /quicktunnel
TUNNEL = os.environ.get("PORTKEY_TUNNEL", "http://portkey-tunnel:2000/quicktunnel")
# the containers of the machine (see the services container in docker-compose.yml)
SERVICES = os.environ.get("PORTKEY_SERVICES", "/status/services.json")
# where the apps' published ports are reached from inside the container
HOST = os.environ.get("PORTKEY_HOST", "host.docker.internal")
# containers never offered as apps, by name
HIDE = {n.strip() for n in os.environ.get("PORTKEY_HIDE", "portkey,home").split(",") if n.strip()}
HOURS = (1, 6, 24, 48, 168)  # what the admin page offers; 168 = a week
MAX_HOURS = 24 * 30
VIDEO = (".mkv", ".mp4", ".avi", ".m4v", ".mov", ".webm", ".ts")
SUBS = (".srt", ".ass", ".ssa", ".sub", ".vtt")
BOOKS = (".cbz", ".cbr", ".cb7", ".pdf", ".epub")
PAGES = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".webp": "image/webp"}
# what can be sent, in the order the admin page shows them. depth: how deep a title's
# folder is (games/<console>/<game>); keep: the files a link sends (None: all of them)
KINDS = {
    "film": {"folder": "movies", "label": "Films", "depth": 1, "keep": VIDEO + SUBS, "arr": "radarr"},
    "show": {"folder": "shows", "label": "Séries", "depth": 1, "keep": VIDEO + SUBS, "arr": "sonarr"},
    "anime": {"folder": "anime", "label": "Animés", "depth": 1, "keep": VIDEO + SUBS, "arr": "sonarr"},
    "manga": {"folder": "manga", "label": "Mangas", "depth": 1, "keep": BOOKS, "arr": None},
    "game": {"folder": "games", "label": "Jeux", "depth": 2, "keep": None, "arr": None},
}
# the apps' names when their container's says too little
LABELS = {
    "gluetun": "Transmission", "games-share": "Dossier des jeux", "bifrost-hub": "Bifrost",
    "log-pose-rs": "Log Pose", "log-pose": "Log Pose", "vivre-card": "Vivre Card",
}
CHUNK = 1 << 20
LINK = re.compile(r"^/([da])/([A-Za-z0-9_-]{20,64})(?:/(\d+|poster))?/?$")
PUBLISHED = re.compile(r"(?:0\.0\.0\.0|\[::\]):(\d+)->\d+/tcp")
ICON_TAG = re.compile(r"<link[^>]+rel=[\"'][^\"']*icon[^\"']*[\"'][^>]*>", re.I)
HREF = re.compile(r"href=[\"']([^\"']+)[\"']", re.I)
COOKIE = "portkey"
# headers that belong to one hop and are not passed on to the app
HOPS = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "proxy-connection",
        "te", "trailers", "transfer-encoding", "upgrade", "x-forwarded-for", "x-forwarded-host",
        "x-forwarded-proto", "server", "date"}
# Radarr and Sonarr give the films and series their title, year, summary and poster
ARRS = {
    "radarr": {"url": os.environ.get("RADARR_URL", "http://radarr:7878"),
               "config": os.environ.get("RADARR_CONFIG", "/config/radarr/config.xml"), "list": "/api/v3/movie"},
    "sonarr": {"url": os.environ.get("SONARR_URL", "http://sonarr:8989"),
               "config": os.environ.get("SONARR_CONFIG", "/config/sonarr/config.xml"), "list": "/api/v3/series"},
}
HERE = os.path.dirname(os.path.abspath(__file__))
FONTS = os.environ.get("PORTKEY_FONTS", "/theme/fonts")  # the hub's kit, for the public page
STATIC = {  # what both doors serve besides the links: name -> (folder, type)
    "portkey.svg": (HERE, "image/svg+xml"),
    "cinzel.woff2": (FONTS, "font/woff2"),
    "cormorant-garamond.woff2": (FONTS, "font/woff2"),
    "cormorant-garamond-italic.woff2": (FONTS, "font/woff2"),
}
NOWHERE = "Ce lien n'existe pas ou a expiré."

lock = threading.Lock()


# ---------- the library ----------


def inside(root, *parts):
    """The path of parts under root, or None when it would leave root."""
    path = os.path.realpath(os.path.join(root, *parts))
    base = os.path.realpath(root)
    return path if os.path.commonpath([path, base]) == base and path != base else None


def natural(text):
    """A sort key that puts "Tome 2" before "Tome 10"."""
    return [int(p) if p.isdigit() else p.lower() for p in re.split(r"(\d+)", text)]


def split(path):
    return [p for p in str(path).split("/") if p]


def root(kind):
    return os.path.join(DATA, KINDS[kind]["folder"])


def kinds():
    """The kinds whose folder is there: [{kind, label}]."""
    return [{"kind": k, "label": v["label"]} for k, v in KINDS.items() if os.path.isdir(root(k))]


def wanted(kind, name):
    keep = KINDS[kind]["keep"]
    return keep is None or os.path.splitext(name)[1].lower() in keep


def walk(folder):
    """Every file under folder, hidden ones aside: [(path inside folder, size)]."""
    out = []
    for top, dirs, names in os.walk(folder):
        dirs[:] = [d for d in dirs if not d.startswith(".")]
        for name in names:
            if not name.startswith("."):
                full = os.path.join(top, name)
                out.append((os.path.relpath(full, folder), os.path.getsize(full)))
    return sorted(out, key=lambda f: natural(f[0]))


def film_files(folder):
    """A film's video (its biggest, never a sample), then its subtitles; [] if none."""
    videos, subs = [], []
    for entry in os.scandir(folder):
        if not entry.is_file():
            continue
        ext = os.path.splitext(entry.name)[1].lower()
        if ext in VIDEO:
            videos.append((entry.name, entry.stat().st_size))
        elif ext in SUBS:
            subs.append((entry.name, entry.stat().st_size))
    if not videos:
        return []
    return [max(videos, key=lambda v: v[1])] + sorted(subs)


def files_of(kind, path):
    """What a link to path sends: [(path inside it, size)], [] if nothing. path is a
    title's folder or one under it (a season), never above (a console of games)."""
    if kind not in KINDS or len(split(path)) < KINDS[kind]["depth"]:
        return []
    folder = inside(root(kind), path)
    if not folder or not os.path.isdir(folder):
        return []
    if kind == "film":
        return film_files(folder)
    return [(n, s) for n, s in walk(folder) if wanted(kind, n)]


def folders(base, depth):
    """The folders depth levels under base, hidden ones aside, as paths inside it."""
    paths = [""]
    for _ in range(depth):
        found = []
        for path in paths:
            try:
                entries = sorted(os.scandir(os.path.join(base, path)), key=lambda e: natural(e.name))
            except OSError:
                continue
            found += [os.path.join(path, e.name) for e in entries if e.is_dir() and not e.name.startswith(".")]
        paths = found
    return paths


def parts(path, files):
    """The folders a title's files are in (a series' seasons): [{path, name, count, size}]."""
    groups = {}
    for name, size in files:
        if "/" in name:
            group = groups.setdefault(name.split("/")[0], [0, 0])
            group[0] += 1
            group[1] += size
    return [{"path": f"{path}/{name}", "name": name, "count": c, "size": s}
            for name, (c, s) in sorted(groups.items(), key=lambda g: natural(g[0]))]


def summary(kind, path):
    """A title for the admin page, or None when it has nothing to send."""
    files = files_of(kind, path)
    if not files:
        return None
    info = about(kind, path)
    return {"kind": kind, "path": path, "title": info.get("title") or path, "year": info.get("year"),
            "part": info.get("part", ""), "size": sum(s for _, s in files), "count": len(files),
            "parts": parts(path, files)}


item_cache = {}


def items(kind, now=None):
    """Every title of kind that has something to send, kept five minutes."""
    now = now or time.time()
    at, cached = item_cache.get(kind, (0, None))
    if cached is not None and now - at < 300:
        return cached
    found = [summary(kind, p) for p in folders(root(kind), KINDS[kind]["depth"])]
    item_cache[kind] = (now, [i for i in found if i])
    return item_cache[kind][1]


# ---------- what a title is ----------

arr_cache = {}


def arr_key(arr):
    try:
        return ET.parse(ARRS[arr]["config"]).findtext("ApiKey") or ""
    except (OSError, ET.ParseError):
        return ""


def arr_get(arr, path):
    sep = "&" if "?" in path else "?"
    with urllib.request.urlopen(f"{ARRS[arr]['url']}{path}{sep}apikey={arr_key(arr)}", timeout=8) as r:
        return r.read()


def arr_known(arr, now=None):
    """What Radarr or Sonarr knows, by folder name: {name: {id, title, year, overview,
    runtime}}, kept ten minutes; the last answer (or {}) when it does not answer."""
    now = now or time.time()
    at, known = arr_cache.get(arr, (0, {}))
    if now - at < 600:
        return known
    try:
        titles = json.loads(arr_get(arr, ARRS[arr]["list"]))
    except (OSError, ValueError):
        return known
    keep = ("id", "title", "year", "overview", "runtime")
    known = {os.path.basename(t["path"]): {k: t.get(k) for k in keep} for t in titles if t.get("path")}
    arr_cache[arr] = (now, known)
    return known


def guess(name):
    """A folder's name as a title and a year: tags in brackets dropped, "(2009)" kept apart."""
    clean = re.sub(r"\s*\[[^\]]*\]\s*", " ", name).strip() or name
    m = re.match(r"^(.*?)\s*\((\d{4})\)$", clean)
    return {"title": m.group(1) if m else clean, "year": int(m.group(2)) if m else None}


def about(kind, path):
    """What path is: Radarr's or Sonarr's word on its title, else its folder's name;
    part is where in the title it is (a season), or the console of a game."""
    names, depth = split(path), KINDS[kind]["depth"]
    arr = KINDS[kind]["arr"]
    known = arr_known(arr).get(names[depth - 1]) if arr else None
    info = dict(known) if known else guess(names[depth - 1])
    info["part"] = " · ".join(names[:depth - 1] + names[depth:])
    return info


def titled(info):
    return ", ".join(x for x in (info.get("title"), info.get("part")) if x)


def first_page(book):
    """The cover of a comic book or an epub (both zips): the picture named cover, else the
    first one, as (bytes, type); None if it has none."""
    try:
        with zipfile.ZipFile(book) as z:
            pictures = (n for n in z.namelist() if os.path.splitext(n)[1].lower() in PAGES)
            pages = sorted(pictures, key=lambda n: ("cover" not in n.lower(), natural(n)))
            return (z.read(pages[0]), PAGES[os.path.splitext(pages[0])[1].lower()]) if pages else None
    except (OSError, zipfile.BadZipFile):
        return None


def poster(kind, path):
    """The poster of what path sends: (bytes, type), or None. Radarr's or Sonarr's,
    else a manga's first page."""
    names = split(path)
    if kind not in KINDS or len(names) < KINDS[kind]["depth"]:
        return None
    arr = KINDS[kind]["arr"]
    known = arr_known(arr).get(names[KINDS[kind]["depth"] - 1]) if arr else None
    if known:
        try:
            return arr_get(arr, f"/api/v3/mediacover/{known['id']}/poster-500.jpg"), "image/jpeg"
        except OSError:
            return None
    books = [n for n, _ in files_of(kind, path) if n.lower().endswith((".cbz", ".epub"))]
    return first_page(inside(root(kind), path, books[0])) if books else None


# ---------- the apps ----------

app_cache = {"at": 0, "apps": []}


def published(path=None):
    """The running containers and their published TCP ports: [(name, [ports])]."""
    try:
        with open(path or SERVICES) as f:
            containers = json.load(f)
    except (OSError, ValueError):
        return []
    out = []
    for c in containers if isinstance(containers, list) else []:
        ports = list(dict.fromkeys(PUBLISHED.findall(c.get("ports") or "")))
        if c.get("state") == "running" and ports and c.get("name") not in HIDE:
            out.append((c["name"], [int(p) for p in ports]))
    return out


def answers(port):
    """Whether something speaks HTTP on that port of the host."""
    conn = http.client.HTTPConnection(HOST, port, timeout=2)
    try:
        conn.request("GET", "/")
        conn.getresponse()
        return True
    except (OSError, http.client.HTTPException):
        return False
    finally:
        conn.close()


def label(name):
    return LABELS.get(name) or " ".join(w.capitalize() for w in re.split(r"[-_]", name))


def apps(now=None):
    """The apps a link can open: [{name, title, port}], each container's first published
    port that answers HTTP. Kept a minute: asking every port takes up to two seconds."""
    now = now or time.time()
    if now - app_cache["at"] < 60:
        return app_cache["apps"]
    found = {}

    def probe(name, ports):
        port = next((p for p in ports if answers(p)), None)
        if port:
            found[name] = {"name": name, "title": label(name), "port": port}

    threads = [threading.Thread(target=probe, args=c) for c in published()]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    app_cache.update(at=now, apps=sorted(found.values(), key=lambda a: a["title"].lower()))
    return app_cache["apps"]


icon_cache = {}


def fetch(url):
    """(final address, type, body) of url, redirects followed. OSError when it fails."""
    with urllib.request.urlopen(url, timeout=3) as r:
        return r.geturl(), r.headers.get_content_type(), r.read(2_000_000)


def icon_hrefs(page):
    """The icons a page names, the big ones (apple-touch-icon) first, then /favicon.ico."""
    tags = sorted(ICON_TAG.findall(page), key=lambda t: "apple-touch" not in t.lower())
    return [m.group(1) for m in map(HREF.search, tags) if m] + ["/favicon.ico"]


def first_image(urls):
    for url in urls:
        try:
            _, kind, data = fetch(url)
        except (OSError, ValueError):
            continue
        ico = url.split("?")[0].endswith(".ico") and kind == "application/octet-stream"
        if data and (kind.startswith("image/") or ico):
            return data, "image/x-icon" if ico else kind
    return None


def icon(port, now=None):
    """An app's icon, the one its home page names: (bytes, type) or None; kept an hour."""
    now = now or time.time()
    if port in icon_cache and now - icon_cache[port][0] < 3600:
        return icon_cache[port][1]
    try:
        where, _, page = fetch(f"http://{HOST}:{port}/")
        found = first_image(urljoin(where, h) for h in icon_hrefs(page.decode("utf-8", "replace")))
    except (OSError, ValueError):
        found = None
    icon_cache[port] = (now, found)
    return found


# ---------- the links ----------


def load(path=None):
    """The links, those made before Portkey sent more than films brought up to date."""
    try:
        with open(path or STATE) as f:
            links = json.load(f)
    except (OSError, ValueError):
        return {}
    for link in links.values():
        if "kind" not in link:
            film = link.pop("film", "")
            link.update(kind="film", path=film, title=guess(film)["title"])
    return links


def save(links, path=None):
    path = path or STATE
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(links, f, indent=1)
    os.replace(tmp, path)


def prune(links, now=None):
    """The links still alive."""
    now = now or time.time()
    return {t: l for t, l in links.items() if l["expires"] > now}


def aimed(kind, path):
    """What a new link to path holds besides its times. ValueError if there is no such thing."""
    if kind == "invite":
        name = path.strip()[:64] if isinstance(path, str) else ""
        if not name:
            raise ValueError("pour qui est l'invitation ?")
        return {"kind": "invite", "path": name, "title": f"Invitation · {name}", "device": None}
    if kind == "app":
        app = next((a for a in apps() if a["name"] == path), None)
        if not app:
            raise ValueError("app introuvable ou arrêtée")
        return {"kind": "app", "path": path, "port": app["port"], "title": app["title"]}
    if not files_of(kind, path):
        raise ValueError("rien à envoyer ici")
    return {"kind": kind, "path": path, "title": titled(about(kind, path))}


def create(kind, path, hours, state=None, now=None):
    """A new link to path (a title of kind, or an app's name) for hours: its token.
    ValueError if either is wrong."""
    if isinstance(hours, bool) or not isinstance(hours, (int, float)) or not 0 < hours <= MAX_HOURS:
        raise ValueError("durée invalide")
    link = aimed(kind, path)
    now = now or time.time()
    token = secrets.token_urlsafe(24)
    with lock:
        links = prune(load(state), now)
        links[token] = dict(link, created=now, expires=now + hours * 3600, downloads=0)
        save(links, state)
    return token


def withdraw(token, path=None):
    with lock:
        links = load(path)
        gone = links.pop(token, None)
        save(links, path)
    return gone is not None


def alive(token, path=None, now=None):
    link = load(path).get(token)
    return link if link and link["expires"] > (now or time.time()) else None


def notify(title, body, to="admins"):
    """A notification to the app's iPhones through the devices service (NOTIFY_URL), in the
    background; nothing without it or while it does not answer."""
    if not NOTIFY:
        return

    def send():
        request = urllib.request.Request(NOTIFY, json.dumps({"title": title, "body": body, "to": to}).encode(),
                                         {"Content-Type": "application/json"}, method="POST")
        try:
            urllib.request.urlopen(request, timeout=5).close()
        except OSError as e:
            print(f"notify: {e}", flush=True)

    threading.Thread(target=send, daemon=True).start()


def received(token, device, path=None):
    """Keeps the iPhone an invitation's profile answered with; the admins hear of a new one."""
    with lock:
        links = load(path)
        if token not in links:
            return
        new = (links[token].get("device") or {}).get("udid") != device.get("udid")
        links[token]["device"] = device
        save(links, path)
    if new:
        notify(f"{links[token]['path']} attend l'app", "Son iPhone est enregistré : envoie-lui l'app depuis Portkey.")


def building(token, build, path=None):
    """Keeps where an invitation's build stands; the admins hear when it ends."""
    with lock:
        links = load(path)
        if token not in links:
            return
        before = (links[token].get("build") or {}).get("state")
        links[token]["build"] = build
        save(links, path)
    name = links[token]["path"]
    if before == "running" and build.get("state") == "done":
        notify(f"L'app de {name} est prête", "Il peut l'installer depuis son invitation.")
    elif before == "running" and build.get("state") == "failed":
        notify(f"L'app de {name} n'a pas pu être construite", build.get("why") or "Relance-la depuis Portkey.")


def follow_builds(path=None, follow=builds.follow):
    """Looks again at the builds under way: the invitations' ones, and a new version's."""
    for token, link in prune(load(path)).items():
        build = link.get("build") or {}
        if build.get("state") == "running":
            building(token, follow(build), path)
    current = release()
    if current.get("state") == "running":
        releasing(follow(current))


def release(path=None):
    """Where the last "Publier une nouvelle version" stands, {} before the first."""
    try:
        with open(path or RELEASE) as f:
            build = json.load(f)
    except (OSError, ValueError):
        return {}
    return build if isinstance(build, dict) else {}


def releasing(build, path=None):
    """Keeps where a new version's build stands; once there, every iPhone hears of it."""
    with lock:
        before = release(path).get("state")
        save(build, path or RELEASE)
    if before != "running":
        return
    if build.get("state") == "done":
        short = (app_build() or {}).get("short", "")
        notify(f"Nouvelle version de l'app {short}".strip(), "Ouvre l'app pour l'installer.", "all")
    elif build.get("state") == "failed":
        notify("La nouvelle version n'a pas pu être construite", build.get("why") or "Relance-la depuis Portkey.")


def app_build():
    """The app's build in the app folder, for the admin page: its number and name, or None."""
    info = invites.build()
    return {"version": str(info.get("version", "")), "short": str(info.get("short", ""))} if info else None


def counted(token, path=None):
    with lock:
        links = load(path)
        if token in links:
            links[token]["downloads"] += 1
            save(links, path)


def listing(path=None, now=None):
    """The live links for the admin page, newest first."""
    links = prune(load(path), now)
    rows = [dict(l, token=t) for t, l in links.items()]
    return sorted(rows, key=lambda l: -l["created"])


def address(url=None):
    """The tunnel's public address (https://…trycloudflare.com), or "" while it has none."""
    try:
        with urllib.request.urlopen(url or TUNNEL, timeout=3) as r:
            host = json.load(r).get("hostname", "")
    except (OSError, ValueError):
        return ""
    return "https://" + host if host else ""


# ---------- serving a file ----------


def byte_range(header, size):
    """(start, end) asked by a Range header, None for the whole file, "bad" if unservable."""
    if not header:
        return None
    m = re.match(r"^bytes=(\d*)-(\d*)$", header.strip())
    if not m or m.groups() == ("", ""):
        return "bad"
    first, last = m.groups()
    if first == "":
        start, end = max(size - int(last), 0), size - 1
    else:
        start, end = int(first), min(int(last), size - 1) if last else size - 1
    return (start, end) if start <= end < size else "bad"


def send_file(handler, path, name, head=False, whole=lambda: None):
    """Sends path as an attachment named name, honouring Range; calls whole() before
    sending it from its first byte (not for a resume nor a HEAD)."""
    size = os.path.getsize(path)
    asked = byte_range(handler.headers.get("Range"), size)
    if asked == "bad":
        handler.send_response(416)
        handler.send_header("Content-Range", f"bytes */{size}")
        handler.end_headers()
        return
    start, end = asked or (0, size - 1)
    handler.send_response(206 if asked else 200)
    if asked:
        handler.send_header("Content-Range", f"bytes {start}-{end}/{size}")
    handler.send_header("Content-Type", "application/octet-stream")
    handler.send_header("Content-Length", str(end - start + 1))
    handler.send_header("Accept-Ranges", "bytes")
    handler.send_header("Content-Disposition", f"attachment; filename*=UTF-8''{quote(name)}")
    handler.end_headers()
    if head:
        return
    if start == 0:
        whole()
    copy(handler.wfile, path, start, end - start + 1)


def copy(out, path, start, length):
    with open(path, "rb") as f:
        f.seek(start)
        while length > 0:
            chunk = f.read(min(CHUNK, length))
            if not chunk:
                return
            out.write(chunk)
            length -= len(chunk)


# ---------- passing a browser through to an app ----------


def without_portkey(cookie):
    """A Cookie header with Portkey's own cookie taken out."""
    kept = [c.strip() for c in cookie.split(";") if c.strip() and c.strip().split("=")[0] != COOKIE]
    return "; ".join(kept)


def onward(headers, client, upgrade=False):
    """The headers passed to the app: the hop-by-hop ones and Portkey's cookie taken out
    (kept for a websocket's upgrade), who asked and through what added."""
    out = [(k, v) for k, v in headers.items() if k.lower() not in HOPS and k.lower() != "cookie"]
    cookie = without_portkey(headers.get("Cookie", ""))
    if cookie:
        out.append(("Cookie", cookie))
    if upgrade:
        out += [("Connection", "Upgrade"), ("Upgrade", headers.get("Upgrade", ""))]
    return out + [("X-Forwarded-For", client), ("X-Forwarded-Proto", "https"),
                  ("X-Forwarded-Host", headers.get("Host", ""))]


def backward(headers, host):
    """The app's answer headers passed back: its redirects to itself in plain http
    turned to the tunnel's https."""
    out = []
    for k, v in headers:
        if k.lower() in HOPS:
            continue
        if k.lower() == "location" and host and v.startswith(f"http://{host}"):
            v = "https://" + v[len("http://"):]
        out.append((k, v))
    return out


def pipe(a, b, idle=600):
    """Passes bytes both ways between two sockets until one closes or both stay idle."""
    while True:
        ready = select.select([a, b], [], [], idle)[0]
        if not ready:
            return
        for s in ready:
            data = s.recv(65536)
            if not data:
                return
            (b if s is a else a).sendall(data)


def proxy(handler, link):
    """Passes the handler's request to the link's app and its answer back."""
    port = link["port"]
    client = handler.headers.get("Cf-Connecting-Ip") or handler.client_address[0]
    if handler.headers.get("Upgrade", "").lower() == "websocket":
        return upgrade(handler, port, onward(handler.headers, client, upgrade=True))
    length = int(handler.headers.get("Content-Length") or 0)
    body = handler.rfile.read(length) if length else None
    conn = http.client.HTTPConnection(HOST, port, timeout=300)
    try:
        conn.putrequest(handler.command, handler.path, skip_host=True, skip_accept_encoding=True)
        for k, v in onward(handler.headers, client):
            conn.putheader(k, v)
        conn.endheaders(body)
        answer = conn.getresponse()
    except (OSError, http.client.HTTPException):
        conn.close()
        return handler.text(502, "L'app ne répond pas pour l'instant.", handler.command == "HEAD")
    relay(handler, answer)
    conn.close()


def relay(handler, answer):
    """Sends the app's answer back as it comes."""
    handler.send_response(answer.status, answer.reason)
    for k, v in backward(answer.getheaders(), handler.headers.get("Host", "")):
        handler.send_header(k, v)
    handler.end_headers()
    if handler.command == "HEAD":
        return
    try:
        while chunk := answer.read1(CHUNK):
            handler.wfile.write(chunk)
    except OSError:
        pass  # the browser went away


def upgrade(handler, port, headers):
    """A websocket: the request goes to the app as it came, then bytes go both ways."""
    try:
        app = socket.create_connection((HOST, port), timeout=10)
    except OSError:
        return handler.text(502, "L'app ne répond pas pour l'instant.")
    lines = [f"{handler.command} {handler.path} HTTP/1.1"] + [f"{k}: {v}" for k, v in headers]
    try:
        app.sendall(("\r\n".join(lines) + "\r\n\r\n").encode("latin-1"))
        app.settimeout(None)
        pipe(handler.connection, app)
    except OSError:
        pass
    finally:
        app.close()
        handler.close_connection = True


# ---------- pages ----------


def human(size):
    for unit in ("o", "Ko", "Mo", "Go"):
        if size < 1024 or unit == "Go":
            return f"{size:.0f} {unit}" if unit == "o" else f"{size:.1f} {unit}".replace(".", ",")
        size /= 1024


def page(name):
    with open(os.path.join(HERE, name), encoding="utf-8") as f:
        return f.read()


def duration(minutes):
    if not minutes:
        return ""
    return f"{minutes // 60} h {minutes % 60:02d}" if minutes >= 60 else f"{minutes} min"


def file_list(token, files, first):
    """The files of a link from the first-th, each under the folder it is in."""
    rows, folder = [], None
    for i, (name, size) in enumerate(files[first:], first):
        here, _, base = name.rpartition("/")
        if here != folder and here:
            rows.append(f'<li class="in">{html.escape(here)}</li>')
        folder = here
        rows.append(f'<li><a href="/d/{token}/{i}" download>{html.escape(base)}</a> <span>{human(size)}</span></li>')
    return f'<ul class="files">{"".join(rows)}</ul>' if rows else ""


def wording(kind, files):
    """The landing page's words for what it sends: one video and its subtitles, or a
    few files to take one by one or all at once."""
    size = human(sum(s for _, s in files))
    if kind == "film" or len(files) == 1:
        ext = os.path.splitext(files[0][0])[1].lstrip(".")
        return {"button": "Télécharger le film" if kind == "film" else "Télécharger",
                "weight": f"{human(files[0][1])}, un seul fichier {ext}", "first": 1, "label": "Sous-titres",
                "after": "Le fichier arrive dans tes téléchargements. Si ça coupe, relance-le depuis le navigateur&nbsp;: il reprendra où il s'était arrêté.",
                "all": ""}
    return {"button": "Tout télécharger", "weight": f"{len(files)} fichiers, {size} en tout", "first": 0,
            "label": "Les fichiers, un par un",
            "after": "Les fichiers arrivent un par un dans tes téléchargements&nbsp;; le navigateur peut demander d'en autoriser plusieurs. Si l'un coupe, relance-le depuis la liste&nbsp;: il reprendra où il s'était arrêté.",
            "all": "data-all"}


def landing(token, link, files):
    """The page a link opens: what it sends, its poster, its size, until when, its files."""
    info = about(link["kind"], link["path"])
    words = wording(link["kind"], files)
    facts = [str(x) for x in (info.get("part"), info.get("year"), duration(info.get("runtime"))) if x]
    listed = file_list(token, files, words["first"])
    fields = {
        "title": html.escape(info.get("title") or link["path"]),
        "facts": html.escape(", ".join(facts)),
        "overview": html.escape(info.get("overview") or ""),
        "button": words["button"],
        "weight": html.escape(words["weight"]),
        "after": words["after"],
        "all": words["all"],
        "until": str(int(link["expires"])),
        "href": f"/d/{token}/0",
        "poster": f"/d/{token}/poster",
        "files": listed,
        "label": words["label"],
        "hasfiles": "" if listed else "hidden",
        "open": "open" if words["all"] and len(files) <= 40 else "",
    }
    out = page("landing.html")
    for key, value in fields.items():
        out = out.replace("{{" + key + "}}", value)
    return out


def status(now=None):
    """The hub card's view: the live links, the downloads, the apps, the tunnel, and the
    invitations waiting for their app (the home page's banner for admins)."""
    links = listing(now=now)
    return {
        "tunnel": bool(address()),
        "apps": len(apps()),
        "downloads": sum(l["downloads"] for l in links),
        "links": [{k: l[k] for k in ("kind", "title", "expires", "downloads")} for l in links],
        "waiting": waiting(links, invites.build()),
    }


def waiting(links, info):
    """The invitations whose iPhone is registered but the app built is not for it yet: who,
    and where its build stands ("" when none was started)."""
    return [{"name": l["path"], "build": (l.get("build") or {}).get("state", "")} for l in links
            if l["kind"] == "invite" and l.get("device") and not invites.installable(l, info)]


# ---------- the public door ----------


class Public(BaseHTTPRequestHandler):
    statics = ("/_portkey/",)

    def do_GET(self):
        self.answer()

    do_HEAD = do_POST = do_PUT = do_PATCH = do_DELETE = do_OPTIONS = do_GET

    def answer(self):
        head = self.command == "HEAD"
        path = self.path.split("?")[0]
        invite = invites.ROUTE.match(path)
        link = alive(invite.group(1)) if invite else None
        if link and link["kind"] == "invite":
            return self.invited(invite.group(1), invite.group(2), link, head)
        update = invites.UPDATE.match(path)
        if update and self.command in ("GET", "HEAD"):
            return self.updated(update.group(1), update.group(2), head)
        if self.command in ("GET", "HEAD"):
            m = LINK.match(path)
            link = alive(m.group(2)) if m else None
            if link:
                return self.opened(m.groups(), link, head)
            if self.asset(path, head):
                return
        session = self.session()
        if session:
            return proxy(self, session)
        self.text(404, NOWHERE, head)

    def asset(self, path, head=False):
        """Serves Portkey's own files (its boot, the fonts) when path names one of them."""
        prefix = next((p for p in self.statics if path.startswith(p)), None)
        if prefix:
            self.static(path[len(prefix):], head)
        return bool(prefix)

    def session(self):
        """The app link whose cookie the browser brings, while it lives."""
        try:
            morsel = SimpleCookie(self.headers.get("Cookie", "")).get(COOKIE)
        except CookieError:
            return None
        link = alive(morsel.value) if morsel else None
        return link if link and link["kind"] == "app" else None

    def opened(self, groups, link, head):
        door, token, what = groups
        if door == "a":
            return self.enter(token, link) if link["kind"] == "app" and what is None else self.text(404, NOWHERE, head)
        files = files_of(link["kind"], link["path"]) if link["kind"] != "app" else []
        if not files:
            return self.text(404, NOWHERE, head)
        if what is None:
            return self.text(200, landing(token, link, files), head, "text/html")
        if what == "poster":
            return self.image(poster(link["kind"], link["path"]), head)
        self.file(token, link, files, int(what), head)

    def invited(self, token, what, link, head):
        """An invitation: its page, the profile, the iPhone's answer, the app."""
        base = "https://" + self.headers.get("Host", "")
        info = invites.build()
        if what == "udid" and self.command == "POST":
            return self.registered(token, base)
        if self.command not in ("GET", "HEAD"):
            return self.text(404, NOWHERE, head)
        if what is None:
            return self.text(200, invites.page(token, link, info, base), head, "text/html")
        if what == "profile.mobileconfig":
            return self.send(200, invites.profile(token, base), "application/x-apple-aspen-config", head)
        if not invites.installable(link, info):
            return self.text(404, NOWHERE, head)
        if what == "manifest.plist":
            return self.send(200, invites.manifest(f"{base}/i/{token}/app.ipa", info), "text/xml", head)
        counted(token)
        send_file(self, os.path.join(invites.APP_DIR, "app.ipa"), "Media Server.ipa", head)

    def updated(self, token, what, head):
        """An installed app's update: the manifest, then the ipa, while the build is the one
        the token was made for."""
        info = invites.build()
        if not info or not hmac.compare_digest(token, invites.update_token(info)):
            return self.text(404, NOWHERE, head)
        if what == "manifest.plist":
            base = "https://" + self.headers.get("Host", "")
            return self.send(200, invites.manifest(f"{base}/u/{token}/app.ipa", info), "text/xml", head)
        send_file(self, os.path.join(invites.APP_DIR, "app.ipa"), "Media Server.ipa", head)

    def registered(self, token, base):
        """iOS's answer to the profile: the iPhone is kept, Safari goes back to the page."""
        reply = self.body_of_request(invites.MAX_REPLY)
        device = invites.device_from(reply)
        print(f"invite {token[:6]}: iOS answered {len(reply)} bytes "
              f"({self.headers.get('Content-Type')}, {self.headers.get('Transfer-Encoding') or 'length'}), "
              f"{'an iPhone' if device else 'no iPhone in it'}", flush=True)
        if not device:
            return self.text(400, "Cet iPhone n'a pas pu être enregistré.")
        received(token, device)
        self.send_response(301)
        self.send_header("Location", f"{base}/i/{token}")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def body_of_request(self, limit):
        """The request's body, sent with its length or in chunks (iOS's profile answers may)."""
        if "chunked" not in self.headers.get("Transfer-Encoding", "").lower():
            return self.rfile.read(min(int(self.headers.get("Content-Length") or 0), limit))
        body = b""
        while len(body) < limit:
            size = int(self.rfile.readline().split(b";")[0].strip() or b"0", 16)
            if size == 0:
                break
            body += self.rfile.read(size)
            self.rfile.readline()
        return body[:limit]

    def enter(self, token, link):
        """An app link opened: the cookie that lets the browser through, then the app."""
        counted(token)
        self.send_response(303)
        self.send_header("Location", "/")
        self.send_header("Set-Cookie", f"{COOKIE}={token}; Path=/; Max-Age={max(0, int(link['expires'] - time.time()))}; HttpOnly; Secure; SameSite=Lax")
        self.send_header("Content-Length", "0")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()

    def file(self, token, link, files, n, head):
        if n >= len(files):
            return self.text(404, "Ce fichier n'existe pas.", head)
        name = files[n][0]
        subtitle = name.lower().endswith(SUBS)
        whole = (lambda: None) if subtitle else (lambda: counted(token))
        send_file(self, inside(root(link["kind"]), link["path"], name), os.path.basename(name), head, whole)

    def static(self, name, head=False):
        folder, kind = STATIC.get(name, (None, None))
        try:
            with open(os.path.join(folder, name), "rb") as f:
                data = f.read()
        except (OSError, TypeError):
            return self.text(404, "not found", head)
        self.send(200, data, kind, head, "public, max-age=86400")

    def image(self, found, head=False):
        if not found:
            return self.text(404, "pas d'affiche", head)
        self.send(200, found[0], found[1], head, "public, max-age=86400")

    def text(self, code, body, head=False, kind="text/plain"):
        self.send(code, body.encode(), kind + "; charset=utf-8", head)

    def send(self, code, data, kind, head=False, cache="no-store"):
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", cache)
        self.end_headers()
        if not head:
            self.wfile.write(data)

    def log_message(self, fmt, *args):
        pass  # the tokens stay out of the logs


# ---------- the admin door ----------


class Admin(Public):
    statics = ("/_portkey/", "/static/")

    def do_GET(self):
        url = urlsplit(self.path)
        query = parse_qs(url.query)
        routes = {
            "/": lambda: self.text(200, page("admin.html"), kind="text/html"),
            "/api/kinds": lambda: self.json(kinds()),
            "/api/items": lambda: self.json(items(query["kind"][0]) if query.get("kind", [""])[0] in KINDS else []),
            "/api/apps": lambda: self.json(apps()),
            "/api/links": lambda: self.json({"address": address(), "hours": HOURS, "links": listing(),
                                             "builds": builds.ready(), "release": release(), "app": app_build()}),
            "/api/app.json": self.app_update,
            "/api/status.json": lambda: self.json(status(), cors=True),
        }
        if url.path in routes:
            return routes[url.path]()
        if url.path.startswith("/icon/"):
            app = next((a for a in apps() if a["name"] == unquote(url.path[len("/icon/"):])), None)
            return self.image(icon(app["port"]) if app else None)
        if url.path.startswith("/poster/"):
            kind, _, path = unquote(url.path[len("/poster/"):]).partition("/")
            return self.image(poster(kind, path))
        if not self.asset(url.path):
            self.text(404, "not found")

    def do_POST(self):
        m = re.match(r"^/api/links/([A-Za-z0-9_-]+)/build$", self.path)
        if m:
            return self.build(m.group(1))
        if self.path == "/api/release":
            return self.publish()
        if self.path != "/api/links":
            return self.text(404, "not found")
        try:
            asked = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
            kind = asked.get("kind", "film")
            token = create(kind, asked.get("path") or asked.get("film", ""), asked.get("hours"))
        except (ValueError, AttributeError, TypeError) as e:
            return self.json({"error": str(e)}, 400)
        self.json({"token": token}, 201)

    def build(self, token):
        """"Envoyer l'app": the invitation's iPhone registered and the app built for it."""
        link = alive(token)
        if not link or link["kind"] != "invite" or not builds.ready():
            return self.json({"error": "pas d'invitation à construire ici"}, 404)
        try:
            build = builds.start(token, link)
        except (ValueError, OSError) as e:
            return self.json({"error": str(e)}, 400)
        building(token, build)
        self.json(build, 202)

    def publish(self):
        """"Publier une nouvelle version": the app built again for the iPhones registered."""
        if not builds.ready():
            return self.json({"error": "ni le Mac ni GitHub ne sont configurés"}, 404)
        if release().get("state") == "running":
            return self.json({"error": "une version est déjà en construction"}, 409)
        try:
            build = builds.release()
        except (ValueError, OSError) as e:
            return self.json({"error": str(e)}, 400)
        releasing(build)
        self.json(build, 202)

    def app_update(self):
        """The newest build, for the installed apps (contract "updates"), reached through the
        home page's /portkey/app.json; 404 without a build."""
        info = invites.build()
        if not info:
            return self.json({"error": "pas d'app ici"}, 404)
        self.json(invites.update(info, address()))

    def do_DELETE(self):
        m = re.match(r"^/api/links/([A-Za-z0-9_-]+)$", self.path)
        gone = bool(m) and withdraw(m.group(1))
        self.json({"withdrawn": gone}, 200 if gone else 404)

    def do_HEAD(self):
        self.text(404, "not found", head=True)

    def do_PUT(self):
        self.text(404, "not found")

    do_PATCH = do_OPTIONS = do_PUT

    def json(self, data, code=200, cors=False):
        if cors:
            self.cors = True
        self.text(code, json.dumps(data), kind="application/json")

    def end_headers(self):
        if getattr(self, "cors", False):
            self.send_header("Access-Control-Allow-Origin", "*")
        super().end_headers()


def watch_builds():
    while True:
        time.sleep(builds.EVERY)
        try:
            follow_builds()
        except Exception as e:  # a look that fails is tried again at the next one
            print(f"builds: {e}")


def main():
    if builds.ready():
        threading.Thread(target=watch_builds, daemon=True).start()
    for port, handler in ((PUBLIC_PORT, Public), (ADMIN_PORT, Admin)):
        server = ThreadingHTTPServer(("0.0.0.0", port), handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        print(f"{handler.__name__.lower()} door on :{port}")
    threading.Event().wait()


if __name__ == "__main__":
    main()
