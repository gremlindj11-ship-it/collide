"""COLLIDE Web: Rekordbox XML parsing and the in-browser brain (same code as the desktop app, no files or threads)."""
import json
import unittest
from pathlib import Path

from collide import webcore

WEB = Path(__file__).resolve().parent.parent / "web"


class Keys(unittest.TestCase):
    def test_key_names(self):
        self.assertEqual([webcore.camelot(k) for k in ("Am", "C", "F#m", "Db", "8A", "1m", "", "X")], ["8A", "8B", "11A", "3B", "8A", "6A", "", ""])


class Xml(unittest.TestCase):
    def setUp(self):
        self.d = webcore.parse_rekordbox_xml((WEB / "demo.xml").read_text(encoding="utf-8"))

    def test_tracks_and_playlists(self):
        self.assertEqual(len(self.d["tracks"]), 120)
        t = self.d["tracks"][0]
        self.assertTrue(t["bpm"] and t["key"] and t["file"].endswith(".mp3") and t["grid"])
        self.assertEqual([p["name"] for p in self.d["playlists"]], ["Warm-up", "Peak time", "Late"])

    def test_beatgrid_from_tempo_markers(self):
        beats, nos = webcore.beats_from_grid([(0.5, 120.0, 1)], 30.0)
        self.assertAlmostEqual(beats[1] - beats[0], 0.5)
        self.assertEqual(list(nos[:5]), [1, 2, 3, 4, 1])

    def test_ideas_need_listening_and_respect_the_dial(self):
        b = webcore.Brain(self.d)
        self.assertEqual(b.next(0, "twist")["options"], [])  # no listening: no twist guesses
        b.load_rhythms(json.loads((WEB / "demo-rh.json").read_text()))
        for it in ("flow", "lift", "twist", "reset"):
            r = b.next(0, it)
            self.assertTrue(r["options"], it)
            self.assertTrue(all(o["source"] == "rec-0.11" for o in r["options"]))
        self.assertIn("a_to_b", b.transition(0, 1))

    def test_bundle_is_self_contained(self):
        import subprocess, sys, tempfile, zipfile
        subprocess.run([sys.executable, str(WEB / "build.py")], check=True, capture_output=True)
        with tempfile.TemporaryDirectory() as d:
            zipfile.ZipFile(WEB / "py.zip").extractall(d)
            code = "import sys; sys.path.insert(0, sys.argv[1]); from collide import webcore; import collide; assert collide.__file__.startswith(sys.argv[1])"
            subprocess.run([sys.executable, "-I", "-c", code, d], check=True)


if __name__ == "__main__":
    unittest.main()
