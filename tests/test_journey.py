"""The whole weekly journey, driven through the real local server exactly as the page drives it:
launch -> import playlists -> scan an existing folder -> review -> new audio arrives -> set order -> rekordbox file -> pack to a drive.
Audio is generated; the 'drive' is a folder with a stand-in for what Windows would report about it."""
import json
import shutil
import tempfile
import threading
import time
import unittest
import urllib.parse
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

from collide import gig, intake, ui

from test_intake import FF, noise

CSV = """Track URI,ISRC,Track Name,Album Name,Artist Name(s),Duration (ms),Genres,Record Label,Energy,Key,Mode,Tempo
spotify:track:1,TST000000001,Song One,First EP,Alpha,30000,house,Label A,0.5,0,1,122
spotify:track:2,TST000000002,Tengo Fe,Good Things,Blundetto;Chico Mann,30000,house,Label A,0.6,7,1,123
spotify:track:3,TST000000003,Tout Est Bleu - Francois Kevorkian Mix,Blue,Ame Strong;Francois Kevorkian,40000,house,Label B,0.7,2,1,124
spotify:track:4,TST000000004,New Arrival,First EP,Alpha,30000,house,Label A,0.8,9,1,125
spotify:track:5,TST000000005,Never Bought,First EP,Alpha,30000,house,Label A,0.8,9,1,126
spotify:track:6,TST000000006,Also Missing,First EP,Alpha,30000,house,Label A,0.8,9,1,126
"""
RB = """<?xml version="1.0" encoding="UTF-8"?>
<DJ_PLAYLISTS Version="1.0.0"><PRODUCT Name="rekordbox" Version="6.8.5" Company="AlphaTheta"/>
<COLLECTION Entries="2">
<TRACK TrackID="11" Name="Song One" Artist="Alpha" Comments="my note" TotalTime="30" Location="file://localhost/C:/Music/Alpha%20-%20Song%20One.flac"><TEMPO Inizio="0.1" Bpm="122.00" Metro="4/4" Battito="1"/><POSITION_MARK Name="drop" Type="0" Start="8.5" Num="0"/></TRACK>
<TRACK TrackID="12" Name="Unrelated" Artist="Nobody" Comments="keep me" TotalTime="100" Location="file://localhost/C:/Music/x.mp3"/>
</COLLECTION>
<PLAYLISTS><NODE Type="0" Name="ROOT" Count="1"><NODE Name="Mine" Type="1" KeyType="0" Entries="1"><TRACK Key="12"/></NODE></NODE></PLAYLISTS></DJ_PLAYLISTS>"""


@unittest.skipUnless(FF, "ffmpeg not installed")
class Journey(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.out, self.music, self.usb = self.tmp / "Data", self.tmp / "rekordbox", self.tmp / "USB"
        self.inc, self.lib, self.rev = self.tmp / "Incoming", self.tmp / "Library", self.tmp / "Review"
        for d in (self.music, self.usb, self.inc, self.lib, self.rev):
            d.mkdir(parents=True)
        intake.save_settings(self.out, {"incoming": str(self.inc), "library": str(self.lib), "review": str(self.rev), "music": [], "min_kbps": 320})
        self.app = ui.App([], self.out)
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), ui.make_handler(self.app))
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.server.server_port}"
        gig.VOLUME = lambda p: {"fs": "FAT32", "label": "GIG", "removable": True, "free": 8 * 10**9, "total": 16 * 10**9}

    def tearDown(self):
        gig.VOLUME = None
        self.server.shutdown()
        self.server.server_close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def get(self, path):
        with urllib.request.urlopen(self.base + path) as r:
            return json.loads(r.read())

    def post(self, path, body):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        req = urllib.request.Request(self.base + path, data=data, headers={"X-Collide-Token": self.app.token}, method="POST")
        with urllib.request.urlopen(req) as r:
            return json.loads(r.read())

    def upload(self, name, data):
        return self.post("/api/import?name=" + urllib.parse.quote(name), data)

    def job(self):
        self.post("/api/job", {})
        for _ in range(600):
            j = self.get("/api/job")
            if not j["running"] and j["finished"]:
                return j
            time.sleep(0.2)
        self.fail("the job never finished")

    def test_the_whole_week(self):
        # 1. launch: the page loads and an empty app answers
        with urllib.request.urlopen(self.base + "/") as r:
            self.assertIn(b"COLLIDE", r.read())
        self.assertEqual(self.get("/api/state")["progress"]["requested"], 0)

        # 2. import a playlist
        self.assertEqual(self.upload("Friday.csv", CSV.encode())["ok"], "playlist")
        self.post("/api/reload", {})
        s = self.get("/api/state")
        self.assertEqual((s["progress"]["requested"], s["missing_count"]), (6, 6))

        # 3. scan the folder rekordbox already uses, in place
        noise(self.music / "Alpha - Song One.flac", 30, 1)
        noise(self.music / "10 - Tengo Fe.flac", 30, 2, "-metadata", "artist=Blundetto feat. Chico Mann", "-metadata", "title=Tengo Fe")
        noise(self.music / "Ame Strong (Tout Est Bleu  Fransois K Remix).flac", 40, 3, "-metadata", "artist=GlubHouse", "-metadata", "title=Ame Strong")
        noise(self.music / "Zed - Forgotten One.flac", 30, 4)
        before = {p.name: p.stat().st_mtime_ns for p in self.music.iterdir()}
        self.assertTrue(self.post("/api/music", {"path": str(self.music)})["ok"])
        j = self.job()
        self.assertFalse(any(line.startswith("Stopped") for line in j["log"]), j["log"])
        s = self.get("/api/state")
        self.assertEqual((s["progress"]["verified"], s["progress"]["review"]), (2, 1))

        # 4. review the uncertain match, as a batch
        item = s["review"][0]
        self.assertIn("possible match only", item["why"][0])
        r = self.post("/api/review", {"ids": [item["id"]], "approve": True})
        self.assertEqual(r["progress"]["verified"], 3)
        self.assertEqual(r["review"], [])

        # 5. new audio arrives (dropped on the page), with a disguised program beside it
        noise(self.tmp / "new.flac", 30, 5)
        self.assertEqual(self.upload("Alpha - New Arrival.flac", (self.tmp / "new.flac").read_bytes())["ok"], "audio")
        (self.inc / "Alpha - Never Bought.mp3").write_bytes(b"MZ" + b"\0" * 5000)
        (self.inc / "installer.exe").write_bytes(b"MZ")
        self.job()
        s = self.get("/api/state")
        self.assertEqual(s["progress"]["verified"], 4)
        self.assertEqual([b["name"] for b in s["blocked"]], ["installer.exe"])
        self.assertIn("Alpha - New Arrival.flac", [p.name for p in self.lib.iterdir()])
        self.assertNotIn("Alpha - Never Bought.mp3", [p.name for p in self.lib.iterdir()])

        # what is still missing, and the one-purchase suggestion
        m = self.get("/api/missing")
        self.assertEqual(sorted(x["title"] for x in m["missing"]), ["Also Missing", "Never Bought"])
        self.assertEqual(m["plan"]["releases"][0]["release"], "First EP")

        # 6. a set order for the playlist, with scores and previews available
        o = self.get("/api/order?playlist=0&arc=peak")
        self.assertEqual(len(o["rows"]), 6)  # every track has a Spotify tempo, so all six are ordered
        n = next(t["n"] for t in s["tracks"] if t["title"] == "Song One")
        with urllib.request.urlopen(f"{self.base}/audio/{n}") as r:
            self.assertGreater(len(r.read(4096)), 1000)

        # 7. rekordbox: drop the collection, preview, write; the collection itself is not altered
        self.assertEqual(self.upload("collection.xml", RB.encode())["ok"], "rekordbox")
        self.post("/api/reload", {})
        prev = self.post("/api/rekordbox", {"profile": "simple", "apply": False})
        self.assertNotIn("error", prev)
        self.assertEqual(prev["collection"], 2)
        done = self.post("/api/rekordbox", {"profile": "simple", "apply": True})
        self.assertTrue(Path(done["written"]).is_file())
        self.assertEqual((self.out / "imports" / "rekordbox.xml").read_text(encoding="utf-8"), RB)
        self.assertIn('Comments="keep me"', Path(done["written"]).read_text(encoding="utf-8"))

        # 8. pack to the drive: checked, copied, read back
        chk = self.get("/api/pack?playlist=0&arc=peak&to=" + urllib.parse.quote(str(self.usb)))
        self.assertTrue(chk["blocked"])  # two tracks have no file
        self.assertIn("error", self.post("/api/pack", {"playlist": 0, "arc": "peak", "to": str(self.usb)}))
        self.assertEqual(list(self.usb.iterdir()), [])  # refused means nothing written
        rep = self.post("/api/pack", {"playlist": 0, "arc": "peak", "to": str(self.usb), "force": True})["report"]
        self.assertEqual((rep["verified"], rep["failed"], len(rep["missing"])), (4, [], 2))
        folder = Path(rep["folder"])
        listed = [l for l in (folder / "Friday.m3u8").read_text(encoding="utf-8").splitlines() if l and not l.startswith("#")]
        self.assertEqual(len(listed), 4)
        self.assertTrue(all((folder / l).is_file() for l in listed))
        again = self.post("/api/pack", {"playlist": 0, "arc": "peak", "to": str(self.usb), "force": True})["report"]
        self.assertEqual((again["copied"], again["already"], again["verified"]), (0, 4, 4))  # repeat run copies nothing

        # nothing in the existing music folder was touched at any point
        self.assertEqual({p.name: p.stat().st_mtime_ns for p in self.music.iterdir()}, before)


class Drive(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        (self.tmp / "a.mp3").write_bytes(b"x" * 1000)
        (self.tmp / "b.ogg").write_bytes(b"x" * 1000)
        (self.tmp / "c.flac").write_bytes(b"x" * 1000)

    def tearDown(self):
        gig.VOLUME = None
        shutil.rmtree(self.tmp, ignore_errors=True)

    def levels(self, fs, free=10**9, files=("a.mp3",)):
        gig.VOLUME = lambda p: {"fs": fs, "label": "", "removable": True, "free": free, "total": 2 * 10**9}
        return [(c["level"], c["text"]) for c in gig.usb_checks(self.tmp, [str(self.tmp / f) for f in files])]

    def test_filesystem_space_and_formats(self):
        self.assertEqual(self.levels("FAT32")[0][0], "ok")
        self.assertEqual(self.levels("exFAT")[0][0], "warn")
        ntfs = self.levels("NTFS")
        self.assertEqual(ntfs[0][0], "bad")
        self.assertIn("will not format", ntfs[0][1])
        self.assertEqual(self.levels("")[0][0], "warn")  # unknown is never reported as fine
        self.assertTrue(any(l == "bad" and "Not enough room" in t for l, t in self.levels("FAT32", free=500)))
        self.assertTrue(any(l == "bad" and "OGG" in t for l, t in self.levels("FAT32", files=("b.ogg",))))
        self.assertTrue(any(l == "warn" and "FLAC" in t for l, t in self.levels("FAT32", files=("c.flac",))))
        self.assertEqual(gig.usb_checks(self.tmp / "nope", [])[0]["level"], "bad")

    def test_a_copy_that_does_not_match_is_reported_and_an_existing_file_is_never_overwritten(self):
        from collide.core import Track

        t = Track(id="1", name="S", title="S", version="", artists=["A"], duration=10)
        usb = self.tmp / "usb"
        usb.mkdir()
        dest = usb / "COLLIDE" / "Set"
        dest.mkdir(parents=True)
        (dest / "01 - A - S.mp3").write_bytes(b"something else entirely")
        rep = gig.pack_verified("Set", [t], {"1": str(self.tmp / "a.mp3")}, usb)
        self.assertEqual((rep["copied"], rep["verified"]), (1, 1))
        self.assertEqual((dest / "01 - A - S.mp3").read_bytes(), b"something else entirely")
        self.assertTrue((dest / "01 - A - S (2).mp3").is_file())
        keep = gig._sha
        calls = {"n": 0}

        def flaky(p):
            calls["n"] += 1
            return "bad" if "usb2" in str(p) else keep(p)

        gig._sha = flaky
        try:
            (self.tmp / "usb2").mkdir()
            rep = gig.pack_verified("Set", [t], {"1": str(self.tmp / "a.mp3")}, self.tmp / "usb2")
        finally:
            gig._sha = keep
        self.assertEqual(rep["verified"], 0)
        self.assertEqual(len(rep["failed"]), 1)


if __name__ == "__main__":
    unittest.main()
