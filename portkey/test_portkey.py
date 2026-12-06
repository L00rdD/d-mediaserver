import io
import json
import os
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from unittest import mock

sys.path.insert(0, os.path.dirname(__file__))
import portkey  # noqa: E402

FILM = "Avatar (2009)"
REAL_RADARR_GET = portkey.radarr_get


def library(root):
    folder = os.path.join(root, "movies", FILM)
    os.makedirs(folder)
    for name, data in (("Avatar.mkv", b"0123456789"), ("sample.mkv", b"01"),
                       ("Avatar.fr.srt", b"sub"), ("poster.jpg", b"jpg")):
        with open(os.path.join(folder, name), "wb") as f:
            f.write(data)
    os.makedirs(os.path.join(root, "movies", "Empty (2000)"))
    os.makedirs(os.path.join(root, "movies", ".portkey"))
    with open(os.path.join(root, "movies", "loose.txt"), "w") as f:
        f.write("x")
    return os.path.join(root, "movies")


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        movies = library(self.tmp.name)
        state = os.path.join(self.tmp.name, "state", "links.json")
        self.radarr = {}  # what the fake Radarr answers: {path: bytes}
        fake = lambda path, key: self.answer(path)  # noqa: E731
        for name, value in (("MOVIES", movies), ("STATE", state), ("radarr_get", fake),
                            ("radarr_cache", {"at": 0, "films": {}})):
            patcher = mock.patch.object(portkey, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def tearDown(self):
        self.tmp.cleanup()

    def answer(self, path):
        if path not in self.radarr:
            raise OSError("Radarr is down")
        return self.radarr[path]

    def radarr_knows_avatar(self):
        movies = [{"id": 7, "title": "Avatar", "year": 2009, "runtime": 162, "overview": "Pandora <3",
                   "path": "/data/movies/" + FILM}, {"id": 8, "title": "No path"}]
        self.radarr["/api/v3/movie"] = json.dumps(movies).encode()
        self.radarr["/api/v3/mediacover/7/poster-500.jpg"] = b"JPEG"


class Library(Base):
    def test_files_of_picks_biggest_video_then_subs(self):
        self.assertEqual(portkey.files_of(FILM), [("Avatar.mkv", 10), ("Avatar.fr.srt", 3)])

    def test_files_of_unknown_or_outside(self):
        self.assertEqual(portkey.files_of("Nope"), [])
        self.assertEqual(portkey.files_of("../.."), [])
        self.assertEqual(portkey.files_of("Empty (2000)"), [])
        self.assertEqual(portkey.files_of(""), [])

    def test_films(self):
        self.assertEqual(portkey.films(), [{"name": FILM, "size": 10}])

    def test_inside(self):
        self.assertIsNone(portkey.inside("/a/b", "../c"))
        self.assertEqual(portkey.inside("/a/b", "c"), os.path.realpath("/a/b/c"))


class Links(Base):
    def test_create_alive_count_withdraw(self):
        token = portkey.create(FILM, 2, now=1000)
        self.assertEqual(portkey.alive(token, now=1001)["film"], FILM)
        self.assertIsNone(portkey.alive(token, now=1000 + 7201))
        portkey.counted(token)
        portkey.counted("unknown")
        self.assertEqual(portkey.load()[token]["downloads"], 1)
        self.assertEqual([l["token"] for l in portkey.listing(now=1001)], [token])
        self.assertTrue(portkey.withdraw(token))
        self.assertFalse(portkey.withdraw(token))

    def test_create_refuses(self):
        for film, hours in ((FILM, 0), (FILM, "48"), (FILM, None), (FILM, 10_000), ("Nope", 2)):
            with self.assertRaises(ValueError):
                portkey.create(film, hours)

    def test_create_prunes_expired(self):
        old = portkey.create(FILM, 1, now=1000)
        portkey.create(FILM, 1, now=1000 + 7200)
        self.assertNotIn(old, portkey.load())

    def test_load_broken(self):
        os.makedirs(os.path.dirname(portkey.STATE))
        with open(portkey.STATE, "w") as f:
            f.write("{")
        self.assertEqual(portkey.load(), {})

    def test_address(self):
        answer = io.BytesIO(b'{"hostname": "a-b.trycloudflare.com"}')
        with mock.patch("urllib.request.urlopen", return_value=answer):
            self.assertEqual(portkey.address(), "https://a-b.trycloudflare.com")
        with mock.patch("urllib.request.urlopen", return_value=io.BytesIO(b'{"hostname": ""}')):
            self.assertEqual(portkey.address(), "")
        with mock.patch("urllib.request.urlopen", side_effect=OSError):
            self.assertEqual(portkey.address(), "")


class Radarr(Base):
    def test_films_cached_ten_minutes(self):
        self.radarr_knows_avatar()
        self.assertEqual(portkey.radarr_films(now=1000)[FILM]["title"], "Avatar")
        del self.radarr["/api/v3/movie"]
        self.assertEqual(portkey.radarr_films(now=1500)[FILM]["id"], 7)  # cached
        self.assertEqual(portkey.radarr_films(now=2000)[FILM]["id"], 7)  # down: keeps the last

    def test_about_and_poster(self):
        self.assertEqual(portkey.about(FILM), {"title": "Avatar", "year": 2009})
        self.assertEqual(portkey.about("Odd name"), {"title": "Odd name", "year": None})
        self.assertIsNone(portkey.poster(FILM))
        self.radarr_knows_avatar()
        portkey.radarr_cache["at"] = 0
        self.assertEqual(portkey.about(FILM)["overview"], "Pandora <3")
        self.assertEqual(portkey.poster(FILM), b"JPEG")
        del self.radarr["/api/v3/mediacover/7/poster-500.jpg"]
        self.assertIsNone(portkey.poster(FILM))

    def test_key(self):
        path = os.path.join(self.tmp.name, "config.xml")
        with open(path, "w") as f:
            f.write("<Config><ApiKey>abc</ApiKey></Config>")
        self.assertEqual(portkey.radarr_key(path), "abc")
        self.assertEqual(portkey.radarr_key(path + ".none"), "")
        with open(path, "w") as f:
            f.write("<Config>")
        self.assertEqual(portkey.radarr_key(path), "")

    def test_get_adds_the_key(self):
        class Answer(io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False
        with mock.patch("urllib.request.urlopen", return_value=Answer(b"ok")) as urlopen:
            self.assertEqual(REAL_RADARR_GET("/x?a=1", "k"), b"ok")
        self.assertTrue(urlopen.call_args[0][0].endswith("/x?a=1&apikey=k"))


class Ranges(unittest.TestCase):
    def test_byte_range(self):
        cases = {
            None: None, "": None,
            "bytes=0-": (0, 9), "bytes=2-4": (2, 4), "bytes=5-99": (5, 9), "bytes=-3": (7, 9),
            "bytes=-99": (0, 9), "bytes=10-": "bad", "bytes=4-2": "bad", "bytes=-": "bad",
            "items=0-1": "bad", "bytes=0-1,3-4": "bad",
        }
        for header, want in cases.items():
            self.assertEqual(portkey.byte_range(header, 10), want, header)

    def test_duration(self):
        self.assertEqual(portkey.duration(None), "")
        self.assertEqual(portkey.duration(45), "45 min")
        self.assertEqual(portkey.duration(162), "2 h 42")

    def test_human(self):
        self.assertEqual(portkey.human(512), "512 o")
        self.assertEqual(portkey.human(1536), "1,5 Ko")
        self.assertEqual(portkey.human(3 * 1024 ** 4), "3072,0 Go")


class Doors(Base):
    def setUp(self):
        super().setUp()
        self.servers = []
        self.public = self.serve(portkey.Public)
        self.admin = self.serve(portkey.Admin)

    def serve(self, handler):
        server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return f"http://127.0.0.1:{server.server_address[1]}"

    def get(self, url, method="GET", headers=None, body=None):
        req = urllib.request.Request(url, method=method, headers=headers or {}, data=body)
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, dict(r.headers), r.read()
        except urllib.error.HTTPError as e:
            return e.code, dict(e.headers), e.read()

    def test_public_landing_and_files(self):
        token = portkey.create(FILM, 1)
        code, _, page = self.get(f"{self.public}/d/{token}")
        self.assertEqual(code, 200)
        self.assertIn(b"<h1>Avatar</h1>", page)
        self.assertIn(b'<p class="facts">2009</p>', page)
        self.assertIn(f"/d/{token}/1".encode(), page)
        self.assertNotIn(b"{{", page)
        code, headers, data = self.get(f"{self.public}/d/{token}/0")
        self.assertEqual((code, data), (200, b"0123456789"))
        self.assertIn("Avatar.mkv", headers["Content-Disposition"])
        self.assertEqual(portkey.load()[token]["downloads"], 1)
        code, headers, data = self.get(f"{self.public}/d/{token}/0", headers={"Range": "bytes=4-"})
        self.assertEqual((code, data, headers["Content-Range"]), (206, b"456789", "bytes 4-9/10"))
        self.assertEqual(portkey.load()[token]["downloads"], 1)  # a resume is not a new download
        self.assertEqual(self.get(f"{self.public}/d/{token}/1")[2], b"sub")
        self.assertEqual(self.get(f"{self.public}/d/{token}/2")[0], 404)
        self.assertEqual(self.get(f"{self.public}/d/{token}/0", headers={"Range": "bytes=50-"})[0], 416)

    def test_public_landing_with_radarr(self):
        self.radarr_knows_avatar()
        token = portkey.create(FILM, 1)
        page = self.get(f"{self.public}/d/{token}")[2]
        self.assertIn(b"2009, 2 h 42", page)
        self.assertIn(b"Pandora &lt;3", page)
        self.assertEqual(self.get(f"{self.public}/d/{token}/poster")[1]["Content-Type"], "image/jpeg")

    def test_landing_without_subtitles(self):
        os.remove(os.path.join(portkey.MOVIES, FILM, "Avatar.fr.srt"))
        token = portkey.create(FILM, 1)
        self.assertIn(b"<details hidden>", self.get(f"{self.public}/d/{token}")[2])
        self.assertEqual(self.get(f"{self.public}/d/{token}/poster")[0], 404)

    def test_static(self):
        fonts = os.path.join(self.tmp.name, "fonts")
        os.makedirs(fonts)
        with open(os.path.join(fonts, "cinzel.woff2"), "wb") as f:
            f.write(b"font")
        with mock.patch.dict(portkey.STATIC, {"cinzel.woff2": (fonts, "font/woff2")}):
            code, headers, data = self.get(self.public + "/static/cinzel.woff2")
            self.assertEqual((code, data, headers["Content-Type"]), (200, b"font", "font/woff2"))
            self.assertEqual(self.get(self.public + "/static/cormorant-garamond.woff2")[0], 404)
            self.assertEqual(self.get(self.admin + "/static/cinzel.woff2")[0], 200)
        self.assertIn(b"<svg", self.get(self.public + "/static/portkey.svg")[2])
        for name in ("../portkey.py", "nope.css"):
            self.assertEqual(self.get(self.public + "/static/" + name)[0], 404)

    def test_public_head_does_not_count(self):
        token = portkey.create(FILM, 1)
        code, headers, data = self.get(f"{self.public}/d/{token}/0", method="HEAD")
        self.assertEqual((code, data, headers["Content-Length"]), (200, b"", "10"))
        self.assertEqual(portkey.load()[token]["downloads"], 0)

    def test_public_refuses_the_rest(self):
        token = portkey.create(FILM, 1)
        for path in ("/", "/api/films", "/d/short", f"/d/{token}x!", "/d/" + "a" * 30):
            self.assertEqual(self.get(self.public + path)[0], 404, path)
        portkey.withdraw(token)
        self.assertEqual(self.get(f"{self.public}/d/{token}")[0], 404)

    def test_admin(self):
        self.assertIn(b"Portkey", self.get(self.admin + "/")[2])
        films = json.loads(self.get(self.admin + "/api/films")[2])
        self.assertEqual(films, [{"name": FILM, "size": 10, "title": "Avatar", "year": 2009}])
        body = json.dumps({"film": FILM, "hours": 48}).encode()
        code, _, made = self.get(self.admin + "/api/links", "POST", {"Content-Length": str(len(body))}, body)
        self.assertEqual(code, 201)
        token = json.loads(made)["token"]
        with mock.patch.object(portkey, "address", return_value="https://x.trycloudflare.com"):
            state = json.loads(self.get(self.admin + "/api/links")[2])
        self.assertEqual(state["address"], "https://x.trycloudflare.com")
        self.assertEqual([l["token"] for l in state["links"]], [token])
        with mock.patch.object(portkey, "address", return_value=""):
            code, headers, data = self.get(self.admin + "/api/status.json")
        self.assertEqual(headers["Access-Control-Allow-Origin"], "*")
        status = json.loads(data)
        self.assertEqual((status["tunnel"], status["films"], status["downloads"]), (False, 1, 0))
        self.assertEqual(status["links"][0]["film"], FILM)
        self.assertNotIn("token", status["links"][0])
        self.assertNotIn("Access-Control-Allow-Origin", self.get(self.admin + "/api/films")[1])
        self.assertEqual(self.get(self.admin + "/poster/Avatar%20%282009%29")[0], 404)
        self.radarr_knows_avatar()
        portkey.radarr_cache["at"] = 0
        self.assertEqual(self.get(self.admin + "/poster/Avatar%20%282009%29")[2], b"JPEG")
        self.assertEqual(self.get(f"{self.admin}/api/links/{token}", "DELETE")[0], 200)
        self.assertEqual(self.get(f"{self.admin}/api/links/{token}", "DELETE")[0], 404)

    def test_admin_refuses(self):
        bad = json.dumps({"film": "Nope", "hours": 1}).encode()
        self.assertEqual(self.get(self.admin + "/api/links", "POST", body=bad)[0], 400)
        self.assertEqual(self.get(self.admin + "/api/links", "POST", body=b"[]")[0], 400)
        self.assertEqual(self.get(self.admin + "/api/links", "POST", body=b"{")[0], 400)
        self.assertEqual(self.get(self.admin + "/other", "POST", body=b"{}")[0], 404)
        self.assertEqual(self.get(self.admin + "/other")[0], 404)
        self.assertEqual(self.get(self.admin + "/", "HEAD")[0], 404)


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
