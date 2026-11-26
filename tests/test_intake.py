"""Regression tests for the intake pipeline, storage and local API.

Each test names the failure it guards against. Audio is generated with FFmpeg so the right answer is known.
"""
import csv
import io
import json
import os
import shutil
import sqlite3
import subprocess
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

from collide import fingerprint, intake, library, quality, tricks
from collide.core import Cache, read_audio
from collide.intake import Intake, Lock
from collide.store import Store

FF = shutil.which("ffmpeg")
HEADER = ["Track URI", "ISRC", "Track Name", "Album Name", "Artist Name(s)", "Duration (ms)", "Genres", "Record Label", "Energy", "Key", "Mode", "Tempo"]


def ff(*args):
    subprocess.run([FF, "-v", "error", "-y", *args], check=True)


def noise(dest, seconds=30, seed=1, *extra):
    """Full-range audio, so an honest file passes the quality checks."""
    ff("-f", "lavfi", "-i", f"anoisesrc=color=white:amplitude=0.3:sample_rate=44100:seed={seed}", "-t", str(seconds), *extra, str(dest))


def playlist(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(HEADER)
        for i, (name, artist, ms, isrc) in enumerate(rows):
            w.writerow([f"spotify:track:{path.stem}{i}", isrc, name, "Album", artist, ms, "house", "Label", 0.6, 0, 1, 124])


@unittest.skipUnless(FF, "ffmpeg not installed")
class IntakeCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.out = self.tmp / "collide"
        self.inc, self.lib, self.rev = self.tmp / "Incoming", self.tmp / "Rekordbox", self.tmp / "Review"
        for d in (self.inc, self.lib, self.rev):
            d.mkdir(parents=True)
        intake.save_settings(self.out, {"incoming": str(self.inc), "library": str(self.lib), "review": str(self.rev), "music": [], "min_kbps": 320})
        self.open = []

    def tearDown(self):
        for it in self.open:
            it.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def intake(self, **kw):
        it = Intake(self.out, say=lambda *_: None, settle=0, **kw)
        self.open.append(it)
        return it

    def states(self, it):
        return {Path(r["path"]).name: r["state"] for r in it.store.all("SELECT path, state FROM files")}

    def library_files(self):
        return sorted(p.name for p in self.lib.iterdir())


class StrictIntake(IntakeCase):
    def test_only_verified_files_enter_the_library(self):
        """Was: suspicious ('check') files were copied into the library alongside good ones."""
        playlist(self.out / "imports/playlists/Set.csv", [("Song One", "Alpha", 30000, "TST000000001"), ("Song Two", "Beta", 30000, "TST000000002"),
                 ("Song Three", "Gamma", 30000, "TST000000003"), ("Song Four", "Delta", 30000, "TST000000004"), ("Song Five", "Eps", 30000, "TST000000005")])
        noise(self.inc / "Alpha - Song One.flac", 30, 1)
        noise(self.tmp / "low.mp3", 30, 2, "-b:a", "128k")
        ff("-i", str(self.tmp / "low.mp3"), str(self.inc / "Beta - Song Two.flac"))  # fake lossless
        noise(self.inc / "Gamma - Song Three.mp3", 30, 3, "-b:a", "128k")  # low bitrate
        noise(self.inc / "Delta - Song Four (Extended Mix).mp3", 60, 4, "-b:a", "320k")  # wrong version
        noise(self.inc / "Zed - Something Else.flac", 20, 5)  # not requested
        it = self.intake()
        self.assertEqual(it.scan(), 5)
        it.run()
        self.assertEqual(self.states(it), {"Alpha - Song One.flac": "verified", "Beta - Song Two.flac": "quality_review", "Gamma - Song Three.mp3": "quality_review",
                                           "Delta - Song Four (Extended Mix).mp3": "wrong_version", "Zed - Something Else.flac": "unmatched"})
        self.assertEqual(self.library_files(), ["Alpha - Song One.flac"])  # one verified file, one file in the library
        self.assertTrue((self.rev / "Quality review" / "Beta - Song Two.flac").exists())
        self.assertTrue((self.rev / "Wrong version" / "Delta - Song Four (Extended Mix).mp3").exists())
        self.assertEqual(len(list(self.inc.iterdir())), 5)  # originals are never moved or deleted
        p = it.progress()
        self.assertEqual((p["requested"], p["verified"], p["review"], p["missing"]), (5, 1, 3, 1))
        self.assertEqual([t.title for t in it.missing()], ["Song Five"])
        it.write_reports()
        self.assertIn("Song Five", (self.rev / "missing.csv").read_text(encoding="utf-8-sig"))

        # a false positive can be approved explicitly, and only then enters the library
        two = next(i for i in it.review_items() if i["name"].startswith("Beta"))
        self.assertIn("fake lossless", " ".join(two["why"]))
        it.decide(two["id"], True)
        it.run()
        self.assertIn("Beta - Song Two.flac", self.library_files())
        self.assertIn("you approved it despite", " ".join(json.loads(it.store.one("SELECT notes FROM files WHERE id=?", (two["id"],))["notes"])))
        # and one can be kept out without touching the file
        three = next(i for i in it.review_items() if i["name"].startswith("Gamma"))
        it.decide(three["id"], False)
        self.assertNotIn(three["id"], [i["id"] for i in it.review_items()])
        self.assertTrue((self.inc / "Gamma - Song Three.mp3").exists())

    def test_repeat_imports_change_nothing(self):
        """Running intake again on the same folder must not re-copy, duplicate or re-queue anything."""
        playlist(self.out / "imports/playlists/Set.csv", [("Song One", "Alpha", 30000, "")])
        noise(self.inc / "Alpha - Song One.flac", 30, 1)
        it = self.intake()
        it.scan(); it.run()
        before = (self.library_files(), os.stat(self.lib / "Alpha - Song One.flac").st_mtime_ns)
        for _ in range(3):
            self.assertEqual(it.scan(), 0)
            self.assertEqual(it.run()["processed"], 0)
        self.assertEqual((self.library_files(), os.stat(self.lib / "Alpha - Song One.flac").st_mtime_ns), before)
        self.assertEqual(it.enqueue([self.inc / "Alpha - Song One.flac"] * 2), 0)  # duplicate events are ignored

    def test_missing_ffmpeg_never_verifies(self):
        """Was: without FFmpeg the decode checks were skipped and the file passed as fine."""
        playlist(self.out / "imports/playlists/Set.csv", [("Song One", "Alpha", 30000, "")])
        noise(self.inc / "Alpha - Song One.flac", 30, 1)
        real = quality.ffmpeg
        quality.ffmpeg = lambda: None
        try:
            it = self.intake()
            it.scan(); it.run()
            self.assertEqual(self.states(it), {"Alpha - Song One.flac": "pending"})
            self.assertEqual(self.library_files(), [])
            self.assertEqual(it.progress()["verified"], 0)
        finally:
            quality.ffmpeg = real
        it.store.db.execute("UPDATE queue SET next_try=0")  # FFmpeg installed later: the waiting file is picked up
        it.run()
        self.assertEqual(self.states(it), {"Alpha - Song One.flac": "verified"})

    def test_damaged_audio_fails_and_is_not_cached_as_fine(self):
        """FFmpeg's exit status and decode errors are read; a broken file is never verified."""
        playlist(self.out / "imports/playlists/Set.csv", [("Song One", "Alpha", 30000, "")])
        good = self.tmp / "good.flac"
        noise(good, 30, 1)
        data = good.read_bytes()
        (self.inc / "Alpha - Song One.flac").write_bytes(data[: len(data) // 3])  # cut off part-way
        it = self.intake()
        it.scan(); it.run()
        self.assertIn(self.states(it)["Alpha - Song One.flac"], ("quality_review", "failed"))
        self.assertEqual(self.library_files(), [])
        af = read_audio(self.inc / "Alpha - Song One.flac")
        q = quality.check(af, None)
        self.assertTrue(q.bad)


class UpgradesAndCollisions(IntakeCase):
    def test_better_copy_replaces_worse_without_losing_anything(self):
        """Was: an existing destination name blocked the upgrade; nothing recorded which copy was current."""
        playlist(self.out / "imports/playlists/Set.csv", [("Song One", "Alpha", 30000, "")])
        master = self.tmp / "master.wav"
        noise(master, 30, 1)
        ff("-i", str(master), "-b:a", "320k", str(self.inc / "Alpha - Song One.mp3"))
        it = self.intake()
        it.scan(); it.run()
        self.assertEqual(self.library_files(), ["Alpha - Song One.mp3"])
        ff("-i", str(master), str(self.inc / "alpha_song_one_lossless.flac"))
        ff("-i", str(master), "-metadata", "artist=Alpha", "-metadata", "title=Song One", str(self.inc / "alpha_song_one_lossless.flac"))
        it.scan(); it.run()
        st = self.states(it)
        self.assertEqual((st["alpha_song_one_lossless.flac"], st["Alpha - Song One.mp3"]), ("verified", "superseded"))
        self.assertEqual(self.library_files(), ["Alpha - Song One.flac"])  # the better copy is now the library copy
        self.assertTrue((self.rev / "Superseded" / "Alpha - Song One.mp3").exists())  # the old COPY was moved, not deleted
        self.assertTrue((self.inc / "Alpha - Song One.mp3").exists())  # and the original is untouched
        # a third copy of the same recording that is no better is a duplicate, not a second library file
        ff("-i", str(master), "-b:a", "320k", "-metadata", "artist=Alpha", "-metadata", "title=Song One", str(self.inc / "again.mp3"))
        it.scan(); it.run()
        self.assertEqual(self.states(it)["again.mp3"], "duplicate")
        self.assertEqual(self.library_files(), ["Alpha - Song One.flac"])
        # the very same bytes under another name: identical file
        shutil.copyfile(self.inc / "alpha_song_one_lossless.flac", self.inc / "copy of it.flac")
        it.scan(); it.run()
        self.assertEqual(self.states(it)["copy of it.flac"], "duplicate")
        self.assertIn("same bytes", it.store.one("SELECT notes FROM files WHERE path LIKE '%copy of it.flac'")["notes"])

    def test_different_audio_for_the_same_track_goes_to_review(self):
        """A second file that matches by name but is a different recording must not silently replace or join the first."""
        playlist(self.out / "imports/playlists/Set.csv", [("Song One", "Alpha", 30000, "")])
        noise(self.inc / "Alpha - Song One.mp3", 30, 1, "-b:a", "320k")
        it = self.intake()
        it.scan(); it.run()
        noise(self.inc / "Alpha - Song One.flac", 30, 99)  # same name and length, different audio
        it.scan(); it.run()
        self.assertEqual(self.states(it), {"Alpha - Song One.mp3": "verified", "Alpha - Song One.flac": "quality_review"})
        self.assertEqual(self.library_files(), ["Alpha - Song One.mp3"])
        item = it.review_items()[0]
        self.assertEqual(item["approve"], "replace")
        it.decide(item["id"], True); it.run()
        self.assertEqual(self.library_files(), ["Alpha - Song One.flac"])

    def test_colliding_names_never_share_a_destination(self):
        """Was: two different tracks whose names clean up to the same text were written to one file. Also: ISRC matching."""
        playlist(self.out / "imports/playlists/Set.csv", [("A/B", "Art", 30000, "TST000000011"), ("A:B", "Art", 30000, "TST000000012")])
        noise(self.inc / "first.flac", 30, 1, "-metadata", "ISRC=TST000000011", "-metadata", "artist=Art", "-metadata", "title=A/B")
        noise(self.inc / "second.flac", 30, 2, "-metadata", "ISRC=TST000000012", "-metadata", "artist=Art", "-metadata", "title=A:B")
        it = self.intake()
        it.scan(); it.run()
        self.assertEqual(set(self.states(it).values()), {"verified"})
        files = self.library_files()
        self.assertEqual(len(files), 2)
        self.assertEqual(len({f.lower() for f in files}), 2)
        by_wanted = {r["wanted_id"]: r["library_path"] for r in it.store.all("SELECT wanted_id, library_path FROM files")}
        self.assertEqual(len(set(by_wanted.values())), 2)
        a = fingerprint.fingerprint(by_wanted["TST000000011"], 30)
        self.assertLess(fingerprint.distance(a, fingerprint.fingerprint(str(self.inc / "first.flac"), 30)), 0.05)  # each track got its own audio

    def test_a_file_already_in_the_library_folder_is_not_overwritten(self):
        playlist(self.out / "imports/playlists/Set.csv", [("Song One", "Alpha", 30000, "")])
        (self.lib / "Alpha - Song One.flac").write_bytes(b"something the user put here")
        noise(self.inc / "Alpha - Song One.flac", 30, 1)
        it = self.intake()
        it.scan(); it.run()
        self.assertEqual((self.lib / "Alpha - Song One.flac").read_bytes(), b"something the user put here")
        self.assertEqual(len(self.library_files()), 2)

    def test_wrong_remix_of_the_same_length_is_rejected(self):
        """Was: a different remix was accepted because its length matched."""
        playlist(self.out / "imports/playlists/Set.csv", [("Song One - Alpha Remix", "Art;Alpha", 30000, "")])
        noise(self.inc / "Art - Song One (Beta Remix).flac", 30, 1)
        it = self.intake()
        it.scan(); it.run()
        self.assertEqual(self.states(it), {"Art - Song One (Beta Remix).flac": "wrong_version"})
        self.assertEqual(self.library_files(), [])


class QueueSafety(IntakeCase):
    def test_interrupted_processing_recovers(self):
        """A crash mid-check must not lose the file or leave it half-done."""
        playlist(self.out / "imports/playlists/Set.csv", [("Song One", "Alpha", 30000, "")])
        noise(self.inc / "Alpha - Song One.flac", 30, 1)
        it = self.intake()
        it.scan()
        it.store.db.execute("UPDATE queue SET state='working'")  # as if COLLIDE was killed here
        it.store.db.execute("INSERT INTO files (path, state, first_seen, updated) VALUES (?, 'analysing', 0, 0)", (str((self.inc / 'Alpha - Song One.flac').resolve()),))
        (self.lib / "Alpha - Song One.flac.part").write_bytes(b"half a copy")
        it.close(); self.open.remove(it)
        again = self.intake()
        again.run()
        self.assertEqual(self.states(again), {"Alpha - Song One.flac": "verified"})
        self.assertIn("Alpha - Song One.flac", self.library_files())
        self.assertEqual(again.store.one("SELECT COUNT(*) AS n FROM history WHERE event='recovered'")["n"], 1)

    def test_only_one_worker_and_shared_queue(self):
        """Simultaneous events must not process the same file twice or corrupt anything."""
        playlist(self.out / "imports/playlists/Set.csv", [("Song One", "Alpha", 30000, ""), ("Song Two", "Beta", 30000, "")])
        noise(self.inc / "Alpha - Song One.flac", 30, 1)
        noise(self.inc / "Beta - Song Two.flac", 30, 2)
        first, second = self.intake(), self.intake()
        lock = Lock(self.out / "collide.lock")
        self.assertTrue(lock.acquire())  # another COLLIDE is busy
        try:
            self.assertEqual(second.enqueue([self.inc]), 2)
            self.assertTrue(second.run()["busy"])  # it does not start a second worker ...
            self.assertEqual(second.progress()["queued"], 2)  # ... and its files wait in the shared queue
        finally:
            lock.release()
        results = []
        threads = [threading.Thread(target=lambda i=i: results.append(i.run())) for i in (first, second)]
        [t.start() for t in threads]; [t.join() for t in threads]
        self.assertEqual(sum(r.get("processed", 0) for r in results), 2)  # each file checked exactly once
        self.assertEqual(len(self.library_files()), 2)
        self.assertEqual(first.store.one("SELECT COUNT(*) AS n FROM history WHERE event='verified'")["n"], 2)

    def test_files_still_being_written_are_left_alone(self):
        playlist(self.out / "imports/playlists/Set.csv", [("Song One", "Alpha", 30000, ""), ("Song Two", "Beta", 30000, "")])
        noise(self.inc / "Alpha - Song One.flac", 30, 1)
        noise(self.inc / "Beta - Song Two.flac", 30, 2)
        (self.inc / "Beta - Song Two.flac.part").write_bytes(b"")  # a downloader's marker beside the file
        noise(self.inc / "Half.mp3.crdownload.mp3", 5, 3, "-b:a", "128k")
        it = Intake(self.out, say=lambda *_: None, settle=30)  # a file touched under 30 s ago is not stable yet
        self.open.append(it)
        it.scan()
        self.assertEqual(it.run()["processed"], 0)
        self.assertEqual(self.library_files(), [])
        old = time.time() - 120
        os.utime(self.inc / "Alpha - Song One.flac", (old, old))
        it.store.db.execute("UPDATE queue SET next_try=0")
        it.scan(); it.run()
        self.assertEqual(self.library_files(), ["Alpha - Song One.flac"])  # the settled one goes through; the marked one waits

    def test_unexpected_errors_are_retried_then_given_up(self):
        playlist(self.out / "imports/playlists/Set.csv", [("Song One", "Alpha", 30000, "")])
        noise(self.inc / "Alpha - Song One.flac", 30, 1)
        it = self.intake()
        it.scan()
        real = it.process
        it.process = lambda path: (_ for _ in ()).throw(OSError("disk hiccup"))
        for _ in range(intake.MAX_ATTEMPTS + 1):
            it.store.db.execute("UPDATE queue SET next_try=0")
            it.run()
        self.assertEqual(it.store.one("SELECT state FROM queue")["state"], "failed")
        self.assertEqual(self.states(it), {"Alpha - Song One.flac": "failed"})
        it.process = real
        self.assertEqual(self.library_files(), [])


class Storage(unittest.TestCase):
    def setUp(self):
        self.out = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.out, ignore_errors=True)

    def test_damaged_database_is_restored_from_backup(self):
        s = Store(self.out)
        s.db.execute("INSERT INTO files (path, state, first_seen, updated) VALUES ('x.flac', 'verified', 0, 0)")
        s.backup()
        s.close()
        (self.out / "collide.db").write_bytes(b"this is not a database" * 200)
        for extra in ("collide.db-wal", "collide.db-shm"):
            (self.out / extra).unlink(missing_ok=True)
        s = Store(self.out)
        self.assertIn("Restored the backup", s.recovered)
        self.assertEqual(s.one("SELECT state FROM files WHERE path='x.flac'")["state"], "verified")
        self.assertTrue(list(self.out.glob("collide.damaged-*.db")))  # the broken file is kept, not deleted
        s.close()

    def test_damaged_database_without_backup_starts_clean(self):
        (self.out / "collide.db").write_bytes(b"garbage" * 500)
        s = Store(self.out)
        self.assertIn("Started a fresh one", s.recovered)
        self.assertEqual(s.one("SELECT COUNT(*) AS n FROM files")["n"], 0)
        s.close()

    def test_failed_transaction_writes_nothing(self):
        s = Store(self.out)
        with self.assertRaises(RuntimeError):
            with s.tx() as db:
                db.execute("INSERT INTO files (path, state, first_seen, updated) VALUES ('y.flac', 'verified', 0, 0)")
                raise RuntimeError("power cut")
        self.assertEqual(s.one("SELECT COUNT(*) AS n FROM files")["n"], 0)
        s.close()

    def test_newer_database_is_refused_not_downgraded(self):
        s = Store(self.out)
        s.db.execute("UPDATE meta SET value='99' WHERE key='schema'")
        s.close()
        with self.assertRaises(RuntimeError):
            Store(self.out)
        db = sqlite3.connect(self.out / "collide.db")
        self.assertEqual(db.execute("SELECT value FROM meta WHERE key='schema'").fetchone()[0], "99")
        db.close()

    def test_corrupted_caches_are_ignored_or_set_aside(self):
        (self.out / ".collide-cache.json").write_text('{"scan": {"a|1|2": {"nonsense": true}}', encoding="utf-8")
        self.assertEqual(Cache(self.out / ".collide-cache.json").data["scan"], {})
        (self.out / ".collide-cache.json").write_text(json.dumps({"version": 1, "scan": {"old": {}}}), encoding="utf-8")
        self.assertEqual(Cache(self.out / ".collide-cache.json").data["scan"], {})  # an older format is not trusted
        (self.out / "intel.json").write_text("[1, 2, oops", encoding="utf-8")
        self.assertEqual(library.load_intel(self.out), {})
        (self.out / "tricks.json").write_text('[{"id": "x"', encoding="utf-8")
        self.assertEqual(tricks.load(self.out), [])
        self.assertTrue(list(self.out.glob("tricks.damaged-*.json")))  # kept for rescue, not overwritten
        (self.out / "config.json").write_text("not json", encoding="utf-8")
        self.assertEqual(intake.settings(self.out)["min_kbps"], 320)

    def test_earlier_install_keeps_working(self):
        """A 0.5 folder (JSON files, no database) opens without anything being removed or rewritten."""
        from collide.core import SCAN_VERSION

        (self.out / "tricks.json").write_text(json.dumps([{"id": "t1", "name": "n", "a": "A", "b": "B"}]), encoding="utf-8")
        (self.out / "ratings.jsonl").write_text('{"a": "A", "b": "B", "value": 1}\n', encoding="utf-8")
        (self.out / "profile.json").write_text('{"decks": 4}', encoding="utf-8")
        (self.out / "config.json").write_text('{"music": []}', encoding="utf-8")
        before = {p.name: p.read_bytes() for p in self.out.iterdir()}
        lib = library.assemble(self.out)
        self.assertEqual(lib.tracks, [])
        self.assertEqual(tricks.load(self.out)[0].id, "t1")
        self.assertEqual({n: (self.out / n).read_bytes() for n in before}, before)
        self.assertTrue((self.out / "collide.db").exists())
        self.assertGreaterEqual(SCAN_VERSION, 2)


@unittest.skipUnless(FF, "ffmpeg not installed")
class Fingerprints(unittest.TestCase):
    def test_same_recording_survives_re_encoding_and_differs_from_other_audio(self):
        tmp = Path(tempfile.mkdtemp())
        noise(tmp / "a.wav", 40, 1)
        ff("-i", str(tmp / "a.wav"), "-b:a", "128k", str(tmp / "a.mp3"))
        noise(tmp / "b.wav", 40, 2)
        fa, fm, fb = (fingerprint.fingerprint(str(tmp / n), 40) for n in ("a.wav", "a.mp3", "b.wav"))
        self.assertEqual(fingerprint.relation(fa, 40, fm, 40), "same recording")
        self.assertEqual(fingerprint.relation(fa, 40, fb, 40), "different")
        self.assertEqual(fingerprint.relation(fa, 40, fm, 75), "different")  # same sound, very different length: another edit
        with self.assertRaises(quality.DecodeError):
            (tmp / "junk.mp3").write_bytes(b"not audio at all")
            fingerprint.fingerprint(str(tmp / "junk.mp3"), 40)
        shutil.rmtree(tmp)


class LocalApi(unittest.TestCase):
    def setUp(self):
        from collide import ui

        self.out = Path(tempfile.mkdtemp())
        self.app = ui.App([], self.out)
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), ui.make_handler(self.app))
        self.port = self.server.server_port
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        shutil.rmtree(self.out, ignore_errors=True)

    def call(self, path, body=None, headers=None):
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", data=body, headers=headers or {}, method="POST" if body is not None else "GET")
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as e:
            return e.code, e.read()

    def test_other_websites_cannot_drive_collide(self):
        """Was: any web page open in the browser could POST to the local server and change things."""
        token = {"X-Collide-Token": self.app.token}
        self.assertEqual(self.call("/api/music", b'{"path": "/"}')[0], 403)  # no token
        self.assertEqual(self.call("/api/music", b'{"path": "/"}', {"X-Collide-Token": "guess"})[0], 403)
        self.assertEqual(self.call("/api/music", b'{"path": "/"}', dict(token, Origin="https://evil.example"))[0], 403)
        self.assertEqual(self.call("/api/music", b'{"path": "/"}', dict(token, **{"Sec-Fetch-Site": "cross-site"}))[0], 403)
        self.assertEqual(self.call("/api/state", headers={"Host": "evil.example"})[0], 403)  # DNS rebinding
        self.assertEqual(self.call("/api/state", headers={"Origin": "https://evil.example"})[0], 403)
        self.assertEqual(intake.settings(self.out)["music"], [])  # nothing got through
        self.assertEqual(self.call("/api/state")[0], 200)
        status, page = self.call("/")
        self.assertIn(self.app.token.encode(), page)  # only the real page is given the token
        self.assertEqual(self.call("/api/kit", b'{"decks": 3}', token)[0], 200)

    def test_uploads_never_overwrite_and_never_keep_partial_files(self):
        """Was: a second file with the same name replaced the first; an interrupted upload was kept as if complete."""
        inbox = Path(intake.settings(self.out)["incoming"])
        first, second = b"RIFF" + b"a" * 5000, b"RIFF" + b"b" * 7000
        self.assertEqual(self.app.import_file("Track.wav", "", io.BytesIO(first), len(first))["name"], "Track.wav")
        self.assertEqual(self.app.import_file("Track.wav", "", io.BytesIO(second), len(second))["name"], "Track (2).wav")
        self.assertEqual(((inbox / "Track.wav").read_bytes(), (inbox / "Track (2).wav").read_bytes()), (first, second))
        self.assertIn("already here", self.app.import_file("Track.wav", "", io.BytesIO(first), len(first))["note"])
        cut = self.app.import_file("Cut.wav", "", io.BytesIO(first[:1000]), len(first))  # connection dropped part-way
        self.assertIn("interrupted", cut["error"])
        self.assertEqual(sorted(p.name for p in inbox.iterdir()), ["Track (2).wav", "Track.wav"])  # no Cut.wav, no leftovers
        ok = b"Track URI,ISRC,Track Name\nx,y,Song\n"
        self.app.import_file("My list.csv", "", io.BytesIO(ok), len(ok))
        newer = ok + b"x2,y2,Song 2\n"
        self.app.import_file("My list.csv", "", io.BytesIO(newer), len(newer))
        folder = self.out / "imports" / "playlists"
        self.assertEqual((folder / "My list.csv").read_bytes(), newer)
        self.assertEqual(len(list(folder.glob("My list.previous-*.bak"))), 1)  # the earlier version is kept beside it

    def test_bad_trick_times_are_refused(self):
        from collide.core import Track

        a = Track(id="A", name="A", title="A", version="", artists=["x"], duration=200, bpm=120, camelot="8A")
        b = Track(id="B", name="B", title="B", version="", artists=["y"], duration=200, bpm=121, camelot="8A")
        self.app.tracks, self.app.index = [a, b], {"A": 0, "B": 1}
        kid = self.app.trick_action("save", {"a": 0, "b": 1})["tricks"][0]["id"]
        for bad in ("-10", "nan", "inf", "99:00", "1:99"):
            self.assertIn("error", self.app.trick_action("update", {"id": kid, "out_at": bad}), bad)
        self.assertIsNone(self.app.tricks[0].out_at)
        self.assertNotIn("error", self.app.trick_action("update", {"id": kid, "out_at": "1:30"}))
        self.assertEqual(self.app.tricks[0].out_at, 90.0)


if __name__ == "__main__":
    unittest.main()
