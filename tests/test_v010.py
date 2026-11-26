"""COLLIDE 0.10: style model plumbing, intentions, groove-family rules. Synthetic data only; no model download."""
import hashlib
import json
import os
import tempfile
import time
import unittest
from pathlib import Path

import numpy as np

from collide.intel import intent, pair, styles, worker


def rh(energy=0.8, density=0.7, bass=0.5, four=None, emb=None, swing=0, feel="mostly 4/4"):
    secs = [{"start": 0.0, "bars": 16, "label": "intro"}, {"start": 30.0, "bars": 32, "label": "main"}, {"start": 150.0, "bars": 16, "label": "outro"}]
    r = {"energy": energy, "density": density, "bass": bass, "swing": swing, "feel": feel, "four_floor": 0.6, "syncopation": 0.3,
         "sections": secs, "mix_in": 0.0, "mix_out": 150.0, "drop": 30.0, "seconds": 200.0}
    if four is not None:
        r["four"] = four
    if emb is not None:
        r["emb"] = emb
    return r


class FrontEnd(unittest.TestCase):
    def test_filterbank_shipped_and_shaped(self):
        fb = styles._filterbank()
        self.assertEqual(fb.shape, (96, 257))
        self.assertTrue((fb >= 0).all())

    def test_melspec_shape_and_range(self):
        x = np.random.default_rng(0).standard_normal(16000 * 3).astype(np.float32) * 0.1
        m = styles.melspec(x)
        self.assertEqual(m.shape[1], 96)
        self.assertEqual(m.shape[0], 1 + (len(x) - 512) // 256)
        self.assertTrue(np.isfinite(m).all() and (m >= 0).all())

    def test_cosine(self):
        self.assertAlmostEqual(styles.cosine([1, 0], [1, 0]), 1.0, places=6)
        self.assertIsNone(styles.cosine(None, [1]))


class ModelDownload(unittest.TestCase):
    def test_checksum_mismatch_is_never_used(self):
        with tempfile.TemporaryDirectory() as d:
            ok = styles.ensure_model(Path(d), fetch=lambda u: b"not the model")
            self.assertFalse(ok)
            self.assertFalse((Path(d) / f"{styles.MODEL}.onnx").exists())

    def test_matching_checksum_is_kept(self):
        data, meta = b"pretend model bytes", json.dumps({"classes": ["A---B"]}).encode()
        old = styles.SHA256
        styles.SHA256 = hashlib.sha256(data).hexdigest()
        try:
            with tempfile.TemporaryDirectory() as d:
                ok = styles.ensure_model(Path(d), fetch=lambda u: meta if u.endswith(".json") else data)
                self.assertTrue(ok)
                self.assertEqual((Path(d) / f"{styles.MODEL}.onnx").read_bytes(), data)
                self.assertTrue(styles.ensure_model(Path(d), fetch=lambda u: self.fail("should not fetch again")))
        finally:
            styles.SHA256 = old


class GrooveRules(unittest.TestCase):
    def test_family_change_uses_model_reading(self):
        self.assertTrue(pair._feel_change(rh(four=0.9), rh(four=0.2)))
        self.assertFalse(pair._feel_change(rh(four=0.9, feel="broken"), rh(four=0.8, feel="four to the floor")))
        self.assertTrue(pair._feel_change(rh(feel="broken"), rh(feel="four to the floor")))  # no model: old reading

    def test_saturated_swing_is_ignored(self):
        self.assertIsNone(pair._swing(rh(swing=100)))
        self.assertEqual(pair._swing(rh(swing=40)), 40)

    def test_embedding_drives_genre_distance(self):
        a, b = {"bpm": 128, "key": "8A", "genres": ["House"]}, {"bpm": 128, "key": "8A", "genres": ["House"]}
        p = pair.plan(a, b, rh(emb=[1, 0, 0]), rh(emb=[0, 1, 0]))
        self.assertIn("cross-genre", p["tags"])  # same tag, but they do not sound alike
        p2 = pair.plan(a, b, rh(emb=[1, 0, 0]), rh(emb=[1, 0.05, 0]))
        self.assertNotIn("cross-genre", p2["tags"])


class Intentions(unittest.TestCase):
    def setUp(self):
        rs = [rh(energy=e, density=d, bass=b) for e, d, b in zip(np.linspace(0.6, 0.9, 30), np.linspace(0.5, 0.95, 30), np.linspace(0.2, 0.9, 30))]
        self.ctx = intent.Context(rs, list(np.linspace(0.3, 0.9, 200)))
        self.base = {"bpm": 128, "key": "8A", "genres": []}

    def d(self, ra, rb, sim):
        return intent.describe(pair.plan(self.base, self.base, ra, rb), ra, rb, sim, self.ctx)

    def test_lift_and_reset_follow_intensity(self):
        up = self.d(rh(0.65, 0.55, 0.3, four=0.9), rh(0.88, 0.9, 0.85, four=0.9), 0.8)
        self.assertIn("lift", up["fits"])
        self.assertNotIn("reset", up["fits"])
        self.assertNotIn("flow", up["fits"])
        down = self.d(rh(0.88, 0.9, 0.85, four=0.9), rh(0.65, 0.55, 0.3, four=0.9), 0.8)
        self.assertIn("reset", down["fits"])
        self.assertIn("calmer", down["why"])

    def test_flow_needs_closeness_and_steady_energy(self):
        same = self.d(rh(0.75, 0.7, 0.5, four=0.9), rh(0.76, 0.71, 0.5, four=0.88), 0.85)
        self.assertIn("flow", same["fits"])
        far = self.d(rh(0.75, 0.7, 0.5, four=0.9), rh(0.76, 0.71, 0.5, four=0.88), 0.35)
        self.assertNotIn("flow", far["fits"])  # nothing close: no fake flow

    def test_twist_needs_a_change_and_a_workable_blend(self):
        t = self.d(rh(0.75, 0.7, 0.5, four=0.9), rh(0.76, 0.72, 0.5, four=0.15), 0.4)
        self.assertIn("twist", t["fits"])
        self.assertIn("4/4 into broken", t["why"])
        wreck = intent.describe({"ease": 10, "tags": [], "reasons": []}, rh(four=0.9), rh(four=0.1), 0.3, self.ctx)
        self.assertNotIn("twist", wreck["fits"])

    def test_no_claims_without_listening(self):
        r = intent.describe({"ease": 90, "tags": [], "reasons": ["tempo 9% apart even at half/double time: cut"]}, None, None, None, self.ctx)
        self.assertEqual(r["fits"], [])
        self.assertEqual(r["links"], [])
        self.assertLess(r["keys"]["twist"], 0)

    def test_no_numbers_in_reasons(self):
        r = self.d(rh(0.65, 0.55, 0.3, four=0.9), rh(0.88, 0.9, 0.85, four=0.2), 0.5)
        self.assertTrue(all(not any(ch.isdigit() for ch in w.replace("4/4", "")) for w in r["why"]))


class StyleWorker(unittest.TestCase):
    def test_styles_pass_runs_after_rhythm_and_is_cached(self):
        with tempfile.TemporaryDirectory() as d:
            out = Path(d)
            f = out / "t.wav"
            f.write_bytes(b"x" * 100)

            class Fake:
                calls = 0

                def analyse(self, path):
                    Fake.calls += 1
                    return {"version": styles.VERSION, "styles": [["House", 0.5]], "four": 0.9, "emb": [1.0, 0.0]}

            w = worker.Worker(out, lambda: False, lambda p: None)
            w.cache[w.key(str(f))] = {"version": 2, "energy": 0.8}  # rhythm already known
            w.sstate["model"] = True
            w.styler = Fake()
            w.queue([(str(f), 128.0, False)])
            for _ in range(100):
                if w.get_style(str(f)):
                    break
                time.sleep(0.1)
            self.assertEqual(w.get_style(str(f))["four"], 0.9)
            w.stop()  # results are published before they are written: stop() flushes (this was the intermittent failure)
            self.assertTrue((out / "styles.json").is_file())
            w.queue([(str(f), 128.0, False)])
            self.assertEqual(w.stodo, [])  # cached: never analysed twice

    def test_styles_pause_for_rekordbox(self):
        with tempfile.TemporaryDirectory() as d:
            out = Path(d)
            f = out / "t.wav"
            f.write_bytes(b"x")
            w = worker.Worker(out, lambda: True, lambda p: None)
            w.cache[w.key(str(f))] = {"version": 2}
            w.sstate["model"] = True
            w.styler = type("F", (), {"analyse": lambda self, p: (_ for _ in ()).throw(AssertionError("ran while Rekordbox open"))})()
            w.queue([(str(f), 128.0, False)])
            time.sleep(1.0)
            self.assertIsNone(w.get_style(str(f)))
            w.stop()


if __name__ == "__main__":
    unittest.main()
