import io
import json
import os
import socket
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

sys.path.insert(0, os.path.dirname(__file__))
import portkey  # noqa: E402

FILM = "Avatar (2009)"
SHOW = "Arrow"
REAL_ARR_GET = portkey.arr_get


def write(path, data=b"x"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data)


def book(path, pages):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with zipfile.ZipFile(path, "w") as z:
        for name, data in pages:
            z.writestr(name, data)


def library(data):
    """A small DATA: a film, a series in two seasons, a manga, two games, nothing in anime/."""
    films = os.path.join(data, "movies")
    for name, content in (("Avatar.mkv", b"0123456789"), ("sample.mkv", b"01"),
                          ("Avatar.fr.srt", b"sub"), ("poster.jpg", b"jpg")):
        write(os.path.join(films, FILM, name), content)
    os.makedirs(os.path.join(films, "Empty (2000)"))
    os.makedirs(os.path.join(films, ".portkey"))
    write(os.path.join(films, "loose.txt"))
    shows = os.path.join(data, "shows", SHOW)
    write(os.path.join(shows, "Season 1", "Arrow - S01E01.avi"), b"e1")
    write(os.path.join(shows, "Season 1", "Arrow - S01E02.avi"), b"e2")
    write(os.path.join(shows, "Season 10", "Arrow - S10E01.mkv"), b"e10")
    write(os.path.join(shows, "Season 1", ".hidden.mkv"), b"no")
    write(os.path.join(shows, "tvshow.nfo"), b"nfo")
    book(os.path.join(data, "manga", "Naruto", "Naruto - Tome 1.cbz"), [("02.png", b"P2"), ("01.jpg", b"P1")])
    write(os.path.join(data, "manga", "Naruto", "cover.jpg"), b"jpg")
    write(os.path.join(data, "manga", ".ohara", "state.json"), b"{}")
    write(os.path.join(data, "games", "switch", "Zelda [0100]", "Zelda.xci"), b"rom")
    write(os.path.join(data, "games", "nds", "Pokemon", "Pokemon.nds"), b"nds")
    write(os.path.join(data, "games", ".kirby", "x", "y"), b"z")
    return data


class App(BaseHTTPRequestHandler):
    """A stand-in for an app of the server: says what it got, redirects, streams."""
    protocol_version = "HTTP/1.1"

    def do_GET(self):
        if self.path == "/go":
            self.send_response(302)
            self.send_header("Location", f"http://{self.headers['Host']}/there")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if self.headers.get("Upgrade") == "websocket":
            self.send_response(101)
            self.send_header("Upgrade", "websocket")
            self.send_header("Connection", "Upgrade")
            self.end_headers()
            self.wfile.write(self.rfile.read(4)[::-1])  # an echo, backwards
            return
        body = json.dumps({"path": self.path, "headers": dict(self.headers)}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_HEAD(self):
        self.send_response(200)
        self.send_header("Content-Length", "3")
        self.end_headers()

    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        self.send_response(201)
        self.send_header("Transfer-Encoding", "chunked")
        self.end_headers()
        self.wfile.write(b"%x\r\n%s\r\n0\r\n\r\n" % (len(body), body))

    def log_message(self, *a):
        pass


class Icons(BaseHTTPRequestHandler):
    """An app whose home page names its icons, the touch one behind a redirect."""
    pages = {
        "/": (302, "text/html", b""),
        "/web/": (200, "text/html", b'<link rel="icon" href="small.png"><link href="/big.png" rel="apple-touch-icon">'),
        "/big.png": (200, "image/png", b"BIG"),
        "/small.png": (200, "image/png", b"SMALL"),
    }

    def do_GET(self):
        code, kind, body = self.pages.get(self.path, (404, "text/plain", b"no"))
        self.send_response(code)
        if code == 302:
            self.send_header("Location", "/web/")
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


class Plain(Icons):
    """An app with nothing but a /favicon.ico, sent as bytes."""
    pages = {"/": (200, "text/html", b"<p>hi</p>"), "/favicon.ico": (200, "application/octet-stream", b"ICO")}


def serve(test, handler):
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    server.handle_error = lambda *a: None  # a browser or the proxy hanging up is no error here
    threading.Thread(target=server.serve_forever, daemon=True).start()
    test.addCleanup(server.server_close)
    test.addCleanup(server.shutdown)
    return server.server_address[1]


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        data = library(os.path.join(self.tmp.name, "data"))
        self.services = os.path.join(self.tmp.name, "status", "services.json")
        self.arr = {}  # what the fake Radarr and Sonarr answer: {(arr, path): bytes}
        fake = lambda arr, path: self.answer(arr, path)  # noqa: E731
        for name, value in (("DATA", data), ("STATE", os.path.join(self.tmp.name, "state", "links.json")),
                            ("SERVICES", self.services), ("HOST", "127.0.0.1"), ("arr_get", fake),
                            ("arr_cache", {}), ("item_cache", {}), ("app_cache", {"at": 0, "apps": []})):
            patcher = mock.patch.object(portkey, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def answer(self, arr, path):
        if (arr, path) not in self.arr:
            raise OSError(arr + " is down")
        return self.arr[(arr, path)]

    def arrs_know(self):
        movies = [{"id": 7, "title": "Avatar", "year": 2009, "runtime": 162, "overview": "Pandora <3",
                   "path": "/data/movies/" + FILM}, {"id": 8, "title": "No path"}]
        series = [{"id": 3, "title": "Arrow", "year": 2012, "overview": "Green", "path": "/data/shows/Arrow"}]
        self.arr[("radarr", "/api/v3/movie")] = json.dumps(movies).encode()
        self.arr[("radarr", "/api/v3/mediacover/7/poster-500.jpg")] = b"JPEG"
        self.arr[("sonarr", "/api/v3/series")] = json.dumps(series).encode()
        self.arr[("sonarr", "/api/v3/mediacover/3/poster-500.jpg")] = b"ARROW"
        portkey.arr_cache.clear()

    def containers(self, *rows):
        os.makedirs(os.path.dirname(self.services), exist_ok=True)
        with open(self.services, "w") as f:
            json.dump(list(rows), f)
        portkey.app_cache["at"] = 0

    def app(self):
        """A running app answering on the host, offered as "jellyfin": its port."""
        port = serve(self, App)
        self.containers({"name": "jellyfin", "state": "running", "ports": f"0.0.0.0:{port}->8096/tcp, [::]:{port}->8096/tcp"})
        return port


class Library(Base):
    def test_kinds_follow_the_folders(self):
        self.assertEqual([k["kind"] for k in portkey.kinds()], ["film", "show", "manga", "game"])

    def test_film_files_pick_biggest_video_then_subs(self):
        self.assertEqual(portkey.files_of("film", FILM), [("Avatar.mkv", 10), ("Avatar.fr.srt", 3)])

    def test_series_files_in_order_hidden_and_others_aside(self):
        self.assertEqual(portkey.files_of("show", SHOW), [
            ("Season 1/Arrow - S01E01.avi", 2), ("Season 1/Arrow - S01E02.avi", 2), ("Season 10/Arrow - S10E01.mkv", 3)])
        self.assertEqual(portkey.files_of("show", SHOW + "/Season 10"), [("Arrow - S10E01.mkv", 3)])

    def test_games_keep_every_file_and_need_a_game(self):
        self.assertEqual(portkey.files_of("game", "switch/Zelda [0100]"), [("Zelda.xci", 3)])
        self.assertEqual(portkey.files_of("game", "switch"), [])

    def test_files_of_refuses(self):
        for kind, path in (("film", "Nope"), ("film", "../.."), ("film", "Empty (2000)"), ("film", ""),
                           ("show", "../movies/" + FILM), ("tape", "x"), ("film", "loose.txt")):
            self.assertEqual(portkey.files_of(kind, path), [], (kind, path))

    def test_items(self):
        films = portkey.items("film", now=1000)
        self.assertEqual([(f["path"], f["title"], f["year"], f["size"], f["parts"]) for f in films],
                         [(FILM, "Avatar", 2009, 13, [])])
        show = portkey.items("show")[0]
        self.assertEqual((show["count"], show["size"]), (3, 7))
        self.assertEqual([(p["name"], p["count"]) for p in show["parts"]], [("Season 1", 2), ("Season 10", 1)])
        games = portkey.items("game")
        self.assertEqual([(g["path"], g["title"], g["part"]) for g in games],
                         [("nds/Pokemon", "Pokemon", "nds"), ("switch/Zelda [0100]", "Zelda", "switch")])
        self.assertEqual(portkey.items("anime"), [])

    def test_items_kept_five_minutes(self):
        portkey.items("film", now=1000)
        write(os.path.join(portkey.DATA, "movies", "Up (2009)", "Up.mp4"))
        self.assertEqual(len(portkey.items("film", now=1200)), 1)
        self.assertEqual(len(portkey.items("film", now=1400)), 2)

    def test_folders_skip_what_cannot_be_read(self):
        self.assertEqual(portkey.folders(os.path.join(self.tmp.name, "none"), 2), [])

    def test_inside_and_natural(self):
        self.assertIsNone(portkey.inside("/a/b", "../c"))
        self.assertEqual(portkey.inside("/a/b", "c"), os.path.realpath("/a/b/c"))
        self.assertEqual(sorted(["Tome 10", "tome 2"], key=portkey.natural), ["tome 2", "Tome 10"])


class About(Base):
    def test_guess(self):
        self.assertEqual(portkey.guess("Odd name"), {"title": "Odd name", "year": None})
        self.assertEqual(portkey.guess("Up (2009)"), {"title": "Up", "year": 2009})
        self.assertEqual(portkey.guess("[Compressé] Naruto [Team]"), {"title": "Naruto", "year": None})
        self.assertEqual(portkey.guess("[x]"), {"title": "[x]", "year": None})

    def test_about_from_the_arrs(self):
        self.assertEqual(portkey.about("film", FILM), {"title": "Avatar", "year": 2009, "part": ""})
        self.arrs_know()
        self.assertEqual(portkey.about("film", FILM)["overview"], "Pandora <3")
        info = portkey.about("show", SHOW + "/Season 1")
        self.assertEqual((info["title"], info["part"]), ("Arrow", "Season 1"))
        self.assertEqual(portkey.titled(info), "Arrow, Season 1")

    def test_arr_known_cached_ten_minutes(self):
        self.arrs_know()
        self.assertEqual(portkey.arr_known("radarr", now=1000)[FILM]["id"], 7)
        del self.arr[("radarr", "/api/v3/movie")]
        self.assertEqual(portkey.arr_known("radarr", now=1500)[FILM]["id"], 7)  # cached
        self.assertEqual(portkey.arr_known("radarr", now=2000)[FILM]["id"], 7)  # down: keeps the last

    def test_posters(self):
        self.assertIsNone(portkey.poster("film", FILM))
        self.assertIsNone(portkey.poster("game", "switch"))
        self.assertIsNone(portkey.poster("game", "switch/Zelda [0100]"))
        self.assertEqual(portkey.poster("manga", "Naruto"), (b"P1", "image/jpeg"))
        self.arrs_know()
        self.assertEqual(portkey.poster("film", FILM), (b"JPEG", "image/jpeg"))
        self.assertEqual(portkey.poster("show", SHOW + "/Season 1"), (b"ARROW", "image/jpeg"))
        del self.arr[("radarr", "/api/v3/mediacover/7/poster-500.jpg")]
        self.assertIsNone(portkey.poster("film", FILM))

    def test_first_page(self):
        novel = os.path.join(self.tmp.name, "n.epub")
        book(novel, [("OEBPS/Images/a.png", b"A"), ("OEBPS/Images/Cover.jpeg", b"C"), ("x.html", b"h")])
        self.assertEqual(portkey.first_page(novel), (b"C", "image/jpeg"))
        path = os.path.join(self.tmp.name, "b.cbz")
        book(path, [("notes.txt", b"t")])
        self.assertIsNone(portkey.first_page(path))
        write(path, b"not a zip")
        self.assertIsNone(portkey.first_page(path))

    def test_key(self):
        path = os.path.join(self.tmp.name, "config.xml")
        with mock.patch.dict(portkey.ARRS["radarr"], {"config": path}):
            write(path, b"<Config><ApiKey>abc</ApiKey></Config>")
            self.assertEqual(portkey.arr_key("radarr"), "abc")
            write(path, b"<Config>")
            self.assertEqual(portkey.arr_key("radarr"), "")
            os.remove(path)
            self.assertEqual(portkey.arr_key("radarr"), "")

    def test_get_adds_the_key(self):
        class Answer(io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False
        with mock.patch.object(portkey, "arr_key", return_value="k"), \
                mock.patch("urllib.request.urlopen", return_value=Answer(b"ok")) as urlopen:
            self.assertEqual(REAL_ARR_GET("sonarr", "/x?a=1"), b"ok")
        self.assertEqual(urlopen.call_args[0][0], "http://sonarr:8989/x?a=1&apikey=k")


class Apps(Base):
    def test_published(self):
        self.assertEqual(portkey.published(), [])
        self.containers(
            {"name": "jellyfin", "state": "running", "ports": "0.0.0.0:8096->8096/tcp, [::]:8096->8096/tcp"},
            {"name": "transmission", "state": "running", "ports": "0.0.0.0:9091->9091/tcp, 0.0.0.0:51413->51413/udp"},
            {"name": "radarr", "state": "exited", "ports": ""},
            {"name": "flaresolverr", "state": "running", "ports": "8191-8192/tcp"},
            {"name": "home", "state": "running", "ports": "0.0.0.0:80->80/tcp"},
            {"name": "portkey", "state": "running", "ports": "0.0.0.0:8589->8589/tcp"},
        )
        self.assertEqual(portkey.published(), [("jellyfin", [8096]), ("transmission", [9091])])
        write(self.services, b"{}")
        self.assertEqual(portkey.published(), [])

    def test_apps_answer_http_only(self):
        port = serve(self, App)
        mute = socket.socket()
        mute.bind(("127.0.0.1", 0))
        mute.listen()
        self.addCleanup(mute.close)
        closed = mute.getsockname()[1] + 1 if mute.getsockname()[1] < 65000 else 1
        self.containers(
            {"name": "mosquitto", "state": "running", "ports": f"0.0.0.0:{closed}->1883/tcp"},
            {"name": "log-pose-rs", "state": "running", "ports": f"0.0.0.0:{closed}->1/tcp, 0.0.0.0:{port}->8588/tcp"},
            {"name": "bifrost-hub", "state": "running", "ports": f"0.0.0.0:{port}->8582/tcp"},
            {"name": "my_app", "state": "running", "ports": f"0.0.0.0:{port}->1/tcp"},
        )
        with mock.patch.object(portkey, "answers", side_effect=lambda p: p == port):
            found = portkey.apps(now=1000)
        self.assertEqual([(a["name"], a["title"], a["port"]) for a in found],
                         [("bifrost-hub", "Bifrost", port), ("log-pose-rs", "Log Pose", port), ("my_app", "My App", port)])
        self.containers()
        self.assertEqual(portkey.apps(now=2000), [])

    def test_apps_kept_a_minute(self):
        self.app()
        self.assertEqual(len(portkey.apps(now=1000)), 1)
        portkey.app_cache["at"] = 1000
        self.containers()
        portkey.app_cache["at"] = 1000
        self.assertEqual(len(portkey.apps(now=1030)), 1)

    def test_answers(self):
        port = serve(self, App)
        self.assertTrue(portkey.answers(port))
        mute = socket.socket()
        mute.bind(("127.0.0.1", 0))
        mute.listen()
        silent = mute.getsockname()[1]
        accepted = []
        threading.Thread(target=lambda: accepted.append(mute.accept()[0].sendall(b"MQTT\r\n\r\n")), daemon=True).start()
        self.assertFalse(portkey.answers(silent))
        mute.close()
        self.assertFalse(portkey.answers(silent))


class AppIcons(Base):
    def setUp(self):
        super().setUp()
        patcher = mock.patch.object(portkey, "icon_cache", {})
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_icon_hrefs(self):
        page = '<link rel="shortcut icon" href="/a.ico"><link rel="stylesheet" href="s.css"><link rel="apple-touch-icon" href="t.png">'
        self.assertEqual(portkey.icon_hrefs(page), ["t.png", "/a.ico", "/favicon.ico"])

    def test_icon_from_the_home_page(self):
        port = serve(self, Icons)
        self.assertEqual(portkey.icon(port, now=1000), (b"BIG", "image/png"))
        Icons.pages, saved = {}, Icons.pages
        try:
            self.assertEqual(portkey.icon(port, now=2000), (b"BIG", "image/png"))  # kept an hour
            self.assertIsNone(portkey.icon(port, now=5000))  # no icon any more
        finally:
            Icons.pages = saved

    def test_icon_ico_and_none(self):
        self.assertEqual(portkey.icon(serve(self, Plain)), (b"ICO", "image/x-icon"))
        self.assertIsNone(portkey.icon(serve(self, App)))  # "/" says JSON, no icon anywhere
        self.assertIsNone(portkey.icon(1))
        self.assertIsNone(portkey.first_image(["not a url"]))


class Links(Base):
    def test_create_alive_count_withdraw(self):
        token = portkey.create("film", FILM, 2, now=1000)
        link = portkey.alive(token, now=1001)
        self.assertEqual((link["kind"], link["path"], link["title"]), ("film", FILM, "Avatar"))
        self.assertIsNone(portkey.alive(token, now=1000 + 7201))
        portkey.counted(token)
        portkey.counted("unknown")
        self.assertEqual(portkey.load()[token]["downloads"], 1)
        self.assertEqual([l["token"] for l in portkey.listing(now=1001)], [token])
        self.assertTrue(portkey.withdraw(token))
        self.assertFalse(portkey.withdraw(token))

    def test_create_for_a_season_and_an_app(self):
        token = portkey.create("show", SHOW + "/Season 10", 1)
        self.assertEqual(portkey.load()[token]["title"], "Arrow, Season 10")
        port = self.app()
        token = portkey.create("app", "jellyfin", 1)
        self.assertEqual({k: portkey.load()[token][k] for k in ("kind", "port", "title")},
                         {"kind": "app", "port": port, "title": "Jellyfin"})

    def test_create_refuses(self):
        for kind, path, hours in (("film", FILM, 0), ("film", FILM, "48"), ("film", FILM, None), ("film", FILM, True),
                                  ("film", FILM, 10_000), ("film", "Nope", 2), ("game", "switch", 2),
                                  ("app", "jellyfin", 2)):
            with self.assertRaises(ValueError):
                portkey.create(kind, path, hours)

    def test_create_prunes_expired(self):
        old = portkey.create("film", FILM, 1, now=1000)
        portkey.create("film", FILM, 1, now=1000 + 7200)
        self.assertNotIn(old, portkey.load())

    def test_load_broken_and_old(self):
        os.makedirs(os.path.dirname(portkey.STATE))
        write(portkey.STATE, b"{")
        self.assertEqual(portkey.load(), {})
        old = {"t" * 32: {"film": FILM, "created": 1, "expires": 2, "downloads": 3}}
        write(portkey.STATE, json.dumps(old).encode())
        self.assertEqual(portkey.load()["t" * 32], {"kind": "film", "path": FILM, "title": "Avatar",
                                                    "created": 1, "expires": 2, "downloads": 3})

    def test_address(self):
        answer = io.BytesIO(b'{"hostname": "a-b.trycloudflare.com"}')
        with mock.patch("urllib.request.urlopen", return_value=answer):
            self.assertEqual(portkey.address(), "https://a-b.trycloudflare.com")
        with mock.patch("urllib.request.urlopen", return_value=io.BytesIO(b'{"hostname": ""}')):
            self.assertEqual(portkey.address(), "")
        with mock.patch("urllib.request.urlopen", side_effect=OSError):
            self.assertEqual(portkey.address(), "")


class Small(unittest.TestCase):
    def test_byte_range(self):
        cases = {
            None: None, "": None,
            "bytes=0-": (0, 9), "bytes=2-4": (2, 4), "bytes=5-99": (5, 9), "bytes=-3": (7, 9),
            "bytes=-99": (0, 9), "bytes=10-": "bad", "bytes=4-2": "bad", "bytes=-": "bad",
            "items=0-1": "bad", "bytes=0-1,3-4": "bad",
        }
        for header, want in cases.items():
            self.assertEqual(portkey.byte_range(header, 10), want, header)

    def test_duration_and_human(self):
        self.assertEqual(portkey.duration(None), "")
        self.assertEqual(portkey.duration(45), "45 min")
        self.assertEqual(portkey.duration(162), "2 h 42")
        self.assertEqual(portkey.human(512), "512 o")
        self.assertEqual(portkey.human(1536), "1,5 Ko")
        self.assertEqual(portkey.human(3 * 1024 ** 4), "3072,0 Go")

    def test_cookie_and_headers(self):
        self.assertEqual(portkey.without_portkey("a=1; portkey=xyz; b=2"), "a=1; b=2")
        self.assertEqual(portkey.without_portkey("portkey=xyz"), "")
        headers = {"Host": "x.trycloudflare.com", "Cookie": "portkey=t", "Connection": "keep-alive",
                   "X-Forwarded-For": "6.6.6.6", "Accept": "*/*", "Upgrade": "websocket"}
        self.assertEqual(portkey.onward(headers, "1.2.3.4"), [
            ("Host", "x.trycloudflare.com"), ("Accept", "*/*"), ("X-Forwarded-For", "1.2.3.4"),
            ("X-Forwarded-Proto", "https"), ("X-Forwarded-Host", "x.trycloudflare.com")])
        self.assertIn(("Upgrade", "websocket"), portkey.onward(headers, "1.2.3.4", upgrade=True))
        back = portkey.backward([("Location", "http://h/x"), ("Location", "http://other/"), ("Date", "d"),
                                 ("Set-Cookie", "a=1")], "h")
        self.assertEqual(back, [("Location", "https://h/x"), ("Location", "http://other/"), ("Set-Cookie", "a=1")])

    def test_pipe_stops_when_idle(self):
        a, b = socket.socketpair()
        c, d = socket.socketpair()
        for s in (a, b, c, d):
            self.addCleanup(s.close)
        portkey.pipe(a, c, idle=0.05)  # nothing comes: it returns


class Doors(Base):
    def setUp(self):
        super().setUp()
        self.public = f"http://127.0.0.1:{serve(self, portkey.Public)}"
        self.admin = f"http://127.0.0.1:{serve(self, portkey.Admin)}"

    def get(self, url, method="GET", headers=None, body=None):
        req = urllib.request.Request(url, method=method, headers=headers or {}, data=body)
        opener = urllib.request.build_opener(NoRedirect)
        try:
            with opener.open(req) as r:
                return r.status, dict(r.headers), r.read()
        except urllib.error.HTTPError as e:
            return e.code, dict(e.headers), e.read()

    def post(self, path, asked):
        body = json.dumps(asked).encode()
        return self.get(self.admin + path, "POST", {"Content-Length": str(len(body))}, body)

    def test_film_landing_and_files(self):
        token = portkey.create("film", FILM, 1)
        code, _, page = self.get(f"{self.public}/d/{token}")
        self.assertEqual(code, 200)
        self.assertIn(b"<h1>Avatar</h1>", page)
        self.assertIn(b'<p class="facts">2009</p>', page)
        self.assertIn("Télécharger le film".encode(), page)
        self.assertIn(f"/d/{token}/1".encode(), page)
        self.assertNotIn(f"/d/{token}/0\" download>Avatar.mkv".encode(), page)
        self.assertNotIn(b"{{", page)
        code, headers, data = self.get(f"{self.public}/d/{token}/0")
        self.assertEqual((code, data), (200, b"0123456789"))
        self.assertIn("Avatar.mkv", headers["Content-Disposition"])
        self.assertEqual(portkey.load()[token]["downloads"], 1)
        code, headers, data = self.get(f"{self.public}/d/{token}/0", headers={"Range": "bytes=4-"})
        self.assertEqual((code, data, headers["Content-Range"]), (206, b"456789", "bytes 4-9/10"))
        self.assertEqual(self.get(f"{self.public}/d/{token}/1")[2], b"sub")
        self.assertEqual(portkey.load()[token]["downloads"], 1)  # a resume nor a subtitle is a download
        self.assertEqual(self.get(f"{self.public}/d/{token}/2")[0], 404)
        self.assertEqual(self.get(f"{self.public}/d/{token}/0", headers={"Range": "bytes=50-"})[0], 416)

    def test_season_landing(self):
        self.arrs_know()
        token = portkey.create("show", SHOW, 1)
        page = self.get(f"{self.public}/d/{token}")[2].decode()
        self.assertIn("Tout télécharger", page)
        self.assertIn("3 fichiers, 7 o en tout", page)
        self.assertIn('<li class="in">Season 10</li>', page)
        self.assertIn(f'<a href="/d/{token}/2" download>Arrow - S10E01.mkv</a>', page)
        self.assertIn("data-all", page)
        self.assertIn("<details  open>", page)
        code, headers, data = self.get(f"{self.public}/d/{token}/2")
        self.assertEqual((data, headers["Content-Disposition"]), (b"e10", "attachment; filename*=UTF-8''Arrow%20-%20S10E01.mkv"))
        self.assertEqual(self.get(f"{self.public}/d/{token}/poster")[2], b"ARROW")

    def test_game_landing_one_file(self):
        token = portkey.create("game", "switch/Zelda [0100]", 1)
        page = self.get(f"{self.public}/d/{token}")[2].decode()
        self.assertIn(">Télécharger</a>", page)
        self.assertIn("un seul fichier xci", page)
        self.assertIn('<p class="facts">switch</p>', page)
        self.assertIn("<details hidden >", page)
        self.assertEqual(self.get(f"{self.public}/d/{token}/poster")[0], 404)

    def test_film_with_radarr(self):
        self.arrs_know()
        token = portkey.create("film", FILM, 1)
        page = self.get(f"{self.public}/d/{token}")[2]
        self.assertIn(b"2009, 2 h 42", page)
        self.assertIn(b"Pandora &lt;3", page)
        self.assertEqual(self.get(f"{self.public}/d/{token}/poster")[1]["Content-Type"], "image/jpeg")

    def test_a_link_whose_files_are_gone(self):
        token = portkey.create("game", "nds/Pokemon", 1)
        os.remove(os.path.join(portkey.DATA, "games", "nds", "Pokemon", "Pokemon.nds"))
        self.assertEqual(self.get(f"{self.public}/d/{token}")[0], 404)

    def test_static(self):
        fonts = os.path.join(self.tmp.name, "fonts")
        write(os.path.join(fonts, "cinzel.woff2"), b"font")
        with mock.patch.dict(portkey.STATIC, {"cinzel.woff2": (fonts, "font/woff2")}):
            code, headers, data = self.get(self.public + "/_portkey/cinzel.woff2")
            self.assertEqual((code, data, headers["Content-Type"]), (200, b"font", "font/woff2"))
            self.assertEqual(self.get(self.public + "/_portkey/cormorant-garamond.woff2")[0], 404)
            self.assertEqual(self.get(self.admin + "/static/cinzel.woff2")[0], 200)
        self.assertIn(b"<svg", self.get(self.public + "/_portkey/portkey.svg")[2])
        self.assertEqual(self.get(self.public + "/static/portkey.svg")[0], 404)  # the apps' own /static/
        for name in ("../portkey.py", "nope.css"):
            self.assertEqual(self.get(self.public + "/_portkey/" + name)[0], 404)

    def test_public_head_does_not_count(self):
        token = portkey.create("film", FILM, 1)
        code, headers, data = self.get(f"{self.public}/d/{token}/0", method="HEAD")
        self.assertEqual((code, data, headers["Content-Length"]), (200, b"", "10"))
        self.assertEqual(portkey.load()[token]["downloads"], 0)

    def test_public_refuses_the_rest(self):
        token = portkey.create("film", FILM, 1)
        for path in ("/", "/api/kinds", "/d/short", f"/d/{token}x!", "/d/" + "a" * 30, f"/a/{token}"):
            self.assertEqual(self.get(self.public + path)[0], 404, path)
        self.assertEqual(self.get(f"{self.public}/d/{token}", "POST", body=b"")[0], 404)
        portkey.withdraw(token)
        self.assertEqual(self.get(f"{self.public}/d/{token}")[0], 404)

    def test_app_link(self):
        port = self.app()
        token = portkey.create("app", "jellyfin", 1)
        self.assertEqual(self.get(f"{self.public}/d/{token}")[0], 404)
        self.assertEqual(self.get(f"{self.public}/a/{token}/0")[0], 404)
        code, headers, _ = self.get(f"{self.public}/a/{token}")
        self.assertEqual((code, headers["Location"]), (303, "/"))
        self.assertTrue(headers["Set-Cookie"].startswith(f"portkey={token}; Path=/; Max-Age="))
        self.assertIn("HttpOnly; Secure", headers["Set-Cookie"])
        self.assertEqual(portkey.load()[token]["downloads"], 1)
        self.assertEqual(self.get(self.public + "/web/index.html")[0], 404)  # no cookie, no app
        cookie = {"Cookie": f"lang=fr; portkey={token}", "Cf-Connecting-Ip": "9.9.9.9", "Host": "x.trycloudflare.com"}
        code, _, data = self.get(self.public + "/web/index.html?a=1", headers=cookie)
        got = json.loads(data)
        self.assertEqual((code, got["path"]), (200, "/web/index.html?a=1"))
        self.assertEqual(got["headers"]["Cookie"], "lang=fr")
        self.assertEqual(got["headers"]["X-Forwarded-For"], "9.9.9.9")
        self.assertEqual(got["headers"]["Host"], "x.trycloudflare.com")
        code, headers, _ = self.get(self.public + "/go", headers=cookie)
        self.assertEqual((code, headers["Location"]), (302, "https://x.trycloudflare.com/there"))
        code, _, data = self.get(self.public + "/api/x", "POST", dict(cookie, **{"Content-Length": "5"}), b"hello")
        self.assertEqual((code, data), (201, b"hello"))
        self.assertEqual(self.get(self.public + "/_portkey/portkey.svg", headers=cookie)[1]["Content-Type"], "image/svg+xml")
        self.assertEqual(self.get(self.public + "/x", "HEAD", headers=cookie)[0], 200)
        self.assertEqual(self.get(self.public + "/x", headers={"Cookie": "portkey=\"bad"})[0], 404)
        portkey.withdraw(token)
        self.assertEqual(self.get(self.public + "/web/index.html", headers=cookie)[0], 404)
        self.assertTrue(port)

    def test_app_gone(self):
        self.app()
        token = portkey.create("app", "jellyfin", 1)
        links = portkey.load()
        links[token]["port"] = 1
        portkey.save(links)
        self.assertEqual(self.get(self.public + "/", headers={"Cookie": f"portkey={token}"})[0], 502)

    def test_websocket(self):
        self.app()
        token = portkey.create("app", "jellyfin", 1)
        host, port = self.public[len("http://"):].split(":")
        with socket.create_connection((host, int(port)), timeout=5) as s:
            s.sendall(f"GET /socket HTTP/1.1\r\nHost: x\r\nCookie: portkey={token}\r\n"
                      "Connection: Upgrade\r\nUpgrade: websocket\r\n\r\n".encode())
            got = b""
            while b"\r\n\r\n" not in got:
                got += s.recv(1024)
            self.assertTrue(got.startswith(b"HTTP/1.1 101"))
            s.sendall(b"ping")
            rest = got.split(b"\r\n\r\n", 1)[1]
            while len(rest) < 4:
                rest += s.recv(1024)
            self.assertEqual(rest, b"gnip")

    def test_websocket_to_an_app_gone(self):
        self.app()
        token = portkey.create("app", "jellyfin", 1)
        links = portkey.load()
        links[token]["port"] = 1
        portkey.save(links)
        headers = {"Cookie": f"portkey={token}", "Connection": "Upgrade", "Upgrade": "websocket"}
        self.assertEqual(self.get(self.public + "/socket", headers=headers)[0], 502)

    def test_admin(self):
        self.assertIn(b"Portkey", self.get(self.admin + "/")[2])
        self.assertEqual([k["kind"] for k in json.loads(self.get(self.admin + "/api/kinds")[2])],
                         ["film", "show", "manga", "game"])
        films = json.loads(self.get(self.admin + "/api/items?kind=film")[2])
        self.assertEqual([(f["path"], f["title"]) for f in films], [(FILM, "Avatar")])
        self.assertEqual(json.loads(self.get(self.admin + "/api/items?kind=tape")[2]), [])
        self.assertEqual(json.loads(self.get(self.admin + "/api/items")[2]), [])
        self.app()
        self.assertEqual([a["name"] for a in json.loads(self.get(self.admin + "/api/apps")[2])], ["jellyfin"])
        code, _, made = self.post("/api/links", {"kind": "show", "path": SHOW + "/Season 1", "hours": 48})
        self.assertEqual(code, 201)
        token = json.loads(made)["token"]
        self.assertEqual(self.post("/api/links", {"film": FILM, "hours": 6})[0], 201)  # the old page's way
        with mock.patch.object(portkey, "address", return_value="https://x.trycloudflare.com"):
            state = json.loads(self.get(self.admin + "/api/links")[2])
        self.assertEqual(state["address"], "https://x.trycloudflare.com")
        self.assertEqual(state["links"][1]["token"], token)
        with mock.patch.object(portkey, "address", return_value=""):
            code, headers, data = self.get(self.admin + "/api/status.json")
        self.assertEqual(headers["Access-Control-Allow-Origin"], "*")
        status = json.loads(data)
        self.assertEqual((status["tunnel"], status["apps"], status["downloads"]), (False, 1, 0))
        self.assertEqual(status["links"][1], {"kind": "show", "title": "Arrow, Season 1", "expires": mock.ANY, "downloads": 0})
        self.assertNotIn("Access-Control-Allow-Origin", self.get(self.admin + "/api/kinds")[1])
        self.assertEqual(self.get(self.admin + "/poster/film/Avatar%20%282009%29")[0], 404)
        self.assertEqual(self.get(self.admin + "/poster/manga/Naruto")[2], b"P1")
        self.assertEqual(self.get(self.admin + "/poster/tape/x")[0], 404)
        self.assertEqual(self.get(self.admin + "/icon/jellyfin")[0], 404)
        self.assertEqual(self.get(self.admin + "/icon/nope")[0], 404)
        self.assertEqual(self.get(f"{self.admin}/api/links/{token}", "DELETE")[0], 200)
        self.assertEqual(self.get(f"{self.admin}/api/links/{token}", "DELETE")[0], 404)

    def test_admin_refuses(self):
        self.assertEqual(self.post("/api/links", {"kind": "film", "path": "Nope", "hours": 1})[0], 400)
        self.assertEqual(self.post("/api/links", {"kind": "app", "path": "nope", "hours": 1})[0], 400)
        self.assertEqual(self.post("/api/links", [])[0], 400)
        self.assertEqual(self.get(self.admin + "/api/links", "POST", body=b"{")[0], 400)
        self.assertEqual(self.get(self.admin + "/other", "POST", body=b"{}")[0], 404)
        self.assertEqual(self.get(self.admin + "/other")[0], 404)
        self.assertEqual(self.get(self.admin + "/", "HEAD")[0], 404)
        self.assertEqual(self.get(self.admin + "/", "PUT", body=b"")[0], 404)
        token = portkey.create("film", FILM, 1)
        self.assertEqual(self.get(f"{self.admin}/d/{token}")[0], 404)  # links open on the public door only


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


class FakeDevices(BaseHTTPRequestHandler):
    """The devices service: answers what it was asked, as JSON."""
    seen = []

    def log_message(self, *a):
        pass

    def reply(self):
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length).decode() if length else ""
        FakeDevices.seen.append((self.command, self.path, body, self.headers.get("X-Forwarded-For")))
        data = json.dumps({"path": self.path}).encode()
        self.send_response(200 if "status" in self.path or self.command == "GET" else 204)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data) if self.command == "GET" else 0))
        self.end_headers()
        if self.command == "GET":
            self.wfile.write(data)

    do_GET = do_POST = reply


class Arrival(unittest.TestCase):
    """The public door passes arrivals on to the devices service, and nothing else."""

    TOKEN = "a" * 32

    def setUp(self):
        FakeDevices.seen = []
        devices = serve(self, FakeDevices)
        patch = mock.patch.object(portkey, "DEVICES", f"127.0.0.1:{devices}")
        patch.start()
        self.addCleanup(patch.stop)
        self.public = f"http://127.0.0.1:{serve(self, portkey.Public)}"

    def ask(self, path, body=None):
        request = urllib.request.Request(self.public + path, data=body, method="POST" if body else "GET",
                                         headers={"Cf-Connecting-Ip": "203.0.113.9", "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(request) as answer:
                return answer.status, answer.read()
        except urllib.error.HTTPError as error:
            return error.code, error.read()

    def test_the_page_and_the_status_go_to_the_service(self):
        self.assertEqual(self.ask(f"/j/{self.TOKEN}")[0], 200)
        self.assertEqual(self.ask(f"/j/{self.TOKEN}/status?node=2e11346321")[0], 200)
        self.assertEqual([s[1] for s in FakeDevices.seen],
                         [f"/devices/join/{self.TOKEN}", f"/devices/join/{self.TOKEN}/status?node=2e11346321"])
        self.assertEqual(FakeDevices.seen[0][3], "203.0.113.9")

    def test_a_request_and_a_code_go_with_their_body(self):
        self.assertEqual(self.ask(f"/j/{self.TOKEN}/request", b'{"node": "2e11346321"}')[0], 204)
        self.assertEqual(self.ask(f"/j/{self.TOKEN}/verify", b'{"code": "123456"}')[0], 204)
        self.assertEqual([(s[0], s[1], s[2]) for s in FakeDevices.seen], [
            ("POST", f"/devices/join/{self.TOKEN}/request", '{"node": "2e11346321"}'),
            ("POST", f"/devices/join/{self.TOKEN}/verify", '{"code": "123456"}'),
        ])

    def test_nothing_else_of_the_service_is_reached(self):
        for path in [f"/j/{self.TOKEN}/../api/status.json", "/j/short", f"/j/{self.TOKEN}/invite", "/devices/api/status.json"]:
            self.assertEqual(self.ask(path)[0], 404, path)
        self.assertEqual(FakeDevices.seen, [])

    def test_without_the_service_an_arrival_is_a_404(self):
        with mock.patch.object(portkey, "DEVICES", "127.0.0.1:9"):
            self.assertEqual(self.ask(f"/j/{self.TOKEN}")[0], 404)


class Main(unittest.TestCase):
    def test_main_opens_both_doors(self):
        with mock.patch.object(portkey, "ThreadingHTTPServer") as server, \
                mock.patch.object(portkey, "threading") as threading_, \
                mock.patch("builtins.print"):
            portkey.main()
        self.assertEqual(server.call_count, 2)
        threading_.Event.return_value.wait.assert_called_once()


if __name__ == "__main__":
    unittest.main()
