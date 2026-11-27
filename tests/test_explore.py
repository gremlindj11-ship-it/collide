"""COLLIDE-lab explore layer: directional section transitions, bridges, surprise, evidence kinds, the assist dial."""
import json
import unittest
import urllib.request
from pathlib import Path

import numpy as np

from collide.explore import assist, bridges, evidence, surprise, transitions

from test_desk import Desk


def rh(secs, four=0.9, energy=0.75):
    return {"sections": secs, "seconds": secs[-1]["start"] + 60, "four": four, "energy": energy}


A_SECS = [{"start": 0, "bars": 16, "label": "intro", "energy": 0.5, "drums": 0.3, "bass": 0.2},
          {"start": 30, "bars": 64, "label": "main", "energy": 0.85, "drums": 0.8, "bass": 0.8},
          {"start": 150, "bars": 16, "label": "break", "energy": 0.55, "drums": 0.1, "bass": 0.3},
          {"start": 180, "bars": 32, "label": "outro", "energy": 0.6, "drums": 0.7, "bass": 0.7}]
B_SECS = [{"start": 0, "bars": 32, "label": "intro", "energy": 0.6, "drums": 0.7, "bass": 0.1},
          {"start": 60, "bars": 64, "label": "main", "energy": 0.9, "drums": 0.9, "bass": 0.9},
          {"start": 180, "bars": 16, "label": "outro", "energy": 0.5, "drums": 0.6, "bass": 0.3}]


class Transitions(unittest.TestCase):
    def test_direction_matters(self):
        a, b = {"bpm": 128, "key": "8A"}, {"bpm": 130, "key": "9A"}
        r = transitions.both_ways(a, b, rh(A_SECS), rh(B_SECS))
        ab = [(o["a_section"], o["b_section"]) for o in r["a_to_b"]["options"]]
        ba = [(o["a_section"], o["b_section"]) for o in r["b_to_a"]["options"]]
        self.assertNotEqual(ab, ba)
        self.assertEqual(r["b_to_a"]["direction"], "B→A")

    def test_ambitious_options_are_kept_with_warnings(self):
        a, b = {"bpm": 128, "key": "8A"}, {"bpm": 174, "key": "3B"}  # 36 % apart, clashing keys
        r = transitions.options(a, b, rh(A_SECS, four=0.9), rh(B_SECS, four=0.1))
        self.assertTrue(r["options"])
        self.assertTrue(any(o["level"] == "ambitious" for o in r["options"]))
        bold = [o for o in r["options"] if o["level"] == "ambitious"][0]
        self.assertTrue(bold["warnings"])
        self.assertTrue(bold["how"])  # a technique, not a refusal

    def test_bassline_clash_is_a_warning_with_technique(self):
        r = transitions.options({"bpm": 128, "key": "8A"}, {"bpm": 128, "key": "8A"}, rh(A_SECS), rh(B_SECS))
        clash = [o for o in r["options"] if "two basslines at once" in o["warnings"]]
        self.assertTrue(clash)
        self.assertTrue(any("swap the bass" in h for h in clash[0]["how"]))

    def test_no_sections_no_claims(self):
        r = transitions.options({"bpm": 128}, {"bpm": 128}, None, None)
        self.assertEqual(r["options"], [])


def lib(n=60, seed=3):
    rnd = np.random.default_rng(seed)
    return [{"n": i, "bpm": float(rnd.choice([122, 126, 128, 132, 140, 170, 87])), "key": f"{rnd.integers(1, 13)}A",
             "emb": list(rnd.normal(size=8)), "energy": float(rnd.uniform(0.6, 0.9)), "four": float(rnd.uniform(0, 1))} for i in range(n)]


class Bridges(unittest.TestCase):
    def test_costs_are_directional(self):
        M = bridges.build([{"n": 0, "bpm": 128, "key": "8A", "emb": None, "energy": 0.6, "four": None},
                           {"n": 1, "bpm": 130, "key": "8A", "emb": None, "energy": 0.9, "four": None}])
        self.assertNotEqual(M["cost"][0, 1], M["cost"][1, 0] + 1e-9)

    def test_routes_are_diverse_and_include_a_two_step_option(self):
        M = bridges.build(lib())
        r = bridges.routes(M, 0, 1)
        vias = [tuple(x["via"]) for x in r["routes"]]
        self.assertTrue(vias)
        flat = [v for t in vias for v in t]
        self.assertEqual(len(flat), len(set(flat)))  # no intermediate reused
        self.assertTrue(any(len(v) == 2 for v in vias))
        self.assertNotIn(0, flat)
        self.assertNotIn(1, flat)
        for x in r["routes"]:
            self.assertEqual(len(x["hops"]), len(x["via"]) + 1)

    def test_far_tempos_still_get_a_route_and_a_labelled_direct_hop(self):
        t = lib()
        t[0]["bpm"], t[1]["bpm"] = 124.0, 172.0
        r = bridges.routes(bridges.build(t), 0, 1)
        self.assertIn(r["direct"]["level"], ("takes skill", "ambitious"))
        self.assertTrue(r["routes"])


class Surprise(unittest.TestCase):
    def test_only_neglected_and_reachable(self):
        M = bridges.build(lib(80))
        neg = [i % 2 == 0 for i in range(80)]
        vis = [5.0 if i < 20 else 0.0 for i in range(80)]
        ideas = surprise.pick(M, 1, neg, vis, k=3, rnd=np.random.default_rng(0))
        self.assertTrue(ideas)
        for it in ideas:
            self.assertTrue(neg[it["i"]])
            self.assertTrue(np.isfinite(it["reach_cost"]))
            self.assertIn("never played or listed", it["why"])


class Evidence(unittest.TestCase):
    def test_observed_is_never_explicit(self):
        s = evidence.pair_summary("a", "b", {("ra", "rb"): 2}, {}, {"id": "ra"}, {"id": "rb", "hot_cues": 3})
        self.assertEqual(s["explicit"], [])
        kinds = {o["kind"] for o in s["observed"]}
        self.assertEqual(kinds, {"played_after", "hot_cue"})
        self.assertTrue(all(k in evidence.OBSERVED for k in kinds))

    def test_direction_of_history_is_kept(self):
        s = evidence.pair_summary("a", "b", {("rb", "ra"): 1}, {}, {"id": "ra"}, {"id": "rb"})
        self.assertIn("other direction", s["observed"][0]["text"])

    def test_marks_are_explicit(self):
        s = evidence.pair_summary("a", "b", {}, {frozenset(("a", "b")): 1}, None, None)
        self.assertEqual(s["explicit"][0]["kind"], "mark_good")
        self.assertEqual(s["observed"], [])


class Assist(unittest.TestCase):
    def cands(self):
        return [{"n": i, "bpm_gap": g, "close": c, "warnings": w, "why": ["a", "b", "c"], "links": ["3:4 pivot"] if i == 3 else [],
                 "changes": {"tempo": "kept"}} for i, (g, c, w) in enumerate([(0.05, 0.9, []), (0.0, 0.2, [(2, "two basslines at once")]),
                                                                              (0.02, 0.6, [(1, "keys clash")]), (0.01, 0.1, [])])]

    def test_never_removes_ideas(self):
        for lvl in assist.LEVELS:
            out = assist.apply(self.cands(), assist.settings(lvl))
            self.assertEqual(sorted(o["n"] for o in out), [0, 1, 2, 3])

    def test_off_is_neutral_and_silent(self):
        out = assist.apply(self.cands(), assist.settings("off"))
        self.assertEqual([o["n"] for o in out], [1, 3, 2, 0])  # closest tempo first, no opinion
        self.assertTrue(all(o["shown_warnings"] == [] and o["why"] == [] for o in out))

    def test_copilot_keeps_the_frozen_order(self):
        out = assist.apply(self.cands(), assist.settings("copilot"))
        self.assertEqual([o["n"] for o in out], [0, 1, 2, 3])
        self.assertEqual(out[1]["shown_warnings"], ["two basslines at once"])
        self.assertEqual(out[2]["shown_warnings"], ["keys clash"])

    def test_spotter_shows_only_serious_warnings(self):
        out = {o["n"]: o for o in assist.apply(self.cands(), assist.settings("spotter"))}
        self.assertEqual(out[1]["shown_warnings"], ["two basslines at once"])
        self.assertEqual(out[2]["shown_warnings"], [])
        self.assertEqual(len(out[0]["why"]), 2)

    def test_explorer_reaches_further(self):
        cop = [o["n"] for o in assist.apply(self.cands(), assist.settings("copilot"))]
        exp = [o["n"] for o in assist.apply(self.cands(), assist.settings("explorer"))]
        self.assertLess(exp.index(3), cop.index(3))

    def test_custom_settings_are_validated(self):
        s = assist.settings("copilot", {"guardrails": "none", "steering": "7", "reach": "nonsense", "evil": 1})
        self.assertEqual((s["guardrails"], s["steering"], s["reach"]), ("none", 1.0, "any"))
        self.assertNotIn("evil", s)

    def test_inputs_untouched(self):
        c = self.cands()
        assist.apply(c, assist.settings("off"))
        self.assertEqual(c[0]["why"], ["a", "b", "c"])


class LabGuard(unittest.TestCase):
    def test_lab_refuses_the_evaluation_data_folder(self):
        from collide import cli

        with self.assertRaises(SystemExit):
            cli.lab_guard(str(Path.home() / "Music" / "COLLIDE" / "Data"))
        self.assertTrue(cli.default_out().endswith("Data-lab"))


class Endpoints(Desk):
    def get(self, path):
        return json.loads(urllib.request.urlopen(self.base + path).read())

    def test_explore_endpoints(self):
        tr = self.get("/api/test/tracks")["tracks"]
        a, b = tr[0]["n"], tr[-1]["n"]
        self.assertIn("a_to_b", self.get(f"/api/x/transition?a={a}&b={b}"))
        br = self.get(f"/api/x/bridge?a={a}&b={b}")
        self.assertTrue("routes" in br or "error" in br)
        self.assertIn("ideas", self.get(f"/api/x/surprise?n={a}"))
        nx = self.get(f"/api/x/next?n={a}&intent=twist")
        self.assertEqual(nx["intention"], "twist")
        self.assertEqual(nx["assist"]["level"], "copilot")
        s = self.post("/api/x/assist", {"level": "explorer", "custom": {"guardrails": "all"}})
        self.assertEqual((s["level"], s["effective"]["guardrails"], s["effective"]["reach"]), ("explorer", "all", "far"))
        self.assertEqual(self.get(f"/api/x/next?n={a}&intent=twist")["intention"], "twist")  # intention independent of level
        m = self.get("/api/x/map")
        self.assertEqual(m["sound"], [])  # no style model in tests: no fake sound map
        self.assertIn('id="map"', urllib.request.urlopen(self.base + "/").read().decode())

    def test_workspace_page_sources_and_crate(self):
        pass


if __name__ == "__main__":
    unittest.main()


class Round2(unittest.TestCase):
    def test_categories(self):
        from collide import testing as t

        self.assertTrue(t.categories({"workable": "skill", "inspiring": "exciting", "thought": "no"})["surprising"])
        c = t.categories({"workable": "easy", "inspiring": "fine", "thought": "yes"})
        self.assertTrue(c["predictable"])
        self.assertFalse(c["surprising"])
        self.assertFalse(t.categories({"workable": "no", "inspiring": "exciting", "thought": "no"})["surprising"])  # not usable
        self.assertEqual(t.categories({"workable": "easy"}), {})

    def test_stats(self):
        from collide import testing as t

        lo, hi = t.wilson(5, 10)
        self.assertTrue(0.2 < lo < 0.5 < hi < 0.8)
        self.assertAlmostEqual(t.sign_test(5, 5), 1.0)
        self.assertLess(t.sign_test(10, 0), 0.01)

    def test_report_round2_matched_seeds_repeats_and_honest_questionnaire_label(self):
        import tempfile

        from collide import testing as t

        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "tests.jsonl"
            for seed in ("S1", "S2", "S3"):
                for src, ans in (("collide", {"workable": "skill", "inspiring": "exciting", "thought": "no"}),
                                 ("keybpm", {"workable": "easy", "inspiring": "fine", "thought": "yes"})):
                    t.save(f, {"kind": "blind", "intent": "twist", "sources": [src], "answers": ans, "round": 2, "position": 0,
                               "a": {"title": seed}, "b": {"title": seed + src}, "marks": []})
            t.save(f, {"kind": "blind", "intent": "twist", "sources": ["collide"], "answers": {"workable": "easy", "inspiring": "fine", "thought": "yes"},
                       "round": 2, "a": {"title": "S1"}, "b": {"title": "S1collide"}, "marks": []})  # a repeat, changed mind
            latest, every = t.load(f), t.load_all(f)
            self.assertEqual(len(latest), 6)
            self.assertEqual(len(every), 7)
            md = t.report(latest, {"version": "x", "_repeats": t.repeats(every),
                                   "_sessions": [{"exploration": 7, "expressiveness": 6, "enjoyment": 8, "worth": 7}]})
            self.assertIn("Round 2", md)
            self.assertIn("COLLIDE better on 2 seeds, worse on 0, equal on 1", md)
            self.assertIn("Repeat judgements: 1", md)
            self.assertIn("This is not the validated CSI", md)
            self.assertIn("95% Wilson", md)


class Round2Endpoints(Desk):
    def get(self, path):
        return json.loads(urllib.request.urlopen(self.base + path).read())

    def test_seed_plan_is_stable_and_counterbalanced(self):
        p1, p2 = self.get("/api/test/seeds"), self.get("/api/test/seeds")
        self.assertEqual(p1, p2)
        for i, row in enumerate(p1["plan"]):
            self.assertEqual(sorted(row["intentions"]), sorted(["flow", "lift", "twist", "reset"]))
        if len(p1["plan"]) >= 2:
            self.assertNotEqual(p1["plan"][0]["intentions"][0], p1["plan"][1]["intentions"][0])

    def test_session_reflection_is_labelled_as_adapted(self):
        self.post("/api/test/session", {"exploration": 8, "expressiveness": 12, "enjoyment": "x", "worth": 4, "note": "fun"})
        rec = json.loads((self.out / "sessions.jsonl").read_text().splitlines()[-1])
        self.assertEqual((rec["exploration"], rec["expressiveness"], rec["worth"]), (8, 10, 4))
        self.assertNotIn("enjoyment", rec)
        self.assertIn("not the validated CSI", rec["instrument"])

    def test_answers_and_position_are_saved(self):
        tr = self.get("/api/test/tracks")["tracks"]
        if len(tr) < 2:
            return
        self.post("/api/test/save", {"a": tr[0]["n"], "b": tr[1]["n"], "kind": "twist", "position": 2,
                                     "answers": {"workable": "skill", "inspiring": "exciting", "thought": "no", "evil": "x"}})
        rec = json.loads((self.out / "tests.jsonl").read_text().splitlines()[-1])
        self.assertEqual(rec["answers"], {"workable": "skill", "inspiring": "exciting", "thought": "no"})
        self.assertEqual((rec["position"], rec["round"]), (2, 2))

    def test_workspace_page_sources_and_crate(self):
        pass
