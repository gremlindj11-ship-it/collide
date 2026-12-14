"""The Soulseek wishlist: COLLIDE only writes a CSV in its own data folder for the BatchSeek plugin to read.
It never searches, downloads, or touches music files."""
import json
import tempfile
import threading
import unittest
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

from collide import soulseek, ui
from collide.core import Track


def track(name, artists, file="", secs=200.0, isrc=""):
    return Track(id=isrc or name, name=name, title=name, version="", artists=artists, isrc=isrc, duration=secs, file=file)


class Wishlist(unittest.TestCase):
    def setUp(self):
        self.out = Path(tempfile.mkdtemp())

    def test_adds_once_and_keeps_what_is_there(self):
        r = soulseek.add(self.out, [{"artist": "Moodrich", "title": "Shaking Conditions", "seconds": 300, "reason": "missing"},
                                    {"artist": "moodrich", "title": "shaking conditions", "reason": "idea"},
                                    {"artist": "", "title": "", "reason": "idea"},
                                    {"artist": "X", "title": "Y", "reason": "steal"}])
        self.assertEqual((r["added"], r["total"]), (1, 1))
        r = soulseek.add(self.out, [{"artist": "Nicolini", "title": "Tie It Up", "seconds": 174.1, "isrc": "nl1px", "reason": "idea"}])
        rows = soulseek.read(self.out)
        self.assertEqual([x["Query"] for x in rows], ["Moodrich - Shaking Conditions", "Nicolini - Tie It Up"])
        self.assertEqual((rows[1]["Seconds"], rows[1]["ISRC"], rows[1]["Reason"]), ("174.1", "NL1PX", "idea"))
        self.assertEqual(soulseek.add(self.out, [{"artist": "Nicolini", "title": "Tie It Up", "reason": "idea"}])["added"], 0)
        self.assertEqual(sorted(p.name for p in self.out.iterdir()), [soulseek.FILE])  # nothing else written

    def test_damaged_file_is_never_overwritten(self):
        damaged = b"\xff\xfe\x00garbage"
        (self.out / soulseek.FILE).write_bytes(damaged)
        self.assertEqual(soulseek.read(self.out), [])
        r = soulseek.add(self.out, [{"artist": "A", "title": "B", "reason": "idea"}])
        self.assertEqual(r["added"], 0)
        self.assertIn("Nothing was changed", r["error"])
        self.assertEqual((self.out / soulseek.FILE).read_bytes(), damaged)

    def test_odd_titles_and_extra_columns_survive(self):
        (self.out / soulseek.FILE).write_text("\ufeffQuery,Reason,My note\nOld - One,idea,keep this\n", encoding="utf-8")
        soulseek.add(self.out, [{"artist": 'Smith, "DJ"', "title": "Line\nbreak, with = comma", "reason": "idea"}])
        rows = soulseek.read(self.out)
        self.assertEqual(rows[0]["My note"], "keep this")
        self.assertEqual(rows[1]["Query"], 'Smith, "DJ" - Line break, with = comma')
        self.assertNotIn("\n", (self.out / soulseek.FILE).read_text(encoding="utf-8-sig").split("\n", 2)[2].rstrip("\r\n"))

    def test_parallel_adds_lose_nothing(self):
        threads = [threading.Thread(target=soulseek.add, args=(self.out, [{"artist": "A", "title": f"T{i}", "reason": "idea"}]))
                   for i in range(20)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual(len(soulseek.read(self.out)), 20)
        self.assertEqual(sorted(p.name for p in self.out.iterdir()), [soulseek.FILE])

    def test_ideas_only_for_tracks_without_a_file_and_missing_only_for_gone_files(self):
        items = soulseek.track_items([track("Have It", ["A"], file="C:/m/a.flac"), track("Want It", ["B", "C"], isrc="Q1")], "idea")
        self.assertEqual(items, [{"artist": "B, C", "title": "Want It", "seconds": 200.0, "isrc": "Q1", "reason": "idea"}])
        rb = [{"title": "Gone", "artist": "D", "seconds": 301, "music": True, "exists": False},
              {"title": "Here", "artist": "E", "music": True, "exists": True},
              {"title": "Spotify thing", "artist": "F", "music": False, "exists": False}]
        self.assertEqual(soulseek.missing_items(rb), [{"artist": "D", "title": "Gone", "seconds": 301, "reason": "missing"}])


class ThroughTheServer(unittest.TestCase):
    def setUp(self):
        self.out = Path(tempfile.mkdtemp()) / "Data"
        self.app = ui.App([], self.out)
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), ui.make_handler(self.app))
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.server.server_port}"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()

    def call(self, path, body=None, token=True, origin=None):
        data = None if body is None else json.dumps(body).encode()
        headers = {"X-Collide-Token": self.app.token} if token else {}
        if origin:
            headers["Origin"] = origin
        req = urllib.request.Request(self.base + path, data=data, headers=headers, method="GET" if body is None else "POST")
        with urllib.request.urlopen(req) as r:
            return json.loads(r.read())

    def test_add_and_read_back(self):
        self.app.tracks = [track("Have It", ["A"], file="C:/m/a.flac"), track("Want It", ["B"])]
        self.app.lib.rb = {"tracks": [{"title": "Gone", "artist": "D", "seconds": 301, "music": True, "exists": False}]}
        r = self.call("/api/soulseek", {"ns": [0, 1, 99], "missing": True})
        self.assertEqual(r["added"], 2)
        self.assertEqual([w["Query"] for w in self.call("/api/soulseek")["wishlist"]], ["B - Want It", "D - Gone"])

    def test_other_websites_cannot_add(self):
        with self.assertRaises(urllib.error.HTTPError) as e:
            self.call("/api/soulseek", {"ns": [0]}, token=False)
        self.assertEqual(e.exception.code, 403)
        for path, body in (("/api/soulseek", {"ns": [0]}), ("/api/soulseek", None)):
            with self.assertRaises(urllib.error.HTTPError) as e:
                self.call(path, body, origin="https://evil.example")
            self.assertEqual(e.exception.code, 403)
        self.assertFalse((self.out / soulseek.FILE).exists())
