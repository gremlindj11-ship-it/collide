"""Rhythm analysis on generated drum patterns with known answers, transition plans, and the taste model."""
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import numpy as np

from collide import taste
from collide.intel import pair, rhythm
from test_intake import FF

SR = 44100


def pattern(path, bpm, kick_beats, hat_offset=0.25, swing=0.0, bars=48, bass=False):
    """A drum loop: kicks on the given beats of each bar, hats on the off-beat 16ths (optionally swung)."""
    beat = 60 / bpm
    n = int(bars * 4 * beat * SR) + SR
    x = np.zeros(n, dtype=np.float32)
    t = np.arange(int(0.12 * SR)) / SR
    kick = (np.sin(2 * np.pi * 55 * t) * np.exp(-t * 30)).astype(np.float32)
    hat = (np.random.default_rng(1).standard_normal(int(0.03 * SR)) * np.exp(-np.arange(int(0.03 * SR)) / 300)).astype(np.float32) * 0.3
    for b in range(bars * 4):
        s = int(b * beat * SR)
        if b % 4 in kick_beats:
            x[s:s + len(kick)] += kick
        for off in (hat_offset + swing, 0.75 + swing):
            h = int((b + off) * beat * SR)
            x[h:h + len(hat)] += hat
    if bass:
        tt = np.arange(n) / SR
        x += (0.15 * np.sin(2 * np.pi * 45 * tt)).astype(np.float32)
    raw = Path(path).with_suffix(".raw")
    (np.clip(x, -1, 1) * 32000).astype("<i2").tofile(raw)
    subprocess.run([FF, "-v", "error", "-y", "-f", "s16le", "-ar", str(SR), "-ac", "1", "-i", str(raw), str(path)], check=True)
    return [i * beat for i in range(bars * 4)], [(i % 4) + 1 for i in range(bars * 4)]


@unittest.skipUnless(FF, "ffmpeg not installed")
class Rhythm(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_four_to_the_floor_vs_broken_and_swing(self):
        g = pattern(self.tmp / "house.flac", 124, {0, 1, 2, 3})
        house = rhythm.analyse(str(self.tmp / "house.flac"), *g)
        g = pattern(self.tmp / "breaks.flac", 130, {0, 2}, swing=0.0)
        breaks = rhythm.analyse(str(self.tmp / "breaks.flac"), *g)
        g = pattern(self.tmp / "swung.flac", 124, {0, 1, 2, 3}, swing=0.075)
        swung = rhythm.analyse(str(self.tmp / "swung.flac"), *g)
        self.assertEqual(house["feel"], "four to the floor")
        self.assertNotEqual(breaks["feel"], "four to the floor")
        self.assertLess(house["swing"], 25)
        self.assertGreater(swung["swing"], 60)
        self.assertAlmostEqual(house["bpm"], 124, delta=0.5)
        self.assertEqual(len(house["peaks"]), 400)

    def test_without_a_grid_beats_are_estimated_and_labelled(self):
        pattern(self.tmp / "h.flac", 126, {0, 1, 2, 3})
        r = rhythm.analyse(str(self.tmp / "h.flac"), None, None, 126)
        self.assertEqual(r["grid"], "estimated")
        r = rhythm.analyse(str(self.tmp / "h.flac"), None, None, 0)  # no tempo either: COLLIDE finds it
        self.assertEqual(r["grid"], "estimated")
        self.assertAlmostEqual(r["bpm"], 126, delta=0.1)


class Plans(unittest.TestCase):
    R = {"feel": "four to the floor", "density": 0.6, "four_floor": 0.7, "syncopation": 0.4, "swing": 0, "bass": 0.8, "energy": 0.7,
         "sections": [{"bar": 0, "bars": 16, "start": 0, "label": "intro", "energy": 0.4, "drums": 0.5, "bass": 0.2}, {"bar": 16, "bars": 64, "start": 30, "label": "main", "energy": 0.8, "drums": 0.8, "bass": 0.9},
                      {"bar": 80, "bars": 16, "start": 160, "label": "outro", "energy": 0.4, "drums": 0.5, "bass": 0.3}], "mix_in": 0, "mix_out": 160, "drop": 30}

    def test_easy_vs_creative_vs_risky(self):
        a = {"bpm": 124, "key": "8A", "genres": ["house"]}
        same = pair.plan(a, {"bpm": 125, "key": "8A", "genres": ["house"]}, self.R, self.R)
        self.assertEqual(same["kind"], "smooth")
        self.assertTrue(any("swap the bass" in l for l in same["plan"]))
        half = pair.plan({"bpm": 87, "key": "8A", "genres": ["dub"]}, {"bpm": 174, "key": "8A", "genres": ["jungle"]}, self.R, dict(self.R, feel="broken"))
        self.assertIn("tempo pivot", half["tags"])
        self.assertGreater(half["creative"], same["creative"])
        wreck = pair.plan(a, {"bpm": 100, "key": "3B", "genres": ["house"]}, self.R, self.R)
        self.assertEqual(wreck["kind"], "risky")
        self.assertIn("cut", " ".join(wreck["plan"]))
        nodata = pair.plan(a, {"bpm": 125, "key": "8A"}, None, None)
        self.assertFalse(nodata["rhythm"])

    def test_taste_needs_enough_marks_and_learns_direction(self):
        few = [([0.1, 0, 0, 0, 0, 0, 0, 0], 1, 1.0)] * 5
        self.assertIsNone(taste.fit(few))
        ex = [([0, 0, 0, 0.9, 0, 1, 0, 0], 1, 1.0)] * 6 + [([0, 0, 0, 0.0, 0, 0, 0, 0], 0, 1.0)] * 6  # likes cross-genre feel changes
        w = taste.fit(ex)
        self.assertGreater(taste.score(w, [0, 0, 0, 0.9, 0, 1, 0, 0]), 0.7)
        self.assertLess(taste.score(w, [0, 0, 0, 0, 0, 0, 0, 0]), 0.3)


if __name__ == "__main__":
    unittest.main()
