"""The main workspace page and its crate endpoints, through the real local server."""
import json
import shutil
import tempfile
import threading
import unittest
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

from collide import intake, ui

from test_intake import FF, noise, playlist


@unittest.skipUnless(FF, "ffmpeg not installed")
class Desk(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.out = self.tmp / "Data"
        inc = self.tmp / "Incoming"
        inc.mkdir(parents=True)
        intake.save_settings(self.out, {"incoming": str(inc), "library": str(self.tmp / "Lib"), "review": str(self.tmp / "Rev"), "music": []})
        playlist(self.out / "imports/playlists/Set.csv", [("Song One", "Alpha", 30000, "TST000000001"), ("Song Two", "Beta", 30000, "TST000000002"), ("Song Three", "Gamma", 30000, "TST000000003")])
        noise(inc / "Alpha - Song One.flac", 30, 1)
        noise(inc / "Beta - Song Two.flac", 30, 2)
        it = intake.Intake(self.out, say=lambda *_: None, settle=0)
        it.scan(); it.run(); it.copy_pending(); it.close()
        self.app = ui.App([], self.out)
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), ui.make_handler(self.app))
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.srv.server_port}"

    def tearDown(self):
        self.srv.shutdown(); self.srv.server_close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def post(self, path, body):
        req = urllib.request.Request(self.base + path, data=json.dumps(body).encode(), headers={"X-Collide-Token": self.app.token}, method="POST")
        with urllib.request.urlopen(req) as r:
            return json.loads(r.read())

    def test_workspace_page_sources_and_crate(self):
        with urllib.request.urlopen(self.base + "/") as r:
            page = r.read().decode()
        self.assertIn('id="rows"', page)
        self.assertIn(self.app.token, page)
        with urllib.request.urlopen(self.base + "/classic") as r:
            self.assertIn(b"Prepare", r.read())
        s = json.loads(urllib.request.urlopen(self.base + "/api/state").read())
        names = [x["name"] for x in s["sources"]]
        self.assertIn("Set", names)
        spot = s["sources"][names.index("Set")]
        self.assertEqual((len(spot["ns"]), spot["missing"]), (3, 1))
        ns = spot["ns"]
        o = self.post("/api/crate/order", {"ns": ns, "arc": "peak"})
        self.assertEqual(sorted(o["ns"]), sorted(ns))
        r = self.post("/api/crate/send", {"name": "Friday", "ns": ns})
        self.assertEqual((r["tracks"], r["skipped"]), (2, 1))
        lines = Path(r["file"]).read_text(encoding="utf-8").splitlines()
        self.assertEqual(lines[0], "#EXTM3U")
        self.assertEqual(len(lines), 3)
        self.assertTrue(Path(r["file"]).parent.name == "Rekordbox link")
        self.assertIn("error", self.post("/api/crate/send", {"name": "x", "ns": [n for n in ns if not s["tracks"][n]["audio"]]}))


if __name__ == "__main__":
    unittest.main()
