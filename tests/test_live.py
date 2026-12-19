"""Set log, timing verdict, next phrase line and the after-set report, on simulated deck readings (5 a second, tenths)."""
import json
import tempfile
import unittest
from pathlib import Path

from collide.live import edge, judge, report, setlog

BAR = 240 / 128  # 1.875 s


def deck(rows, deck_no, title, wall_start, wall_end, cue=0.0, bpm=128.0, orig=128.0, load_at=None):
    """Readings for one track on one deck: parked on its cue from load_at, playing from wall_start to wall_end."""
    rate = bpm / orig
    w = load_at if load_at is not None else wall_start - 5
    while w < wall_end + 3:
        e = cue if w < wall_start else cue + (min(w, wall_end) - wall_start) * rate
        rows.append({"t": round(w, 3), "deck": deck_no, "title": title, "artist": "X", "elapsed": round(e, 1), "bpm": bpm, "orig_bpm": orig})
        w += 0.2


def two_track_set(b_offset=0.0, a_bars_before=64, overlap=32, b_bpm=128.0, b_cue=0.0):
    rows = []
    a0 = 100.0
    b0 = a0 + a_bars_before * BAR + b_offset
    deck(rows, 1, "Alpha", a0, b0 + overlap * BAR)
    deck(rows, 2, "Bravo", b0, b0 + 96 * BAR, bpm=b_bpm, cue=b_cue, load_at=b0 - 60)
    return sorted(rows, key=lambda r: r["t"])


class Plays(unittest.TestCase):
    def test_two_plays_one_transition(self):
        ps = setlog.plays(two_track_set())
        self.assertEqual([p.title for p in ps], ["Alpha", "Bravo"])
        self.assertAlmostEqual(ps[1].start, 100 + 64 * BAR, delta=0.12)
        self.assertEqual(len(setlog.transitions(ps)), 1)

    def test_a_cue_check_tap_is_not_a_play(self):
        rows = []
        deck(rows, 1, "Alpha", 10, 11)
        self.assertEqual(setlog.plays(rows), [])

    def test_half_written_line_is_skipped(self):
        p = Path(tempfile.mkdtemp()) / "log.jsonl"
        p.write_text("\n".join(json.dumps(r) for r in two_track_set()[:50]) + '\n{"t": 1, "deck"', encoding="utf-8")
        self.assertEqual(len(setlog.read(p)), 50)


class Verdict(unittest.TestCase):
    def setUp(self):
        self.g = judge.Grid.from_bpm(128.0)
        self.g.real = True

    def test_on_the_bar_and_phrase_is_perfect(self):
        v = judge.verdict(self.g, 64 * BAR, self.g, 0.0)
        self.assertEqual((v["word"], v["on_phrase"]), ("perfect", True))

    def test_half_a_beat_and_more_late(self):
        v = judge.verdict(self.g, 64 * BAR + 0.3, self.g, 0.0)  # A was 0.64 beats past its bar line when B's started
        self.assertEqual(v["word"], "late")
        self.assertAlmostEqual(v["beats"], 0.64, places=2)

    def test_early(self):
        v = judge.verdict(self.g, 64 * BAR - 0.3, self.g, 0.0)
        self.assertEqual(v["word"], "early")

    def test_on_the_beat_but_mid_phrase(self):
        v = judge.verdict(self.g, 67 * BAR, self.g, 0.0)
        self.assertEqual(v["word"], "perfect")
        self.assertFalse(v["on_phrase"])
        self.assertEqual(v["a_bar"], 4)

    def test_b_started_a_hair_before_its_bar_line(self):
        v = judge.verdict(self.g, 64 * BAR - 0.05, self.g, 8 * BAR - 0.05)
        self.assertEqual((v["word"], v["on_phrase"]), ("perfect", True))

    def test_next_line_counts_down(self):
        n = judge.next_line(self.g, 60 * BAR)
        self.assertEqual(n["bars_left"], 4)
        self.assertAlmostEqual(n["seconds"], 4 * BAR, places=2)
        self.assertAlmostEqual(n["fill"], 0.5)
        self.assertAlmostEqual(judge.next_line(self.g, 60 * BAR, rate=1.25)["seconds"], 4 * BAR / 1.25, places=2)


def bassmap(on):
    return {"version": 1, "bars": [i * BAR for i in range(len(on))], "on": on, "level": [0.5] * len(on), "runs": [], "confidence": 0.9}


class Report(unittest.TestCase):
    def grids(self):
        g = judge.Grid.from_bpm(128.0)
        g.real = True
        return {"X - Alpha": g, "X - Bravo": g}

    def test_clean_blend(self):
        r = report.build(two_track_set(), self.grids())
        t = r["transitions"][0]
        self.assertEqual(t["timing"]["word"], "perfect")
        self.assertTrue(t["timing"]["on_phrase"])
        self.assertEqual(t["overlap_bars"], 32)
        self.assertLess(t["tempo_gap_pct"], 0.1)
        self.assertTrue(t["tip"].startswith("Clean"))
        self.assertIn("1 on the beat, 1 on the phrase", r["summary"])

    def test_late_start_is_the_tip(self):
        t = report.build(two_track_set(b_offset=0.35), self.grids())["transitions"][0]
        self.assertEqual(t["timing"]["word"], "late")
        self.assertIn("late", t["tip"])

    def test_tempo_not_matched(self):
        t = report.build(two_track_set(b_bpm=131.0), self.grids())["transitions"][0]
        self.assertGreater(t["tempo_gap_pct"], 2)
        self.assertIn("apart", t["tip"])

    def test_bass_clash(self):
        maps = {"X - Alpha": bassmap([True] * 120), "X - Bravo": bassmap([False] * 8 + [True] * 100)}
        t = report.build(two_track_set(), self.grids(), maps)["transitions"][0]
        self.assertEqual(t["bass"]["clash_bars"], 24)
        self.assertEqual(t["bass"]["first"], 9)
        self.assertIn("basslines", t["tip"])
        md = report.markdown(report.build(two_track_set(), self.grids(), maps))
        self.assertIn("Alpha → X - Bravo".split(" → ")[0], md)
        self.assertIn("cannot see your EQ", md)

    def test_no_grid_is_said(self):
        t = report.build(two_track_set())["transitions"][0]
        self.assertFalse(t["timing"]["sure"])

    def test_empty_log(self):
        self.assertEqual(report.build([])["transitions"], [])


class EdgeLine(unittest.TestCase):
    def live(self, level="FLOW", maps=None):
        g = judge.Grid.from_bpm(128.0)
        g.real = True
        return edge.Live(lambda n, b: g, lambda n: (maps or {}).get(n), level)

    def test_phrase_fills_and_glows_before_the_line(self):
        rows = two_track_set()
        lv = self.live()
        lv.add(rows)
        mid = 100 + 60 * BAR + 0.01  # A at bar 61: half of the phrase from bar 57, 4 bars to the line at 65
        st = lv.state(mid)
        self.assertTrue(st["show"])
        self.assertEqual(st["next"], "Bravo")
        self.assertAlmostEqual(st["fill"], 0.5, places=2)
        self.assertGreater(lv.state(100 + 63.5 * BAR)["glow"], 0.8)
        self.assertEqual(lv.state(100 + 50 * BAR)["glow"], 0.0)

    def test_word_after_b_comes_in_then_goes(self):
        lv = self.live()
        lv.add(two_track_set(b_offset=0.35))
        b0 = 100 + 64 * BAR + 0.35
        self.assertTrue(lv.state(b0 + 2.5)["word"].startswith("LATE"))
        self.assertIsNone(lv.state(b0 + 10)["word"])

    def test_clash_red_and_levels(self):
        maps = {"X - Alpha": bassmap([True] * 200), "X - Bravo": bassmap([False] * 8 + [True] * 100)}
        lv = self.live(maps=maps)
        lv.add(two_track_set())
        b0 = 100 + 64 * BAR
        self.assertFalse(lv.state(b0 + 4 * BAR)["clash"])
        self.assertTrue(lv.state(b0 + 10 * BAR)["clash"])
        self.assertEqual(edge.colour(lv.state(b0 + 10 * BAR))[0], edge.RED)
        chaos = self.live("CHAOS", maps)
        chaos.add(two_track_set())
        st = chaos.state(100 + 63.5 * BAR)
        self.assertEqual((st["fill"], st["glow"], st["word"]), (0.0, 0.0, None))

    def test_nothing_playing_shows_nothing(self):
        lv = self.live()
        self.assertFalse(lv.state(0)["show"])
        rows = []
        deck(rows, 1, "Alpha", 10, 40)
        lv.add(rows)
        self.assertFalse(lv.state(100)["show"])

    def test_tail_reads_only_whole_new_lines(self):
        p = Path(tempfile.mkdtemp()) / "log.jsonl"
        t = edge.Tail(p)
        self.assertEqual(t.read(), [])
        p.write_text('{"t": 1, "deck": 1, "elapsed": 0}\n{"t": 2, "de', encoding="utf-8")
        self.assertEqual(len(t.read()), 1)
        with open(p, "a", encoding="utf-8") as f:
            f.write('ck": 1, "elapsed": 1}\n')
        self.assertEqual([r["t"] for r in t.read()], [2])


if __name__ == "__main__":
    unittest.main()
