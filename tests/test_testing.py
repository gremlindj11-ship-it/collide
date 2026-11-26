"""Listening tests: saving, report, and the /test page through the real local server."""
import json
import tempfile
import unittest
import urllib.request
from pathlib import Path

from collide import testing
from test_desk import Desk


class Report(unittest.TestCase):
    def test_clean_keeps_only_known_fields(self):
        r = testing.clean({"kind": "lift", "marks": ["good", "evil"], "note": "x" * 5000, "manual_in": "12.345", "rank": "2", "extra": 1})
        self.assertEqual(r["kind"], "lift")
        self.assertEqual(r["marks"], ["good"])
        self.assertEqual(len(r["note"]), 1000)
        self.assertEqual(r["manual_in"], 12.35)
        self.assertNotIn("extra", r)
        self.assertEqual(testing.clean({"kind": "drop table"})["kind"], "manual")

    def test_report_has_names_readings_reasons_and_feedback(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "tests.jsonl"
            a = {"title": "Track One", "artist": "X", "bpm": 130, "key": "8A", "styles": ["House", "Techno"], "four": 0.9, "energy": 0.8, "density": 0.7, "bass": 0.5, "mix_out": 300, "mix_in": 16}
            b = {"title": "Track Two", "artist": "Y", "bpm": 175, "key": "3A", "styles": ["Jungle"], "four": 0.2, "energy": 0.85, "density": 0.9, "bass": 0.7, "mix_out": 280, "mix_in": 32}
            rec = {"why": ["a different sound", "4/4 into broken"], "links": ["3:4 pivot"], "fits": ["twist"], "kind": "creative", "ease": 55, "tempo": "4:3 pivot", "plan": ["Bring B in from 0:32."]}
            testing.save(f, {"kind": "twist", "marks": ["good", "interesting"], "note": "the pivot works on the breakdown", "a": a, "b": b, "rec": rec, "manual_in": 40.0, "manual_out": 296.0})
            testing.save(f, {"kind": "flow", "marks": ["bad"], "note": "", "a": a, "b": a, "rec": rec})
            testing.save(f, {"kind": "flow", "marks": ["predictable"], "note": "changed my mind", "a": a, "b": a, "rec": rec})  # replaces the line above
            tests = testing.load(f)
            self.assertEqual(len(tests), 2)
            md = testing.report(tests, {"version": "0.10.0", "library": "549 tracks"})
            for s in ("Track One", "Track Two", "Jungle", "4/4 into broken", "3:4 pivot", "the pivot works", "interesting", "| twist | 1 | 1 | 0 | 0 | 1 | 100% of 1 |",
                      "| flow | 1 | 0 | 0 | 1 | 0 | – |", "yours A out 4:56 / B in 0:40", "Prompt for the reviewer", "549 tracks"):
                self.assertIn(s, md)

    def test_blind_table_counts_each_source(self):
        a = {"title": "One", "artist": "X"}
        tests = [{"kind": "blind", "intent": "twist", "sources": ["collide"], "marks": ["good"], "a": a, "b": {"title": "Two", "artist": "Y"}},
                 {"kind": "blind", "intent": "twist", "sources": ["keybpm", "rbrule"], "marks": ["bad", "predictable"], "a": a, "b": {"title": "Three", "artist": "Z"}}]
        md = testing.report(tests, {"version": "x"})
        self.assertIn("| COLLIDE (intention) | 1 | 1 | 0 | 0 | 0 | 100% of 1 |", md)
        self.assertIn("| Baseline: BPM + key only | 1 | 0 | 1 | 1 | 0 | 0% of 1 |", md)
        self.assertIn("BLIND (twist; source: Baseline: BPM + key only, Baseline: Rekordbox-style rule", md)

    def test_empty_report(self):
        self.assertIn("No tests saved yet", testing.report([], {"version": "x"}))


class Page(Desk):
    def test_test_page_and_endpoints(self):
        page = urllib.request.urlopen(self.base + "/test").read().decode()
        self.assertIn("COLLIDE · TEST", page)
        self.assertIn(self.app.token, page)
        tr = json.loads(urllib.request.urlopen(self.base + "/api/test/tracks").read())["tracks"]
        self.assertTrue(tr)
        n = tr[0]["n"]
        ideas = json.loads(urllib.request.urlopen(self.base + f"/api/test/ideas?n={n}&kind=flow").read())
        self.assertEqual(ideas["a"]["n"], n)
        others = [t["n"] for t in tr if t["n"] != n]
        if others:
            r = self.post("/api/test/save", {"a": n, "b": others[0], "kind": "twist", "marks": ["interesting"], "note": "test"})
            self.assertTrue(r["ok"])
        rep = json.loads(urllib.request.urlopen(self.base + "/api/test/report").read())
        self.assertTrue(Path(rep["file"]).is_file())
        self.assertIn("listening test report", rep["md"])

    def test_blind_hides_sources_until_the_report(self):
        tr = json.loads(urllib.request.urlopen(self.base + "/api/test/tracks").read())["tracks"]
        n = tr[0]["n"]
        r = json.loads(urllib.request.urlopen(self.base + f"/api/test/blind?n={n}&kind=lift").read())
        for it in r["ideas"]:
            self.assertEqual((it["why"], it["links"], it["changes"]), ([], [], {}))
            self.assertNotIn("fits", it)
            self.assertNotIn("source", json.dumps(it))
        if r["ideas"]:
            b = r["ideas"][0]["n"]
            self.post("/api/test/save", {"a": n, "b": b, "kind": "blind", "blind": True, "intent": "lift", "marks": ["good"]})
            rec = [json.loads(l) for l in (self.out / "tests.jsonl").read_text().splitlines()][-1]
            self.assertEqual((rec["kind"], rec["intent"]), ("blind", "lift"))
            self.assertTrue(rec["sources"] and rec["sources"] != ["unknown"])
            md = json.loads(urllib.request.urlopen(self.base + "/api/test/report").read())["md"]
            self.assertIn("Blind comparison", md)

    def test_save_refuses_without_token(self):
        req = urllib.request.Request(self.base + "/api/test/save", data=b"{}", method="POST")
        with self.assertRaises(urllib.error.HTTPError):
            urllib.request.urlopen(req)

    def test_workspace_page_sources_and_crate(self):  # covered in test_desk; not repeated here
        pass


if __name__ == "__main__":
    unittest.main()
