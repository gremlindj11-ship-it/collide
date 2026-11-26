"""Regression tests for 0.7. Each names the failure it guards against; several were found by running
0.6 against a real 162-file rekordbox folder for the first time."""
import csv
import json
import sqlite3
import subprocess
import unittest
from pathlib import Path
from types import SimpleNamespace

from collide import cli, safety
from collide.core import AudioFile, Track, loose_overlap, match_score, split_version
from collide.store import MIGRATIONS, Store

from test_intake import IntakeCase, noise, playlist


def track(title, artists, version="", duration=200.0, isrc=""):
    return Track(id=title, name=title, title=title, version=version, artists=artists, isrc=isrc, duration=duration)


class Matching(unittest.TestCase):
    def test_feat_in_the_artist_tag_no_longer_erases_the_title(self):
        """Was: artist 'Blundetto feat. Chico Mann' made the search text just 'blundetto', so the track was never found."""
        f = AudioFile(path="/m/10 - Tengo Fe.mp3", artist="Blundetto feat. Chico Mann", title="Tengo Fe")
        self.assertIn("tengo", f.haystack.split())
        self.assertIn("chico", f.haystack.split())

    def test_original_in_brackets_is_a_version_not_part_of_the_title(self):
        """Was: 'Somethin' Here (Original)' did not match 'Somethin' Here'."""
        self.assertEqual(split_version("Somethin' Here (Original)"), ("Somethin' Here", "Original"))
        f = AudioFile(path="/m/04. Somethin' Here (Original).flac", artist="Terrence Parker", title="Somethin' Here", version="Original")
        self.assertGreaterEqual(match_score(track("Somethin\u2019 Here", ["Terrence Parker"], "Original Mix"), f), 0.82)

    def test_a_sequel_number_makes_it_a_different_track(self):
        """Was: 'NIGHT DRIVE' scored 0.96 against 'NIGHT DRIVE 2' and was only saved by its length."""
        f = AudioFile(path="/m/01 NIGHT DRIVE.flac", artist="Example Artist", title="NIGHT DRIVE")
        self.assertLess(match_score(track("NIGHT DRIVE 2", ["Example Artist"]), f), 0.82)
        g = AudioFile(path="/m/02 Lantern.mp3", artist="Second Artist", title="02 Lantern")  # a leading track number is not a sequel
        self.assertGreaterEqual(match_score(track("Lantern", ["Second Artist"]), g), 0.82)

    def test_loose_overlap_sees_through_swapped_tags(self):
        f = AudioFile(path="/m/Ame Strong (Tout Est Bleu  Fransois K Remix).mp3", artist="GlubHouse", title="Ame Strong", version="Tout Est Bleu  Fransois K Remix")
        share, found = loose_overlap(track("Tout Est Bleu", ["\u00c2me Strong", "Francois Kevorkian"], "Francois Kevorkian Mix"), f)
        self.assertGreaterEqual(share, 0.6)
        self.assertGreaterEqual(found, 3)


class Safety(unittest.TestCase):
    def test_disguised_names_are_refused_without_opening(self):
        self.assertTrue(safety.name_problem("Artist - Track.exe.mp3"))
        self.assertTrue(safety.name_problem("Artist - Track\u202e3pm.exe"))
        self.assertTrue(safety.name_problem("Track\x07.mp3"))
        self.assertEqual(safety.name_problem("01. Artist - Track (feat. Someone) [Remix].mp3"), "")
        self.assertEqual(safety.name_problem("Mr. Scruff - Get A Move On.mp3"), "")

    def test_csv_cells_cannot_become_formulas(self):
        self.assertEqual(safety.csv_safe("=HYPERLINK(\"http://x\")"), "'=HYPERLINK(\"http://x\")")
        self.assertEqual(safety.csv_safe("+1 (Remix)"), "'+1 (Remix)")
        self.assertEqual(safety.csv_safe("Plain"), "Plain")
        self.assertEqual(safety.csv_safe(3), 3)

    def test_defender_results_fail_closed(self):
        calls = []

        def fake(rc, status='{"AntivirusEnabled":true,"RealTimeProtectionEnabled":true,"AntivirusSignatureAge":1}'):
            def run(cmd, **kw):
                calls.append(cmd)
                if "powershell.exe" in cmd[0]:
                    return SimpleNamespace(returncode=0, stdout=status)
                return SimpleNamespace(returncode=rc, stdout="")
            return run

        keep = safety.RUN, safety.IS_WINDOWS, safety._mpcmdrun
        try:
            safety.IS_WINDOWS, safety._mpcmdrun = True, lambda: "MpCmdRun.exe"
            for rc, want in ((0, "clean"), (2, "threat"), (1, "unknown")):
                safety._status_cache.clear()
                safety.RUN = fake(rc)
                self.assertEqual(safety.defender_check("C:\\x; rm -rf & calc.mp3")[0], want)
            self.assertEqual(calls[-1][-2], "C:\\x; rm -rf & calc.mp3")  # the path is one argument, never part of a command line
            safety._status_cache.clear()
            safety.RUN = fake(0, '{"AntivirusEnabled":true,"RealTimeProtectionEnabled":false}')
            self.assertEqual(safety.defender_check("x.mp3")[0], "unknown")  # protection off: nothing is called clean
            safety._status_cache.clear()
            safety.RUN = fake(0, "not json")
            self.assertEqual(safety.defender_check("x.mp3")[0], "unknown")
            safety._status_cache.clear()
            safety._mpcmdrun = lambda: None
            safety.RUN = fake(0)
            self.assertEqual(safety.defender_check("x.mp3")[0], "unknown")
        finally:
            safety.RUN, safety.IS_WINDOWS, safety._mpcmdrun = keep
            safety._status_cache.clear()


class IntakeSafety(IntakeCase):
    def test_a_program_renamed_to_mp3_never_reaches_a_decoder_or_the_library(self):
        playlist(self.out / "imports/playlists/Set.csv", [("Song One", "Alpha", 30000, "")])
        (self.inc / "Alpha - Song One.mp3").write_bytes(b"MZ\x90\x00" + b"\x00" * 4096)
        (self.inc / "Alpha - Song One.exe.flac").write_bytes(b"fLaC" + b"\x00" * 4096)
        ok = self.inc / "ok.flac"
        noise(ok, 30, 1)
        (self.inc / "Wrong label.wav").write_bytes(ok.read_bytes())  # flac bytes under a .wav name
        (self.inc / "setup.exe").write_bytes(b"MZ")
        it = self.intake()
        it.scan()
        it.run()
        st = self.states(it)
        self.assertEqual(st["Alpha - Song One.mp3"], "failed")
        self.assertEqual(st["Alpha - Song One.exe.flac"], "failed")
        self.assertEqual(st["Wrong label.wav"], "failed")
        self.assertNotIn("setup.exe", st)
        self.assertEqual(self.library_files(), [])
        it.write_reports()
        report = (self.rev / "review.html").read_text(encoding="utf-8")
        self.assertIn("setup.exe", report)
        self.assertIn("Blocked", report)
        self.assertTrue((self.inc / "setup.exe").exists())  # reported, never deleted

    def test_defender_threat_or_doubt_keeps_a_good_looking_file_out(self):
        playlist(self.out / "imports/playlists/Set.csv", [("Song One", "Alpha", 30000, "")])
        noise(self.inc / "Alpha - Song One.flac", 30, 1)
        keep = safety.defender_check
        try:
            safety.defender_check = lambda p: ("unknown", "Microsoft Defender real-time protection is switched off")
            it = self.intake()
            it.scan(); it.run()
            self.assertEqual(self.states(it), {"Alpha - Song One.flac": "pending"})
            self.assertEqual(self.library_files(), [])
            safety.defender_check = lambda p: ("threat", "Microsoft Defender flagged this file")
            it.store.db.execute("UPDATE queue SET next_try=0")  # skip the retry wait
            it.scan(); it.run()
            self.assertEqual(self.states(it), {"Alpha - Song One.flac": "failed"})
            self.assertEqual(self.library_files(), [])
            self.assertTrue((self.inc / "Alpha - Song One.flac").exists())
        finally:
            safety.defender_check = keep

    def test_hostile_names_are_escaped_in_reports(self):
        playlist(self.out / "imports/playlists/Set.csv", [("=cmd|' /C calc'!A0", "<script>alert(1)</script>", 30000, "")])
        noise(self.inc / "<img src=x onerror=alert(1)>.flac", 20, 3)
        it = self.intake()
        it.scan(); it.run()
        it.write_reports()
        self.assertNotIn("<img src=x", (self.rev / "review.html").read_text(encoding="utf-8"))
        with open(self.rev / "missing.csv", encoding="utf-8-sig", newline="") as fh:
            rows = list(csv.reader(fh))
        self.assertTrue(rows[1][1].startswith("'="))


class LooseMatch(IntakeCase):
    def test_badly_tagged_file_is_offered_for_review_not_silently_accepted_or_lost(self):
        """Was: a file with artist and title swapped in its tags was reported as 'not on your lists'."""
        playlist(self.out / "imports/playlists/Set.csv", [("Tout Est Bleu - Francois Kevorkian Mix", "Ame Strong;Francois Kevorkian", 40000, "")])
        f = self.inc / "Ame Strong (Tout Est Bleu  Fransois K Remix).flac"
        noise(f, 40, 7, "-metadata", "artist=GlubHouse", "-metadata", "title=Ame Strong")
        other = self.inc / "Ame Strong (Tout Est Bleu  Some Other Remix).flac"
        noise(other, 70, 8, "-metadata", "artist=GlubHouse", "-metadata", "title=Ame Strong")  # different length: no suggestion
        it = self.intake()
        it.scan(); it.run()
        st = self.states(it)
        self.assertEqual(st[f.name], "wrong_version")
        self.assertEqual(st[other.name], "unmatched")
        self.assertEqual(self.library_files(), [])
        item = [i for i in it.review_items() if i["name"] == f.name][0]
        self.assertIn("possible match only", item["why"][0])
        it.decide_many([item["id"]], True)
        it.run(); it.copy_pending()
        self.assertEqual(self.states(it)[f.name], "verified")
        self.assertEqual(len(self.library_files()), 1)


class DataSafety(IntakeCase):
    def test_upgrading_a_0_6_database_backs_it_up_first_and_keeps_every_row(self):
        self.out.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(self.out / "collide.db")
        for stmt in MIGRATIONS[0].split(";"):
            if stmt.strip():
                db.execute(stmt)
        db.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT)")
        db.execute("INSERT INTO meta VALUES ('schema', '1')")
        db.execute("INSERT INTO wanted (id, artist, title) VALUES ('w1', 'A', 'T')")
        db.execute("INSERT INTO files (path, state, sha256) VALUES ('/x/a.flac', 'verified', 'abc')")
        db.commit(); db.close()
        s = Store(self.out)
        try:
            self.assertEqual(s.one("SELECT value FROM meta WHERE key='schema'")[0], str(len(MIGRATIONS)))
            self.assertEqual(s.one("SELECT COUNT(*) FROM files")[0], 1)
            self.assertEqual(s.one("SELECT COUNT(*) FROM provenance")[0], 0)
            backups = list((self.out / "backups").glob("collide-*before-schema-2.db"))
            self.assertEqual(len(backups), 1)
            old = sqlite3.connect(backups[0])
            self.assertEqual(old.execute("SELECT value FROM meta WHERE key='schema'").fetchone()[0], "1")
            old.close()
        finally:
            s.close()

    def test_adopt_copies_old_data_and_leaves_the_old_folder_alone(self):
        old = self.tmp / "old" / "collide"
        playlist(old / "imports/playlists/Set.csv", [("Song One", "Alpha", 30000, "")])
        (old / "config.json").write_text(json.dumps({"incoming": str(self.inc), "library": str(self.lib), "review": str(self.rev)}), encoding="utf-8")
        Store(old).close()
        before = sorted(p.name for p in old.rglob("*"))
        new = self.tmp / "Data"
        said = []
        cli.SINK = said.append
        try:
            cli.cmd_adopt(SimpleNamespace(source=str(old), out=str(new)))
            cli.cmd_adopt(SimpleNamespace(source=str(old), out=str(new)))  # second run changes nothing
        finally:
            cli.SINK = None
        self.assertTrue((new / "collide.db").is_file())
        self.assertTrue((new / "imports/playlists/Set.csv").is_file())
        self.assertEqual(json.loads((new / "config.json").read_text())["incoming"], str(self.inc))
        self.assertEqual(sorted(p.name for p in old.rglob("*")), before)
        self.assertIn("Already set up", said[-1])

    def test_default_data_folder_is_not_the_program_folder(self):
        import collide

        self.assertNotEqual(Path(cli.default_out()).resolve(), Path(collide.__file__).parent.resolve())

    def test_source_is_recorded_against_the_content_and_overlap_is_reported(self):
        playlist(self.out / "imports/playlists/A.csv", [("Song One", "Alpha", 30000, "TST000000001")])
        playlist(self.out / "imports/playlists/B.csv", [("Song One", "Alpha", 30000, "TST000000001"), ("Song Two", "Beta", 30000, "TST000000002")])
        noise(self.inc / "Alpha - Song One.flac", 30, 1)
        it = self.intake()
        it.scan(); it.run()
        src = it.sources()
        self.assertEqual([s["source"] for s in src], ["unknown"])
        self.assertEqual(it.set_source(src[0]["id"], "purchased", "Bandcamp order 123"), "Recorded.")
        self.assertTrue(it.set_source(src[0]["id"], "not-a-source").startswith("Unknown source"))
        self.assertEqual(it.sources()[0]["source"], "purchased")
        self.assertEqual(it.overlap()["pairs"], {"A + B": 1})
        miss = it.missing_rows()
        self.assertEqual([m["title"] for m in miss], ["Song Two"])
        self.assertTrue(miss[0]["links"]["Bandcamp"].startswith("https://bandcamp.com/search?q="))


if __name__ == "__main__":
    unittest.main()
