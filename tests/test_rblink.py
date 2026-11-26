import os
"""The Rekordbox link: snapshots must be consistent or not used at all, and the last good one must survive."""
import shutil
import tempfile
import unittest
from pathlib import Path

from collide import rblink


class Snapshots(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.src, self.dest = self.tmp / "rekordbox", self.tmp / "snap"
        self.src.mkdir()
        (self.src / "master.db").write_bytes(b"version one")
        (self.src / "master.db-wal").write_bytes(b"journal one")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def ok(self, f):
        return {"tracks": 1}

    def test_good_copy_is_promoted_with_its_journal_and_unchanged_database_is_not_recopied(self):
        s = rblink.snapshot(self.src, self.dest, validate=self.ok)
        self.assertTrue(s["ok"] and s["changed"])
        self.assertEqual((self.dest / "good" / "master.db").read_bytes(), b"version one")
        self.assertEqual((self.dest / "good" / "master.db-wal").read_bytes(), b"journal one")
        calls = []
        s = rblink.snapshot(self.src, self.dest, validate=lambda f: calls.append(f) or {"tracks": 1})
        self.assertFalse(s["changed"])
        self.assertEqual(calls, [])

    def test_a_copy_that_will_not_open_is_discarded_and_the_last_good_snapshot_is_kept(self):
        rblink.snapshot(self.src, self.dest, validate=self.ok)
        (self.src / "master.db").write_bytes(b"version two, damaged")

        def broken(f):
            raise ValueError("file is not a database")

        s = rblink.snapshot(self.src, self.dest, tries=2, validate=broken)
        self.assertTrue(s["ok"])  # still usable: the old snapshot
        self.assertTrue(s["stale"])
        self.assertIn("Still using the snapshot", s["error"])
        self.assertEqual((self.dest / "good" / "master.db").read_bytes(), b"version one")
        self.assertEqual([p.name for p in self.dest.iterdir() if p.name.startswith("incoming")], [])  # no debris

    def test_a_write_during_the_copy_is_noticed_and_retried(self):
        n = {"calls": 0}

        def writes_once(f):  # stands in for Rekordbox changing the file mid-copy on the first attempt
            n["calls"] += 1
            return {"tracks": 1}

        real = rblink._signature
        seq = {"i": 0}

        def sig(src):
            seq["i"] += 1
            base = real(src)
            return base if seq["i"] != 3 else (("master.db", 999, 1),) + base[1:]  # 1: unchanged-check, 2: before, 3: after (differs)

        rblink._signature = sig
        try:
            s = rblink.snapshot(self.src, self.dest, validate=writes_once)
        finally:
            rblink._signature = real
        self.assertTrue(s["ok"])
        self.assertEqual(n["calls"], 1)  # the torn first copy was never even opened

    def test_no_good_snapshot_and_a_bad_copy_means_not_connected_rather_than_wrong_data(self):
        def broken(f):
            raise ValueError("nope")

        s = rblink.snapshot(self.src, self.dest, tries=1, validate=broken)
        self.assertFalse(s["ok"])
        self.assertIsNone(rblink.load(self.dest))

    def test_previous_snapshot_is_retained_when_a_new_one_is_promoted(self):
        rblink.snapshot(self.src, self.dest, validate=self.ok)
        (self.src / "master.db").write_bytes(b"version two")
        st = os.stat(self.src / "master.db")
        os.utime(self.src / "master.db", ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000_000))  # a real save moves the clock
        rblink.snapshot(self.src, self.dest, validate=self.ok)
        self.assertEqual((self.dest / "good" / "master.db").read_bytes(), b"version two")
        self.assertEqual((self.dest / "previous" / "master.db").read_bytes(), b"version one")


class Sending(unittest.TestCase):
    def test_m3u8_has_only_paths_and_windows_separators(self):
        tmp = Path(tempfile.mkdtemp())
        try:
            f = rblink.write_m3u8(tmp / "link", "COLLIDE - Friday: set?", ["C:/Users/DJ/Music/rekordbox/A - B.mp3", "C:\\x\\y.flac"])
            self.assertEqual(f.read_text(encoding="utf-8").splitlines(), ["#EXTM3U", "C:\\Users\\DJ\\Music\\rekordbox\\A - B.mp3", "C:\\x\\y.flac"])
            self.assertNotIn("?", f.name)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_played_together_counts_back_to_back_pairs_and_ignores_reloads(self):
        pt = rblink.played_together([{"name": "a", "tracks": ["1", "2", "2", "3"]}, {"name": "b", "tracks": ["1", "2"]}])
        self.assertEqual((pt["sessions"], pt["transitions"], pt["repeated"]), (2, 3, 1))
        self.assertEqual(pt["pairs"][("1", "2")], 2)


if __name__ == "__main__":
    unittest.main()
