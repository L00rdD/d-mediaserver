"""portkey: a link to download a film of the library, to send to anyone. On the home
network (ADMIN_PORT) a page lists the films: pick one and how long the link lasts, and
portkey gives an address on trycloudflare.com that downloads it from anywhere, with no
Jellyfin account, until it expires or is withdrawn.

Two doors. The admin one (ADMIN_PORT, published on the Pi) makes and withdraws links.
The public one (PUBLIC_PORT, reached only by the Cloudflare tunnel, never published)
answers /d/<token> with a small page naming the film, and /d/<token>/<n> with its files:
the video, then its subtitles. Anything else is a 404. Downloads resume (HTTP Range).

The tunnel's address changes when the tunnel restarts: the links keep their token and
the admin page shows them under the new address.
Radarr gives the films their title, summary and poster (its API key read from its
config); without it they keep their folder's name. The hub's card reads
/api/status.json on the admin door.
Standard library only. Links are kept in STATE (a JSON file)."""

import html
import json
import xml.etree.ElementTree as ET
import os
import re
import secrets
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import quote, unquote

MOVIES = os.environ.get("PORTKEY_MOVIES", "/data/movies")
STATE = os.environ.get("PORTKEY_STATE", "/state/links.json")
ADMIN_PORT = int(os.environ.get("PORTKEY_ADMIN_PORT", "8589"))
PUBLIC_PORT = int(os.environ.get("PORTKEY_PUBLIC_PORT", "8590"))
# cloudflared's metrics server says the quick tunnel's address on /quicktunnel
TUNNEL = os.environ.get("PORTKEY_TUNNEL", "http://portkey-tunnel:2000/quicktunnel")
HOURS = (6, 24, 48, 168)  # what the admin page offers; 168 = a week
MAX_HOURS = 24 * 30
VIDEO = (".mkv", ".mp4", ".avi", ".m4v", ".mov", ".webm", ".ts")
SUBS = (".srt", ".ass", ".ssa", ".sub", ".vtt")
CHUNK = 1 << 20
TOKEN = re.compile(r"^/d/([A-Za-z0-9_-]{20,64})(?:/(\d+|poster))?/?$")
# Radarr gives each film its title, year, summary and poster
RADARR = os.environ.get("RADARR_URL", "http://radarr:7878")
RADARR_CONFIG = os.environ.get("RADARR_CONFIG", "/config/radarr/config.xml")
HERE = os.path.dirname(os.path.abspath(__file__))
FONTS = os.environ.get("PORTKEY_FONTS", "/theme/fonts")  # the hub's kit, for the public page
STATIC = {  # what both doors serve besides the links: name -> (folder, type)
    "portkey.svg": (HERE, "image/svg+xml"),
    "cinzel.woff2": (FONTS, "font/woff2"),
    "cormorant-garamond.woff2": (FONTS, "font/woff2"),
    "cormorant-garamond-italic.woff2": (FONTS, "font/woff2"),
}

lock = threading.Lock()


# ---------- the library ----------


def inside(root, *parts):
    """The path of parts under root, or None when it would leave root."""
    path = os.path.realpath(os.path.join(root, *parts))
    base = os.path.realpath(root)
    return path if os.path.commonpath([path, base]) == base and path != base else None


def files_of(film, root=None):
    """The film's video (its biggest), then its subtitles: [(name, size)], [] if none."""
    folder = inside(root or MOVIES, film)
    if not folder or not os.path.isdir(folder):
        return []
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


def films(root=None):
    """Every film with a video: [{name, size}], by name."""
    root = root or MOVIES
    out = []
    for entry in sorted(os.scandir(root), key=lambda e: e.name.lower()):
        if entry.name.startswith(".") or not entry.is_dir():
            continue
        found = files_of(entry.name, root)
        if found:
            out.append({"name": entry.name, "size": found[0][1]})
    return out


# ---------- the links ----------


def load(path=None):
    try:
        with open(path or STATE) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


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


def create(film, hours, path=None, now=None):
    """A new link to film for hours: its token. ValueError if either is wrong."""
    if not files_of(film):
        raise ValueError("film inconnu")
    if not isinstance(hours, (int, float)) or not 0 < hours <= MAX_HOURS:
        raise ValueError("durée invalide")
    now = now or time.time()
    token = secrets.token_urlsafe(24)
    with lock:
        links = prune(load(path), now)
        links[token] = {"film": film, "created": now, "expires": now + hours * 3600, "downloads": 0}
        save(links, path)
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


# ---------- Radarr ----------

radarr_cache = {"at": 0, "films": {}}


def radarr_key(path=None):
    try:
        return ET.parse(path or RADARR_CONFIG).findtext("ApiKey") or ""
    except (OSError, ET.ParseError):
        return ""


def radarr_get(path, key):
    sep = "&" if "?" in path else "?"
    with urllib.request.urlopen(f"{RADARR}{path}{sep}apikey={key}", timeout=8) as r:
        return r.read()


def radarr_films(now=None):
    """Radarr's films by folder name: {name: {id, title, year, overview, runtime}}, kept
    ten minutes; {} when Radarr does not answer."""
    now = now or time.time()
    if now - radarr_cache["at"] < 600:
        return radarr_cache["films"]
    try:
        movies = json.loads(radarr_get("/api/v3/movie", radarr_key()))
    except (OSError, ValueError):
        return radarr_cache["films"]
    keep = ("id", "title", "year", "overview", "runtime")
    radarr_cache["films"] = {os.path.basename(m["path"]): {k: m.get(k) for k in keep} for m in movies if m.get("path")}
    radarr_cache["at"] = now
    return radarr_cache["films"]


def about(film):
    """What Radarr knows of film, else its folder name split into title and year."""
    known = radarr_films().get(film)
    if known:
        return known
    m = re.match(r"^(.*?)\s*\((\d{4})\)$", film)
    return {"title": m.group(1) if m else film, "year": int(m.group(2)) if m else None}


def poster(film):
    """The film's poster (JPEG bytes) from Radarr, or None."""
    known = radarr_films().get(film)
    if not known:
        return None
    try:
        return radarr_get(f"/api/v3/mediacover/{known['id']}/poster-500.jpg", radarr_key())
    except OSError:
        return None


def catalogue():
    """The films for the admin page, with Radarr's title and year."""
    out = []
    for f in films():
        info = about(f["name"])
        out.append(dict(f, title=info.get("title") or f["name"], year=info.get("year")))
    return out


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


def landing(token, link, files):
    """The page a link opens: the film, its poster, its size, until when, its files."""
    info = about(link["film"])
    video = files[0]
    facts = [str(x) for x in (info.get("year"), duration(info.get("runtime"))) if x]
    subs = "".join(
        f'<li><a href="/d/{token}/{i}" download>{html.escape(n)}</a> <span>{human(s)}</span></li>'
        for i, (n, s) in enumerate(files[1:], 1)
    )
    fields = {
        "title": html.escape(info.get("title") or link["film"]),
        "facts": html.escape(", ".join(facts)),
        "overview": html.escape(info.get("overview") or ""),
        "size": human(video[1]),
        "kind": html.escape(os.path.splitext(video[0])[1].lstrip(".")),
        "until": str(int(link["expires"])),
        "href": f"/d/{token}/0",
        "poster": f"/d/{token}/poster",
        "subs": f'<ul class="subs">{subs}</ul>' if subs else "",
        "hassubs": "" if subs else "hidden",
    }
    out = page("landing.html")
    for key, value in fields.items():
        out = out.replace("{{" + key + "}}", value)
    return out


def status(now=None):
    """The hub card's view: the live links, the downloads, the films, the tunnel."""
    links = listing(now=now)
    return {
        "tunnel": bool(address()),
        "films": len(films()),
        "downloads": sum(l["downloads"] for l in links),
        "links": [{k: l[k] for k in ("film", "expires", "downloads")} for l in links],
    }


# ---------- the public door ----------


class Public(BaseHTTPRequestHandler):
    def do_GET(self):
        self.answer(head=False)

    def do_HEAD(self):
        self.answer(head=True)

    def answer(self, head):
        path = self.path.split("?")[0]
        if path.startswith("/static/"):
            return self.static(path[len("/static/"):], head)
        m = TOKEN.match(path)
        link = alive(m.group(1)) if m else None
        files = files_of(link["film"]) if link else []
        if not files:
            return self.text(404, "Ce lien n'existe pas ou a expiré.", head)
        what = m.group(2)
        if what is None:
            return self.text(200, landing(m.group(1), link, files), head, "text/html")
        if what == "poster":
            return self.image(poster(link["film"]), head)
        self.file(m.group(1), link, files, int(what), head)

    def file(self, token, link, files, n, head):
        if n >= len(files):
            return self.text(404, "Ce fichier n'existe pas.", head)
        name = files[n][0]
        whole = (lambda: counted(token)) if n == 0 else (lambda: None)
        send_file(self, inside(MOVIES, link["film"], name), name, head, whole)

    def static(self, name, head=False):
        folder, kind = STATIC.get(name, (None, None))
        try:
            with open(os.path.join(folder, name), "rb") as f:
                data = f.read()
        except (OSError, TypeError):
            return self.text(404, "not found", head)
        self.send(200, data, kind, head, "public, max-age=86400")

    def image(self, data, head=False):
        if not data:
            return self.text(404, "pas d'affiche", head)
        self.send(200, data, "image/jpeg", head, "public, max-age=86400")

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
    def do_GET(self):
        path = self.path.split("?")[0]
        routes = {
            "/": lambda: self.text(200, page("admin.html"), kind="text/html"),
            "/api/films": lambda: self.json(catalogue()),
            "/api/links": lambda: self.json({"address": address(), "hours": HOURS, "links": listing()}),
            "/api/status.json": lambda: self.json(status(), cors=True),
        }
        if path in routes:
            return routes[path]()
        if path.startswith("/static/"):
            return self.static(path[len("/static/"):])
        if path.startswith("/poster/"):
            return self.image(poster(unquote(path[len("/poster/"):])))
        self.text(404, "not found")

    def do_POST(self):
        if self.path != "/api/links":
            return self.text(404, "not found")
        try:
            asked = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
            token = create(asked.get("film", ""), asked.get("hours"))
        except (ValueError, AttributeError) as e:
            return self.json({"error": str(e)}, 400)
        self.json({"token": token}, 201)

    def do_DELETE(self):
        m = re.match(r"^/api/links/([A-Za-z0-9_-]+)$", self.path)
        gone = bool(m) and withdraw(m.group(1))
        self.json({"withdrawn": gone}, 200 if gone else 404)

    def do_HEAD(self):
        self.text(404, "not found", head=True)

    def json(self, data, code=200, cors=False):
        if cors:
            self.cors = True
        self.text(code, json.dumps(data), kind="application/json")

    def end_headers(self):
        if getattr(self, "cors", False):
            self.send_header("Access-Control-Allow-Origin", "*")
        super().end_headers()


def main():
    for port, handler in ((PUBLIC_PORT, Public), (ADMIN_PORT, Admin)):
        server = ThreadingHTTPServer(("0.0.0.0", port), handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        print(f"{handler.__name__.lower()} door on :{port}")
    threading.Event().wait()


if __name__ == "__main__":
    main()
