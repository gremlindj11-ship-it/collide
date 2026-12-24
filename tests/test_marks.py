"""The fallback beat grid and the marks. Synthetic audio only (made here, never downloaded)."""
import json
import shutil
import tempfile
import unittest
import wave
from pathlib import Path

import numpy as np

from collide.intel import bass, marks, rhythm

SR = 22050


def track(plan, bpm, path, lead=0.0, seed=3):
    """plan: list of (bars, parts), parts from 'kick', 'sub', 'hats', 'clap'. `lead` seconds of silence first."""
    rng = np.random.default_rng(seed)
    beat = 60 / bpm
    bars = sum(b for b, _ in plan)
    x = np.zeros(int((lead + bars * 4 * beat + 0.5) * SR))

    def put(t, s):
        i = int(round((lead + t) * SR))
        s = s[: len(x) - i]
        x[i:i + len(s)] += s

    t = np.arange(int(0.25 * SR)) / SR
    kick = 0.9 * np.sin(2 * np.pi * (48 * t + 3 * (1 - np.exp(-t * 40)))) * np.exp(-t * 18)
    bar = 0
    for n, parts in plan:
        for b in range(bar * 4, (bar + n) * 4):
            if "kick" in parts:
                put(b * beat, kick)
            if "clap" in parts and b % 4 in (1, 3):
                put(b * beat, 0.4 * rng.normal(size=1800) * np.exp(-np.arange(1800) / 400))
            if "hats" in parts:
                put((b + 0.5) * beat, 0.2 * np.diff(rng.normal(size=700)) * np.exp(-np.arange(699) / 150))
            if "sub" in parts:
                k = np.arange(int(beat * SR)) / SR
                put(b * beat, 0.3 * np.sin(2 * np.pi * 55 * k))
        bar += n
    x = np.clip(x + 0.0005 * rng.normal(size=len(x)), -1, 1)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(SR)
        w.writeframes((x * 32000).astype("<i2").tobytes())
    return str(path)


FULL = {"kick", "sub", "hats", "clap"}
PLAN = [(16, {"kick", "hats"}), (32, FULL), (16, {"hats", "clap"}), (32, FULL), (16, {"hats", "clap"})]


@unittest.skipUnless(shutil.which("ffmpeg"), "needs ffmpeg")
class TestMarks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp())
        cls.r = rhythm.analyse(track(PLAN, 133.0, cls.tmp / "a.wav"))

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_a_track_rekordbox_never_saw_gets_a_map(self):
        self.assertNotIn("error", self.r)
        self.assertEqual(self.r["grid"], "estimated")
        self.assertAlmostEqual(self.r["bpm"], 133.0, delta=0.05)
        self.assertGreaterEqual(self.r["bar_conf"], marks.SURE_BAR)

    def test_marks_land_on_the_real_changes(self):
        got = {m["bar"]: m["kind"] for m in self.r["marks"] if m["kind"] != "mix in"}
        self.assertEqual(set(got), {48, 64, 96})
        self.assertEqual((got[48], got[64], got[96]), ("bass out", "drop", "mix out"))
        for m in self.r["marks"]:
            self.assertAlmostEqual(m["start"], m["bar"] * 240 / 133.0, delta=0.06)

    def test_no_marks_where_nothing_changes(self):
        r = rhythm.analyse(track([(64, FULL)], 128.0, self.tmp / "flat.wav"))
        self.assertEqual([m for m in r["marks"] if m["kind"] != "mix in"], [])

    def test_no_marks_when_the_bar_line_is_unsure(self):
        n = 64 * 4
        beats = np.arange(n) * 0.5
        e, f = np.ones((n * 43, 3)), np.ones((n * 43, 3))
        e[5000:8000, 0] = 0.01
        self.assertTrue(marks.marks(e, f, 86.0, 0.0, beats, np.arange(n) % 4 + 1, 1.0)["marks"])
        unsure = marks.marks(e, f, 86.0, 0.0, beats, np.arange(n) % 4 + 1, 0.6)
        self.assertEqual(unsure["marks"], [])
        self.assertTrue(unsure["note"])

    def test_noise_without_a_beat_is_refused(self):
        rng = np.random.default_rng(1)
        p = self.tmp / "noise.wav"
        t = np.arange(40 * SR) / SR
        x = 0.2 * np.sin(2 * np.pi * 110 * t) + 0.02 * rng.normal(size=len(t))
        with wave.open(str(p), "wb") as w:
            w.setnchannels(1), w.setsampwidth(2), w.setframerate(SR)
            w.writeframes((x * 32000).astype("<i2").tobytes())
        self.assertEqual(rhythm.analyse(str(p)).get("error"), "no steady beat found")

    def test_a_wrong_tempo_in_the_file_is_not_believed(self):
        for hint in (97.0, 66.5, 199.5, 266.0):
            self.assertAlmostEqual(rhythm.analyse(str(self.tmp / "a.wav"), None, None, hint)["bpm"], 133.0, delta=0.05)

    def test_a_file_cut_just_after_its_first_beat(self):
        x = rhythm._decode(str(self.tmp / "a.wav"))
        real = rhythm._decode
        try:
            for ms in (10, 20, 30, 50):
                rhythm._decode = lambda p: x[int(ms * rhythm.SR / 1000):]
                r = rhythm.analyse("x")
                json.dumps(r, allow_nan=False)
                self.assertGreaterEqual(r["mix_in"], 0)
                self.assertEqual({m["bar"] for m in r["marks"] if m["kind"] != "mix in"}, {48, 64, 96})
        finally:
            rhythm._decode = real

    def bars(self, low, hits):
        """Marks for made-up bars: low end on/off and hits on/off, one number per bar."""
        fr, per = 86.0, 172  # 2 s bars
        e, f = np.ones((len(low) * per, 3)), np.zeros((len(low) * per, 3))
        e[:, 0] = np.repeat(np.where(low, 1.0, 0.01), per)
        f[::8] = np.repeat(np.asarray(hits, float), per)[::8, None]
        beats = np.arange(len(low) * 4 + 1) * 0.5
        return {m["kind"]: m["bar"] for m in marks.marks(e, f, fr, 0.0, beats, np.arange(len(beats)) % 4 + 1)["marks"]}

    def test_a_stab_or_fill_in_a_break_does_not_move_the_mark(self):
        for stab in (19, 45):
            low = np.ones(80, bool)
            low[16:48] = False
            low[stab] = True
            got = self.bars(low, np.ones(80))
            self.assertEqual((got["bass out"], got["drop"]), (16, 48))
        low = np.ones(80, bool)
        low[30] = False
        self.assertEqual(set(self.bars(low, np.ones(80))), {"mix in"})

    def test_mix_in_and_drop_need_hits(self):
        low, hits = np.ones(80, bool), np.ones(80)
        hits[:16] = 0
        self.assertEqual(self.bars(low, hits)["mix in"], 16)
        low[32:48] = False
        hits[48:] = 0
        self.assertIn("bass in", self.bars(low, hits))

    def test_a_tempo_change_is_refused_not_averaged(self):
        a, b = (rhythm._decode(track([(32, FULL)], bpm, self.tmp / f"{bpm}.wav")) for bpm in (120.0, 131.0))
        self.assertIsNone(rhythm.find_grid(*rhythm._bands(np.concatenate([a, b]))))

    def test_bass_map_also_works_without_a_grid(self):
        m = bass.bass_map(str(self.tmp / "a.wav"))
        self.assertEqual(m["grid"], "estimated")
        self.assertNotIn("error", m)

    def test_no_build_guess_among_marks(self):
        self.assertTrue({m["kind"] for m in self.r["marks"]} <= {"mix in", "bass in", "drop", "bass out", "mix out"})


if __name__ == "__main__":
    unittest.main()
