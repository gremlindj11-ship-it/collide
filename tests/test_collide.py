import csv
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from collide import cli, feed, gig, lab, library, quality, rekordbox, tricks
from collide.core import AudioFile, Track, assess_version, load_playlist, match_score, norm, split_version
from collide.setorder import Equipment, difficulty, explain, key_penalty, scores, suggest_order, tempo_gap, total_cost

HEADER = ["Track URI", "ISRC", "Track Name", "Album Name", "Artist Name(s)", "Duration (ms)", "Genres", "Record Label",
          "Energy", "Key", "Mode", "Tempo"]


def write_playlist(path, rows):
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(HEADER)
        for i, (name, artists, ms, tempo, key, mode, energy) in enumerate(rows):
            w.writerow([f"spotify:track:{i}", f"TEST{i:08d}", name, "Album", artists, ms, "house", "Label", energy, key, mode, tempo])


def track(title="Song", artists=("Artist",), version="", duration=200, bpm=124, camelot="8A", energy=0.6, genres=("house",)):
    return Track(id=f"{artists}{title}{version}", name=title, title=title, version=version, artists=list(artists),
                 duration=duration, bpm=bpm, camelot=camelot, energy=energy, genres=list(genres))


class Names(unittest.TestCase):
    def test_split_version(self):
        self.assertEqual(split_version("Vandilero - Particle Remix"), ("Vandilero", "Particle Remix"))
        self.assertEqual(split_version("Half Faces (Lacchesi Remix)"), ("Half Faces", "Lacchesi Remix"))
        self.assertEqual(split_version("More My Love (water dog mix) - Radio Edit"), ("More My Love (water dog mix)", "Radio Edit"))
        self.assertEqual(split_version("Tatizo Pesa - feat. Dogo Janja"), ("Tatizo Pesa", ""))
        self.assertEqual(split_version("More Sekele Movement (Papa Ni Mama)"), ("More Sekele Movement (Papa Ni Mama)", ""))

    def test_norm(self):
        self.assertEqual(norm("Don’t Turn It off (Feat. Qzen)"), "don t turn it off")
        self.assertEqual(norm("Honny & The Bees Band"), "honny and the bees band")
        self.assertEqual(norm("Dis kô Dis kô"), "dis ko dis ko")
        self.assertTrue(norm("DJ これからの緊急災害"))


class Matching(unittest.TestCase):
    def test_filename_and_tags(self):
        t = track("Be Your Girl", ("Teedra Moses", "KAYTRANADA"), "Kaytranada Remix", 268)
        good = AudioFile(path="x/03 - Teedra Moses - Be Your Girl (Kaytranada Remix).mp3", fn_artist="Teedra Moses",
                         fn_title="Be Your Girl", fn_version="Kaytranada Remix", duration=268)
        other = AudioFile(path="x/Someone Else - Be My Girl.mp3", fn_artist="Someone Else", fn_title="Be My Girl", duration=200)
        self.assertGreater(match_score(t, good), 0.9)
        self.assertLess(match_score(t, other), 0.82)
        self.assertTrue(assess_version(t, good)[0])

    def test_wrong_version(self):
        t = track("Song", duration=200)
        ext = AudioFile(path="Artist - Song (Extended Mix).mp3", fn_artist="Artist", fn_title="Song", fn_version="Extended Mix", duration=380)
        untagged_long = AudioFile(path="Artist - Song.mp3", fn_artist="Artist", fn_title="Song", duration=380)
        same = AudioFile(path="Artist - Song (Original Mix).mp3", fn_artist="Artist", fn_title="Song", fn_version="Original Mix", duration=201)
        self.assertFalse(assess_version(t, ext)[0])
        self.assertFalse(assess_version(t, untagged_long)[0])
        self.assertTrue(assess_version(t, same)[0])

    def test_two_named_remixes_are_never_accepted_on_length(self):
        t = track("Song", version="Alpha Remix", duration=200)
        other = AudioFile(path="Artist - Song (Beta Remix).mp3", fn_artist="Artist", fn_title="Song", fn_version="Beta Remix", duration=200)
        unlabelled = AudioFile(path="Artist - Song.mp3", fn_artist="Artist", fn_title="Song", duration=200)
        self.assertEqual(assess_version(t, other)[0], False)  # identical length is no evidence between two remixes
        self.assertEqual(assess_version(t, unlabelled)[0], False)  # a remix was asked for; an unlabelled file is not it
        t.isrc, other.isrc = "GBAAA2400001", "GBAAA2400001"
        self.assertTrue(assess_version(t, other)[0])  # the same ISRC is the same recording, whatever the label says
        ext = track("Song", version="Extended Mix", duration=380)
        club = AudioFile(path="Artist - Song (Club Mix).mp3", fn_artist="Artist", fn_title="Song", fn_version="Club Mix", duration=381)
        self.assertTrue(assess_version(ext, club)[0])  # generic length labels: here the length is real evidence


class SetOrder(unittest.TestCase):
    def test_rules(self):
        self.assertEqual(key_penalty("8A", "8A")[0], 0)
        self.assertLess(key_penalty("8A", "9A")[0], key_penalty("8A", "3A")[0])
        self.assertLess(key_penalty("12A", "1A")[0], 0.2)
        gap, half = tempo_gap(87.5, 174)
        self.assertTrue(half)
        self.assertLess(gap, 0.01)

    def test_order_is_smoother_and_complete(self):
        import random

        rnd = random.Random(1)
        tracks = [track(f"T{i}", (f"A{i % 7}",), bpm=rnd.choice([100, 110, 122, 126, 130, 140, 160, 174]),
                        camelot=f"{rnd.randint(1, 12)}{rnd.choice('AB')}", energy=rnd.random()) for i in range(60)]
        for arc in ("peak", "rise", "keep"):
            out = suggest_order(tracks, arc)
            self.assertEqual(sorted(map(id, out)), sorted(map(id, tracks)))
            self.assertLess(total_cost(out), total_cost(tracks))


class Lab(unittest.TestCase):
    def setUp(self):
        self.exps = lab.load_all()
        self.tracks = [
            track("Slow Jam", ("Aa",), bpm=92, camelot="4A", energy=0.4, genres=("soul",)),
            track("Step Up", ("Bb",), bpm=98, camelot="4A", energy=0.5, genres=("hip hop",)),
            track("Mid", ("Cc",), bpm=104, camelot="5A", energy=0.6, genres=("disco",)),
            track("House One", ("Dd",), bpm=110, camelot="5A", energy=0.7, genres=("house",)),
            track("Roller", ("Ee",), bpm=176, camelot="4A", energy=0.9, genres=("jungle",)),
        ]

    def test_registry_and_isolation(self):
        self.assertIn("wormhole", self.exps)
        self.assertIn("odd_couples", self.exps)
        self.assertIn("error", lab.run("wormhole", self.tracks, {"start": None, "end": None}))  # crash is contained

    def test_wormhole_uses_half_time_and_steps(self):
        out = lab.run("wormhole", self.tracks, {"start": self.tracks[0], "end": self.tracks[4]})
        self.assertEqual([r["Title"] for r in out["rows"]], ["Slow Jam", "Roller"])  # 92 -> 176 is a half-time blend
        out = lab.run("wormhole", self.tracks, {"start": self.tracks[0], "end": self.tracks[3]})
        self.assertGreater(len(out["rows"]), 2)  # 92 -> 110 needs stepping stones

    def test_odd_couples_cross_genre_only(self):
        twin = track("Twin", ("Ff",), bpm=93, camelot="4A", energy=0.45, genres=("techno",))
        same = track("Same Scene", ("Gg",), bpm=92, camelot="4A", energy=0.4, genres=("soul",))
        out = lab.run("odd_couples", self.tracks + [twin, same], {"limit": 10})
        self.assertFalse(any("Same Scene" in r["Pairs with"] and r["Title"] == "Slow Jam" for r in out["rows"]))
        self.assertTrue(out["rows"])
        self.assertTrue(all(" x " in r["Worlds"] for r in out["rows"]))


class Levels(unittest.TestCase):
    def test_four_separate_scores(self):
        a = track("A", ("X",), bpm=124, camelot="8A", energy=0.6, genres=("house",))
        b = track("B", ("Y",), bpm=125, camelot="8A", energy=0.6, genres=("house",))
        c = track("C", ("Z",), bpm=150, camelot="2B", energy=0.95, genres=("techno",))
        easy, hard = scores(a, b), scores(a, c)
        self.assertEqual(set(easy) - {"confidence_note"}, {"compatibility", "difficulty", "novelty", "confidence"})
        self.assertGreater(easy["compatibility"], hard["compatibility"])
        self.assertLess(easy["difficulty"], hard["difficulty"])
        self.assertLess(easy["novelty"], hard["novelty"])
        self.assertLessEqual(easy["confidence"], 50)  # Spotify-only numbers never rate above 50
        self.assertEqual((difficulty(a, b), difficulty(a, c)), ("easy", "hard"))

    def test_advice_respects_equipment(self):
        a, b = track("A", ("X",), bpm=120, camelot="8A"), track("B", ("Y",), bpm=127, camelot="8A")
        self.assertIn("Nudge", explain(a, b, Equipment(tempo_range=8)))
        self.assertIn("your fader moves 4%", explain(a, b, Equipment(tempo_range=4)))
        far = track("C", ("Z",), bpm=160, camelot="8A")
        self.assertIn("echo out", explain(a, far, Equipment(echo=True)))
        self.assertNotIn("echo out", explain(a, far, Equipment(echo=False)))

    def test_plot_twist_needs_loops_for_gear_shift(self):
        lab.load_all()
        a = track("A", ("X",), bpm=120, camelot="8A", genres=("disco",))
        b = track("B", ("Y",), bpm=160, camelot="8A", genres=("footwork",))
        with_loops = lab.run("plot_twist", [a, b], {"anchor": a}, "collision", Equipment(loops=True))
        without = lab.run("plot_twist", [a, b], {"anchor": a}, "collision", Equipment(loops=False))
        self.assertEqual([r["Twist"] for r in with_loops["rows"]], ["Gear shift"])
        self.assertEqual(without["rows"], [])
        self.assertIn("_scores", with_loops["rows"][0])


RB_XML = """<?xml version="1.0" encoding="UTF-8"?>
<DJ_PLAYLISTS Version="1.0.0"><PRODUCT Name="rekordbox" Version="6.8.5" Company="AlphaTheta"/>
<COLLECTION Entries="3">
<TRACK TrackID="11" Name="Song One" Artist="Alpha" Comments="my own note" Rating="204" TotalTime="200" Location="file://localhost/C:/Music/Alpha%20-%20Song%20One.mp3">
<TEMPO Inizio="0.1" Bpm="120.00" Metro="4/4" Battito="1"/><POSITION_MARK Name="drop" Type="0" Start="64.5" Num="0" Red="40" Green="226" Blue="20"/><POSITION_MARK Name="" Type="0" Start="0.1" Num="-1"/></TRACK>
<TRACK TrackID="12" Name="Song Two (Extended Mix)" Artist="Beta" Comments="" TotalTime="200" Location="file://localhost/C:/Music/Beta%20-%20Song%20Two.mp3"><TEMPO Inizio="0.2" Bpm="121.00" Metro="4/4" Battito="1"/></TRACK>
<TRACK TrackID="13" Name="Unrelated" Artist="Nobody" Comments="keep me" TotalTime="100" Location="file://localhost/C:/Music/x.mp3"/>
</COLLECTION>
<PLAYLISTS><NODE Type="0" Name="ROOT" Count="1"><NODE Name="Mine" Type="1" KeyType="0" Entries="1"><TRACK Key="13"/></NODE></NODE></PLAYLISTS></DJ_PLAYLISTS>"""


class Rekordbox(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.xml = self.tmp / "collection.xml"
        self.xml.write_text(RB_XML, encoding="utf-8")
        self.tracks = [
            track("Song One", ("Alpha",), duration=200, bpm=120, camelot="8A"),
            track("Song Two", ("Beta",), "Extended Mix", duration=200, bpm=121, camelot="8A"),
            track("Not Owned", ("Gamma",), duration=200, bpm=122, camelot="8A"),
        ]

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def test_preview_then_apply_preserves_everything_else(self):
        before = self.xml.read_text(encoding="utf-8")
        plan, tree, _ = rekordbox.make_plan(self.xml, [("Set", self.tracks)], self.tracks, "simple")
        self.assertEqual(plan.matched, 2)
        self.assertEqual(plan.unmatched, ["Gamma - Not Owned"])
        self.assertEqual(self.xml.read_text(encoding="utf-8"), before)  # making a plan writes nothing
        self.assertEqual({c[0] for c in plan.comments}, {"11", "12"})
        self.assertTrue(next(c for c in plan.comments if c[0] == "11")[3].startswith("my own note [COLLIDE: Next: Beta - Song Two"))
        dest = self.tmp / "out.xml"
        rekordbox.apply_plan(plan, tree, dest)
        self.assertEqual(self.xml.read_text(encoding="utf-8"), before)  # original never modified
        self.assertEqual(rekordbox.verify(self.xml, dest, plan), [])  # cues, grids, ratings, own playlists intact
        out = dest.read_text(encoding="utf-8")
        self.assertIn('Name="drop"', out)
        self.assertIn('Name="COLLIDE"', out)
        self.assertIn('Comments="keep me"', out)

    def test_rerun_replaces_own_note_and_folder(self):
        plan, tree, _ = rekordbox.make_plan(self.xml, [("Set", self.tracks)], self.tracks, "simple")
        first = self.tmp / "first.xml"
        rekordbox.apply_plan(plan, tree, first)
        owned = {"folder": plan.folder, "playlists": [n for n, _ in plan.playlists], "cues": set()}
        plan2, tree2, _ = rekordbox.make_plan(first, [("Set", self.tracks)], self.tracks, "performance", owned=owned)
        second = self.tmp / "second.xml"
        rekordbox.apply_plan(plan2, tree2, second)
        out = second.read_text(encoding="utf-8")
        self.assertEqual(out.count("[COLLIDE:"), 2)  # one note per matched track, not stacked
        self.assertEqual(out.count('Name="COLLIDE"'), 1)  # our own folder (recorded as ours) is replaced, not duplicated
        self.assertEqual(rekordbox.verify(first, second, plan2), [])

    def test_verify_catches_a_lost_cue(self):
        broken = self.tmp / "broken.xml"
        broken.write_text(RB_XML.replace('<POSITION_MARK Name="drop" Type="0" Start="64.5" Num="0" Red="40" Green="226" Blue="20"/>', ""), encoding="utf-8")
        self.assertTrue(any("cues" in p for p in rekordbox.verify(self.xml, broken, rekordbox.Plan())))

    def test_wrong_version_in_rekordbox_gets_nothing_attached(self):
        wanted = [track("Song Two", ("Beta",), "Dub Mix", duration=200, bpm=121, camelot="8A"), self.tracks[0]]
        plan, _, rb_id = rekordbox.make_plan(self.xml, [("Set", wanted)], wanted, "simple")
        self.assertNotIn(wanted[0].id, rb_id)  # rekordbox holds the Extended Mix, not the Dub Mix
        self.assertTrue(any("different version" in w for w in plan.warnings))
        self.assertFalse(any(c[0] == "12" for c in plan.comments))

    def test_ownership_is_recorded_not_assumed(self):
        mine = RB_XML.replace('<POSITION_MARK Name="" Type="0" Start="0.1" Num="-1"/>', '<POSITION_MARK Name="" Type="0" Start="0.1" Num="-1"/><POSITION_MARK Name="C&gt; my own cue" Type="0" Start="40.000" Num="-1"/>')
        mine = mine.replace('<NODE Type="0" Name="ROOT" Count="1">', '<NODE Type="0" Name="ROOT" Count="2"><NODE Type="0" Name="COLLIDE" Count="1"><NODE Name="My crate" Type="1" KeyType="0" Entries="1"><TRACK Key="13"/></NODE></NODE>')
        self.xml.write_text(mine, encoding="utf-8")
        plan, tree, _ = rekordbox.make_plan(self.xml, [("Set", self.tracks)], self.tracks, "simple")
        self.assertEqual(plan.folder, "COLLIDE (2)")  # the user's own folder called COLLIDE is not ours to replace
        self.assertEqual(plan.remove_cues, [])  # a cue that merely looks like ours is the user's
        self.assertTrue(any("already have a folder" in w for w in plan.warnings) and any("treated as yours" in w for w in plan.warnings))
        dest = self.tmp / "o.xml"
        rekordbox.apply_plan(plan, tree, dest)
        out = dest.read_text(encoding="utf-8")
        self.assertIn("My crate", out)
        self.assertIn("C&gt; my own cue", out)
        self.assertEqual(rekordbox.verify(self.xml, dest, plan), [])


class Analysis(unittest.TestCase):
    """The listening code, on generated audio with known answers."""

    def test_tempo_key_and_honest_confidence(self):
        from collide.intel import analysis as A, benchmark as B

        x = 0.6 * B.drum_loop(126, "four-on-the-floor", 24) + 0.5 * B.chord_loop(9, False, 24)[: int(24 * A.SR)]
        bpm, alt, conf = A.estimate_tempo(x)
        self.assertAlmostEqual(bpm, 126, delta=1.3)
        self.assertAlmostEqual(alt, 63, delta=1)
        self.assertEqual(A.estimate_key(x)[0], "8A")  # A minor
        dnb, alt, _ = A.estimate_tempo(B.drum_loop(87, "half-time", 24))
        self.assertAlmostEqual(dnb, 174, delta=1.8)  # reported inside the fixed range ...
        self.assertAlmostEqual(alt, 87, delta=1)  # ... with the other octave always offered
        self.assertLess(A.estimate_tempo(B.pad(24))[2], 0.3)  # a beatless drone must not look confident
        self.assertGreater(conf, A.estimate_tempo(B.pad(24))[2])

    def test_rekordbox_key_spellings(self):
        self.assertEqual([library.to_camelot(k) for k in ("8A", "Am", "F#m", "Bb", "C", "??")], ["8A", "8A", "11A", "6B", "8B", ""])


class TricksAndPlaybook(unittest.TestCase):
    def test_create_edit_and_playbook_needs_evidence(self):
        a, b = track("A", ("X",), bpm=120, camelot="8A"), track("B", ("Y",), bpm=160, camelot="2B")
        k = tricks.create(a, b)
        self.assertEqual(k.difficulty, "hard")
        self.assertIn("echo or a clean cut", k.needs)
        tricks.update(k, {"out_at": "3:12", "in_at": "", "note": "watch the bass"})
        self.assertEqual((k.out_at, k.in_at, k.note), (192.0, None, "watch the bass"))
        self.assertEqual(tricks.parse_time("1:02:03"), 3723.0)
        for bad in ("-5", "nan", "inf", "1:75", "abc", "1:2:3:4", "-1:30"):
            with self.assertRaises(ValueError, msg=bad):
                tricks.parse_time(bad)
        with self.assertRaises(ValueError):  # past the end of a 200-second track
            tricks.update(k, {"out_at": "9:00", "note": "should not be saved"}, {a.id: 200.0, b.id: 200.0})
        self.assertEqual((k.out_at, k.note), (192.0, "watch the bass"))  # a rejected edit changes nothing
        self.assertIn("Not enough yet", tricks.playbook([k], [])["findings"][0])
        likes = [{"value": 1, "scores": {"novelty": 80, "difficulty": 40, "compatibility": 70}}] * 7
        nopes = [{"value": -1, "scores": {"novelty": 20, "difficulty": 45, "compatibility": 72}}] * 6
        self.assertTrue(any("unexpected pairings" in f for f in tricks.playbook([k], likes + nopes)["findings"]))

    def test_trick_cues_go_to_rekordbox_safely(self):
        tmp = Path(tempfile.mkdtemp())
        xml = tmp / "c.xml"
        xml.write_text(RB_XML, encoding="utf-8")
        ts = [track("Song One", ("Alpha",), duration=200, bpm=120, camelot="8A"), track("Song Two", ("Beta",), "Extended Mix", duration=200, bpm=121, camelot="8A")]
        k1 = tricks.create(ts[0], ts[1]); k1.out_at, k1.in_at = 64.6, 16.0  # 64.6 is on top of the user's own "drop" cue
        k2 = tricks.create(ts[1], ts[0]); k2.out_at, k2.in_at = 90.0, 30.0
        plan, tree, _ = rekordbox.make_plan(xml, [("Set", ts)], ts, "simple", tricks=[k1, k2])
        self.assertEqual(len(plan.cues), 2)  # cap of 1 per track on the simple profile
        self.assertEqual(plan.cues_skipped, 2)  # one on top of an existing cue, one over the cap
        self.assertFalse(any(abs(c[2] - 64.6) < 0.5 for c in plan.cues))
        dest = tmp / "out.xml"
        rekordbox.apply_plan(plan, tree, dest)
        self.assertEqual(rekordbox.verify(xml, dest, plan), [])
        out = dest.read_text(encoding="utf-8")
        self.assertIn('Name="drop"', out)
        self.assertEqual(out.count('Num="-1"'), 3)  # the user's own memory cue plus two of ours, never a hot cue pad
        owned = {"folder": plan.folder, "playlists": [n for n, _ in plan.playlists], "cues": {(t, n, f"{w:.3f}") for t, n, w in plan.cues}}
        plan2, tree2, _ = rekordbox.make_plan(dest, [("Set", ts)], ts, "simple", tricks=[k1, k2], owned=owned)
        self.assertEqual(len(plan2.remove_cues), 2)  # exactly the two recorded as ours
        rekordbox.apply_plan(plan2, tree2, tmp / "again.xml")
        self.assertEqual((tmp / "again.xml").read_text(encoding="utf-8").count("C&gt; "), 2)  # re-running does not pile cues up
        bad = tmp / "bad.xml"
        bad.write_text(out.replace('Type="0" Start="16.000" Num="-1"', 'Type="0" Start="16.000" Num="2"'), encoding="utf-8")
        self.assertTrue(rekordbox.verify(xml, bad, plan))  # a cue on a hot cue pad is not what the plan said
        shutil.rmtree(tmp)


class LibraryAndFeed(unittest.TestCase):
    def test_sources_are_ranked_and_disagreements_surface(self):
        out = Path(tempfile.mkdtemp())
        audio = out / "Inbox" / "Alpha - Song One.mp3"
        audio.parent.mkdir(parents=True)
        audio.write_bytes(b"not really audio")
        (out / "imports" / "playlists").mkdir(parents=True)
        write_playlist(out / "imports" / "playlists" / "Mine.csv", [("Song One", "Alpha", 200000, 87.0, 9, 0, 0.5), ("Song Nine", "Zeta", 200000, 120, 0, 1, 0.5)])
        (out / "imports" / "rekordbox.xml").write_text(RB_XML.replace("file://localhost/C:/Music/Alpha%20-%20Song%20One.mp3", "file://localhost" + str(audio).replace(" ", "%20"))
                                                       .replace('Rating="204"', 'Rating="204" AverageBpm="96.00" Tonality="Am"'), encoding="utf-8")
        st = audio.stat()
        from collide.core import Cache
        from collide.intel.analysis import VERSION
        (out / "intel.json").write_text(json.dumps({Cache.key(str(audio), st.st_size, st.st_mtime_ns): {"bpm": 174.0, "bpm_alt": 87.0, "bpm_conf": 0.8, "key": "8A", "key_conf": 0.7, "energy": 0.6, "feat": [0.1] * 44, "version": VERSION}}), encoding="utf-8")
        lib = library.assemble(out)
        one = next(t for t in lib.tracks if t.title == "Song One")
        self.assertEqual((one.bpm, one.bpm_source, one.camelot, one.key_source), (96.0, "rekordbox", "8A", "rekordbox"))  # rekordbox outranks our listen
        self.assertEqual(one.was["collide_bpm"], 174.0)
        self.assertEqual(one.file, str(audio))
        self.assertTrue(any(d["what"] == "bpm" and d["collide"] == 174.0 for d in lib.disagreements))
        nine = next(t for t in lib.tracks if t.title == "Song Nine")
        self.assertEqual(nine.bpm_source, "spotify")
        self.assertGreater(scores(one, one)["confidence"], scores(nine, nine)["confidence"])
        self.assertIn(("Mine", 2), [(n, len(t)) for n, t in lib.playlists])
        self.assertEqual(feed.build(lib), [])  # one analysed track is not enough to report anything
        shutil.rmtree(out)

    def test_flow_gets_guided_stretch_steps(self):
        from collide.setorder import guide_steps

        a, b, c = track("A", ("X",), bpm=120, camelot="8A"), track("B", ("Y",), bpm=126, camelot="9A"), track("C", ("Z",), bpm=160, camelot="2B")
        self.assertTrue(any("5%" in s for s in guide_steps(a, b)))
        self.assertIn("cut, not a mix", guide_steps(a, c)[0])
        self.assertNotIn("echo", " ".join(guide_steps(a, c, Equipment(echo=False))).lower())


class Gig(unittest.TestCase):
    def test_readiness_and_sheet(self):
        a, b = track("A", ("X",), bpm=120, camelot="8A"), track("B", ("Y",), bpm=160, camelot="2B")
        checks = gig.readiness([a, b], {a.id: __file__}, {a.id: ("Verified", ""), b.id: ("Missing", "no file found")})
        self.assertEqual(checks[0]["level"], "bad")
        self.assertIn("1 of 2 tracks have no audio", checks[0]["text"])
        sheet = gig.gig_sheet("My set", [a, b], "flow")
        self.assertIn("Too far apart in speed", sheet)
        self.assertNotIn("8A &gt; 2B", sheet)


if __name__ == "__main__":
    unittest.main()
