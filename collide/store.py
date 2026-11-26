"""COLLIDE's database: one SQLite file, <out>/collide.db.

What lives here (0.6): the intake pipeline. Every physical file COLLIDE has seen, what it was
decided to be, why, the processing queue, your review decisions, and a history of everything done.
Tricks, ratings and audio analysis are still JSON files this release (see docs/ARCHITECTURE.md for
the migration plan); nothing from an earlier install is removed or rewritten.

Three kinds of identity are kept apart:
  * wanted     - a release/version you asked for (from a playlist): artist, title, version, ISRC
  * recordings - one actual performance as audio, whatever the file format (acoustic fingerprint)
  * files      - one physical file on disk (path, size, time, SHA-256)

Safety: write-ahead logging, every change in a transaction, an integrity check on open, an automatic
backup before any schema change and once a day, and recovery from the newest good backup.
"""
from __future__ import annotations

import json
import shutil
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

MIGRATIONS = [
    # 1: first schema
    """
    CREATE TABLE wanted (id TEXT PRIMARY KEY, isrc TEXT, artist TEXT, title TEXT, version TEXT, duration REAL,
                         playlists TEXT NOT NULL DEFAULT '[]', added INTEGER);
    CREATE INDEX wanted_isrc ON wanted(isrc);
    CREATE TABLE recordings (id INTEGER PRIMARY KEY, wanted_id TEXT, created INTEGER);
    CREATE TABLE files (id INTEGER PRIMARY KEY, path TEXT NOT NULL UNIQUE, size INTEGER, mtime_ns INTEGER, sha256 TEXT,
                        fp BLOB, fp_version INTEGER, duration REAL, codec TEXT, bitrate INTEGER, lossless INTEGER,
                        artist TEXT, title TEXT, version TEXT, isrc TEXT,
                        state TEXT NOT NULL, wanted_id TEXT, recording_id INTEGER, score REAL,
                        notes TEXT NOT NULL DEFAULT '[]', quality TEXT, quality_version INTEGER,
                        library_path TEXT, review_path TEXT, approved TEXT NOT NULL DEFAULT '',
                        first_seen INTEGER, updated INTEGER);
    CREATE INDEX files_sha ON files(sha256);
    CREATE INDEX files_wanted ON files(wanted_id, state);
    CREATE TABLE queue (id INTEGER PRIMARY KEY, path TEXT NOT NULL UNIQUE, state TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0,
                        next_try REAL NOT NULL DEFAULT 0, error TEXT NOT NULL DEFAULT '', added INTEGER, updated INTEGER);
    CREATE TABLE history (id INTEGER PRIMARY KEY, at INTEGER, path TEXT, event TEXT, detail TEXT);
    CREATE TABLE owned (kind TEXT NOT NULL, key TEXT NOT NULL, detail TEXT NOT NULL DEFAULT '', PRIMARY KEY (kind, key));
    """,
    # 2 (0.7): where each file came from, keyed by content so it follows the file if it is renamed or copied
    """
    CREATE TABLE provenance (sha256 TEXT PRIMARY KEY, source TEXT NOT NULL DEFAULT 'unknown', origin TEXT NOT NULL DEFAULT '',
                             licence TEXT NOT NULL DEFAULT '', note TEXT NOT NULL DEFAULT '', set_by TEXT NOT NULL DEFAULT 'auto', updated INTEGER);
    """,
]
BACKUPS_KEPT = 5


class Store:
    def __init__(self, out: Path):
        self.out = Path(out)
        self.out.mkdir(parents=True, exist_ok=True)
        self.path = self.out / "collide.db"
        self.backups = self.out / "backups"
        self.recovered = ""  # set when the database had to be restored or rebuilt
        self.db = self._open()
        self._migrate()
        self._daily_backup()

    # ------------------------------------------------------------------ opening, recovery, migration
    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.path, timeout=30, isolation_level=None, check_same_thread=False)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("PRAGMA synchronous=NORMAL")
        db.execute("PRAGMA busy_timeout=30000")
        return db

    def _healthy(self, db: sqlite3.Connection) -> bool:
        try:
            return db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        except sqlite3.DatabaseError:
            return False

    def _open(self) -> sqlite3.Connection:
        if self.path.exists():
            try:
                db = self._connect()
                if self._healthy(db):
                    return db
                db.close()
            except sqlite3.DatabaseError:
                pass
            # damaged: keep it for inspection, then restore the newest backup that passes its check
            aside = self.path.with_name(f"collide.damaged-{int(time.time())}.db")
            for suffix in ("", "-wal", "-shm"):
                src = Path(str(self.path) + suffix)
                if src.exists():
                    src.replace(Path(str(aside) + suffix))
            for backup in sorted(self.backups.glob("collide-*.db"), reverse=True):
                shutil.copyfile(backup, self.path)
                db = self._connect()
                if self._healthy(db):
                    self.recovered = f"The database was damaged. Restored the backup from {backup.stem[8:]}; the damaged file was kept as {aside.name}."
                    return db
                db.close()
                self.path.unlink()
            self.recovered = f"The database was damaged and no good backup existed. Started a fresh one; the damaged file was kept as {aside.name}. Your music files are untouched and will be re-checked."
        return self._connect()

    def _migrate(self) -> None:
        self.db.execute("CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT)")
        row = self.db.execute("SELECT value FROM meta WHERE key='schema'").fetchone()
        have = int(row[0]) if row else 0
        if have > len(MIGRATIONS):
            raise RuntimeError(f"This database was made by a newer COLLIDE (schema {have}). Update COLLIDE; nothing has been changed.")
        if have < len(MIGRATIONS):
            if have:  # never alter an existing database without a copy to go back to
                self.backup(f"before-schema-{have + 1}")
            for n in range(have, len(MIGRATIONS)):
                with self.tx():
                    for stmt in [s for s in MIGRATIONS[n].split(";") if s.strip()]:
                        self.db.execute(stmt)
                    self.db.execute("INSERT OR REPLACE INTO meta VALUES ('schema', ?)", (str(n + 1),))

    def backup(self, label: str = "") -> Path:
        self.backups.mkdir(parents=True, exist_ok=True)
        dest = self.backups / f"collide-{time.strftime('%Y%m%d-%H%M%S')}{'-' + label if label else ''}.db"
        target = sqlite3.connect(dest)
        try:
            self.db.backup(target)
        finally:
            target.close()
        for old in sorted(self.backups.glob("collide-*.db"), reverse=True)[BACKUPS_KEPT:]:
            old.unlink()
        return dest

    def _daily_backup(self) -> None:
        today = time.strftime("%Y%m%d")
        if self.db.execute("SELECT COUNT(*) FROM files").fetchone()[0] and not list(self.backups.glob(f"collide-{today}-*.db")):
            self.backup()

    @contextmanager
    def tx(self):
        """All-or-nothing: if anything inside fails, none of it is written."""
        self.db.execute("BEGIN IMMEDIATE")
        try:
            yield self.db
        except BaseException:
            self.db.execute("ROLLBACK")
            raise
        else:
            self.db.execute("COMMIT")

    def close(self) -> None:
        self.db.close()

    # ------------------------------------------------------------------ small helpers
    def log(self, path: str, event: str, detail: str = "") -> None:
        self.db.execute("INSERT INTO history (at, path, event, detail) VALUES (?, ?, ?, ?)", (int(time.time()), path, event, detail))

    def one(self, sql: str, args=()):
        return self.db.execute(sql, args).fetchone()

    def all(self, sql: str, args=()):
        return self.db.execute(sql, args).fetchall()

    @staticmethod
    def notes(row) -> list[str]:
        try:
            return json.loads(row["notes"])
        except Exception:
            return []
