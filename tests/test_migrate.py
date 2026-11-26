"""Migration out of a fragile folder: copies are verified, nothing is overwritten, and verify catches a lost cue."""
import shutil
import tempfile
import unittest
from pathlib import Path

from collide import migrate


class Migrate(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.src, self.dest, self.out = self.tmp / "downloads", self.tmp / "Music" / "Moved in", self.tmp / "Data"
        self.src.mkdir()
        (self.src / "a.mp3").write_bytes(b"A" * 5000)
        (self.src / "b.mp3").write_bytes(b"B" * 5000)
        self.db = {"tracks": [
            {"id": "1", "title": "A", "artist": "x", "path": str(self.src / "a.mp3"), "music": True, "exists": True, "cues": 3, "rating": 5},
            {"id": "2", "title": "B", "artist": "y", "path": str(self.src / "b.mp3"), "music": True, "exists": True, "cues": 0, "rating": 0},
            {"id": "3", "title": "C", "artist": "z", "path": str(self.tmp / "elsewhere.mp3"), "music": True, "exists": True, "cues": 0, "rating": 0}]}
        self.keep = migrate.rblink.load
        migrate.rblink.load = lambda d: self.db

    def tearDown(self):
        migrate.rblink.load = self.keep
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_plan_copy_verify(self):
        p = migrate.plan(self.out, str(self.src), str(self.dest))
        self.assertEqual([r["id"] for r in p["tracks"]], ["1", "2"])
        self.dest.mkdir(parents=True)
        (self.dest / "b.mp3").write_bytes(b"something else")  # must never be overwritten
        r = migrate.copy(self.out)
        self.assertEqual(r["ok"], 1)
        self.assertEqual((self.dest / "b.mp3").read_bytes(), b"something else")
        self.assertEqual((self.dest / "a.mp3").read_bytes(), b"A" * 5000)
        self.assertTrue((self.src / "a.mp3").is_file())  # originals stay
        self.assertEqual(migrate.verify(self.out)["ok"], 0)  # Rekordbox not relocated yet
        self.db["tracks"][0].update(path=str(self.dest / "a.mp3"))
        self.db["tracks"][1].update(path=str(self.dest / "b.mp3"), cues=0)
        v = migrate.verify(self.out)
        self.assertEqual(v["ok"], 2)
        self.db["tracks"][0]["cues"] = 2  # a cue lost along the way must be reported
        self.assertIn("cues 3 -> 2", migrate.verify(self.out)["tracks"][0]["check"])


if __name__ == "__main__":
    unittest.main()
