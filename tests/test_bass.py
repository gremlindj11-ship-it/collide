"""Bassline map, BASS IN/OUT cues and the bass swap in a blend. Synthetic audio only (made here, never downloaded)."""
import shutil
import tempfile
import unittest
import wave
from pathlib import Path

import numpy as np

from collide.intel import bass

SR = 22050


def kick(n):
    t = np.arange(n) / SR
    env = np.exp(-t * 28)
    return 0.9 * np.sin(2 * np.pi * (45 + 120 * np.exp(-t * 40)) * t) * env


def build(plan, bpm=128.0, path=None):
    """plan: list of (bars, parts) where parts is a set of 'kick', 'sub', 'roll', 'acid', 'hats'."""
    beat = int(round(60 / bpm * SR))
    out = []
    rng = np.random.default_rng(3)
    for bars, parts in plan:
        n = beat * 4 * bars
        x = np.zeros(n)
        t = np.arange(n) / SR
        for b in range(4 * bars):
            s = b * beat
            if "kick" in parts:
                x[s:s + beat] += kick(beat)
            if "roll" in parts:  # off-beat 8th rolling bass, 70 % of the beat long
                o = s + beat // 2
                ln = min(int(beat * 0.45), n - o)
                x[o:o + ln] += 0.5 * np.sign(np.sin(2 * np.pi * 55 * t[:ln])) * 0.6
            if "acid" in parts:  # 16th-note plucks with a fast decay, between the kicks
                for k in (1, 2, 3):
                    o = s + k * beat // 4
                    ln = min(beat // 4, n - o)
                    tt = np.arange(ln) / SR
                    x[o:o + ln] += 0.45 * np.sign(np.sin(2 * np.pi * 73 * tt)) * np.exp(-tt * 9)
            if "hats" in parts:
                for k in (2,):
                    o = s + k * beat // 4
                    ln = min(600, n - o)
                    x[o:o + ln] += 0.2 * rng.standard_normal(ln) * np.exp(-np.arange(ln) / 120)
        if "sub" in parts:
            x += 0.5 * np.sin(2 * np.pi * 49 * t)
        out.append(x)
    y = np.concatenate(out)
    y = (np.clip(y / (np.abs(y).max() + 1e-9) * 0.9, -1, 1) * 32767).astype("<i2")
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(y.tobytes())
    beats = np.arange(sum(b for b, _ in plan) * 4) * 60 / bpm
    return beats, (np.arange(len(beats)) % 4) + 1


@unittest.skipUnless(shutil.which("ffmpeg"), "needs ffmpeg")
class BassMapAudio(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def run_map(self, plan, **kw):
        beats, nos = build(plan, path=self.tmp / "t.wav", **kw)
        return bass.bass_map(str(self.tmp / "t.wav"), beats, nos)

    def test_kick_only_intro_then_rolling_bass_then_outro(self):
        m = self.run_map([(16, {"kick", "hats"}), (32, {"kick", "hats", "roll"}), (16, {"kick", "hats"})])
        self.assertEqual([(r["bar"], r["bars"]) for r in m["runs"]], [(16, 32)])
        c = bass.cues(m)
        self.assertEqual([(x["kind"], x["bar"]) for x in c], [("bass in", 16), ("bass out", 48)])
        self.assertGreater(m["confidence"], 0.5)

    def test_acid_plucks_count_as_bass(self):
        m = self.run_map([(16, {"kick"}), (16, {"kick", "acid"}), (8, {"kick"})])
        self.assertEqual([(r["bar"], r["bars"]) for r in m["runs"]], [(16, 16)])

    def test_break_with_bass_and_no_kick_is_bass(self):
        m = self.run_map([(8, {"kick", "hats"}), (16, {"sub", "hats"}), (16, {"kick", "hats", "sub"}), (8, {"hats"})])
        self.assertEqual([(r["bar"], r["bars"]) for r in m["runs"]], [(8, 32)])

    def test_half_time_tempo(self):
        m = self.run_map([(8, {"kick"}), (16, {"kick", "roll"}), (8, {"kick"})], bpm=85.0)
        self.assertEqual([(r["bar"], r["bars"]) for r in m["runs"]], [(8, 16)])

    def test_no_bass_anywhere_gives_no_cues(self):
        m = self.run_map([(32, {"kick", "hats"})])
        self.assertEqual(bass.cues(m), [])

    def test_bass_all_the_way_gives_no_cues(self):
        m = self.run_map([(32, {"kick", "roll"})])
        self.assertGreaterEqual(m["runs"][0]["bars"], 31)  # the last bar needs a beat after it
        self.assertEqual(bass.cues(m), [])  # nothing changes, so there is no moment to mark

    def test_no_grid_falls_back_to_tempo_estimate(self):
        build([(16, {"kick"}), (16, {"kick", "roll"}), (8, {"kick"})], path=self.tmp / "t.wav")
        m = bass.bass_map(str(self.tmp / "t.wav"), None, None, bpm_hint=128.0)
        self.assertEqual(m["grid"], "estimated")
        self.assertEqual(len(m["runs"]), 1)
        self.assertLessEqual(abs(m["runs"][0]["bar"] - 16), 1)


def fake(on, bpm=128.0, conf=0.9):
    bar = 240 / bpm
    return {"version": 1, "bars": [round(i * bar, 3) for i in range(len(on))], "on": on, "level": [0.6 if v else 0.1 for v in on],
            "runs": [], "confidence": conf}


class Swap(unittest.TestCase):
    def test_both_basses_in_the_blend_swap_on_a_phrase_line(self):
        a = fake([True] * 64 + [False] * 16)  # A's bass stops at bar 64
        b = fake([False] * 8 + [True] * 56)  # B's bass starts at bar 8
        s = bass.swap(a, b, a_out=a["bars"][48], b_in=0.0, overlap_bars=32)
        self.assertTrue(s["needed"])
        self.assertEqual(s["clash_bars"], list(range(8, 16)))
        self.assertEqual(s["swap_bar"], 8)
        self.assertAlmostEqual(s["swap_b_time"], b["bars"][8])

    def test_no_clash_when_a_bass_is_gone(self):
        a = fake([True] * 48 + [False] * 32)
        b = fake([False] * 16 + [True] * 48)
        s = bass.swap(a, b, a_out=a["bars"][48], b_in=0.0, overlap_bars=32)
        self.assertFalse(s["needed"])
        self.assertEqual(s["swap_bar"], 16)

    def test_b_without_bass_needs_nothing(self):
        s = bass.swap(fake([True] * 64), fake([False] * 64), 0.0, 0.0)
        self.assertIsNone(s["swap_bar"])
        self.assertFalse(s["needed"])

    def test_missing_map(self):
        self.assertIsNone(bass.swap(None, fake([True] * 16), 0, 0))
        self.assertIsNone(bass.swap({"error": "too short"}, fake([True] * 16), 0, 0))

    def test_unsure_map_gives_no_cues(self):
        m = fake([False] * 8 + [True] * 8, conf=0.1)
        m["runs"] = [{"bar": 8, "bars": 8, "start": m["bars"][8]}]
        self.assertEqual(bass.cues(m), [])


if __name__ == "__main__":
    unittest.main()
