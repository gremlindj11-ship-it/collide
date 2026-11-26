"""Intake: turn a folder of incoming audio into a verified library, without manual sorting.

Source-agnostic by design. It watches a folder; it does not know or care how files arrive there.

Every file ends in exactly one state:

    pending         waiting (still being written, or FFmpeg is missing so it cannot be checked)
    analysing       being checked right now
    verified        matched a requested track, right version, passed every quality check;
                    copied into the verified library
    quality_review  matched, but something about the audio needs a human ear
    wrong_version   matched the track, but not the version asked for
    duplicate       same bytes, or same recording, as a file already handled; nothing gained
    superseded      was verified, then a better copy of the same recording arrived
    unmatched       not one of the requested tracks
    failed          unreadable or undecodable

Rules that do not bend:
  * Only `verified` files enter the verified library. Nothing suspicious gets in unless you approve it.
  * A check that could not run to the end (no FFmpeg, decode failure) never produces `verified`.
  * Original files are never moved, changed or deleted. COLLIDE works on copies.
  * Nothing is overwritten: a better copy replaces a worse one by moving the worse COPY to Review.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import time
from dataclasses import asdict
from pathlib import Path

from . import fingerprint as fpr
from . import quality, safety
from .core import AUDIO_EXT, AudioFile, Track, loose_overlap, assess_version, file_identity, find_playlists, load_playlist, match_score, mmss, norm, read_audio
from .output import safe_name
from .quality import QUALITY_VERSION, DecodeError
from .store import Store

STATES = ("pending", "analysing", "verified", "quality_review", "wrong_version", "duplicate", "superseded", "unmatched", "failed")
NEEDS_REVIEW = ("quality_review", "wrong_version")
PARTIAL = {".part", ".partial", ".tmp", ".temp", ".crdownload", ".download", ".incomplete", ".filepart", ".!ut", ".!qb", ".aria2"}
MAX_ATTEMPTS = 4
BACKOFF = (30, 120, 600)
LABELS = {"pending": "Waiting", "analysing": "Being checked", "verified": "Verified", "quality_review": "Quality review", "wrong_version": "Wrong version",
          "duplicate": "Duplicate", "superseded": "Superseded", "unmatched": "Not on your lists", "failed": "Failed", "missing": "Missing"}


def settings(out: Path) -> dict:
    """Folders and options. Defaults keep everything inside COLLIDE's own folder."""
    try:
        cfg = json.loads((out / "config.json").read_text(encoding="utf-8"))
        if not isinstance(cfg, dict):
            cfg = {}
    except Exception:
        cfg = {}
    cfg.setdefault("incoming", str(out / "Inbox"))
    cfg.setdefault("library", str(out / "Library"))
    cfg.setdefault("review", str(out / "Review"))
    cfg.setdefault("music", [])
    cfg.setdefault("min_kbps", 320)
    cfg.setdefault("defender", "on")  # "off" skips the Microsoft Defender step (not recommended)
    cfg.setdefault("watch", False)    # the app keeps checking the Incoming folder while it is open
    return cfg


def save_settings(out: Path, cfg: dict) -> None:
    out.mkdir(parents=True, exist_ok=True)
    tmp = out / "config.tmp"
    tmp.write_text(json.dumps(cfg, indent=1), encoding="utf-8")
    os.replace(tmp, out / "config.json")


class Lock:
    """One COLLIDE worker per library. A second process sees the lock and leaves its work in the queue."""

    def __init__(self, path: Path):
        self.path, self.fh = path, None

    def acquire(self) -> bool:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.fh = open(self.path, "a+")
        try:
            if os.name == "nt":
                import msvcrt

                self.fh.seek(0)
                msvcrt.locking(self.fh.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(self.fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except OSError:
            self.fh.close()
            self.fh = None
            return False

    def release(self) -> None:
        if not self.fh:
            return
        try:
            if os.name == "nt":
                import msvcrt

                self.fh.seek(0)
                msvcrt.locking(self.fh.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(self.fh.fileno(), fcntl.LOCK_UN)
        finally:
            self.fh.close()
            self.fh = None


def sha256_of(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def rank(lossless: bool, bitrate: int) -> tuple[int, int]:
    return (1 if lossless else 0, 0 if lossless else int(bitrate or 0))


class Intake:
    def __init__(self, out: Path, extra_playlists: list[str] = (), copy: bool = True, say=print, settle: float = 3.0):
        self.out = Path(out)
        self.store = Store(self.out)
        self.cfg = settings(self.out)
        self.copy = copy
        self.say = say
        self.settle = settle
        self.extra = list(extra_playlists)
        self.library = Path(self.cfg["library"])
        self.review = Path(self.cfg["review"])
        self.incoming = Path(self.cfg["incoming"])
        if self.store.recovered:
            self.say(self.store.recovered)
        self.wanted: dict[str, Track] = {}
        self.sync_wanted()

    # ------------------------------------------------------------------ what you asked for
    def sync_wanted(self) -> None:
        """Requested tracks = every playlist, with repeats across playlists counted once."""
        self.wanted, members = {}, {}
        for path in self.playlist_files():
            name, tracks = load_playlist(path)
            for t in tracks:
                self.wanted.setdefault(t.id, t)
                if name not in members.setdefault(t.id, []):
                    members[t.id].append(name)
        self.members = members
        self.by_isrc = {t.isrc: t for t in self.wanted.values() if t.isrc}
        self.tokens: dict[str, set[str]] = {}
        for t in self.wanted.values():
            for tok in set(norm(t.title).split()):
                self.tokens.setdefault(tok, set()).add(t.id)
        with self.store.tx() as db:
            for t in self.wanted.values():
                db.execute("INSERT INTO wanted (id, isrc, artist, title, version, duration, playlists, added) VALUES (?,?,?,?,?,?,?,?) "
                           "ON CONFLICT(id) DO UPDATE SET playlists=excluded.playlists, duration=excluded.duration",
                           (t.id, t.isrc, t.artist, t.title, t.version, t.duration, json.dumps(members[t.id]), int(time.time())))

    # ------------------------------------------------------------------ the queue
    def enqueue(self, paths) -> int:
        """Add files (or every audio file under folders) to the queue. Safe to call repeatedly and
        from several processes: a path is queued once, and a file already handled and unchanged is skipped."""
        added = 0
        for raw in paths:
            p = Path(raw)
            found = [p] if p.is_file() else sorted(x for x in p.rglob("*") if x.is_file()) if p.is_dir() else []
            for f in found:
                if f.suffix.lower() not in AUDIO_EXT or any(part.startswith(".") for part in f.parts[-2:]):
                    continue
                path = str(f.resolve())
                ident = file_identity(path)
                if ident is None:
                    continue
                with self.store.tx() as db:
                    q = db.execute("SELECT state FROM queue WHERE path=?", (path,)).fetchone()
                    if q and q["state"] in ("queued", "working"):
                        continue
                    row = db.execute("SELECT size, mtime_ns, state, quality_version FROM files WHERE path=?", (path,)).fetchone()
                    if row and (row["size"], row["mtime_ns"]) == ident and row["state"] not in ("pending", "analysing") and (row["quality_version"] or 0) == QUALITY_VERSION:
                        continue
                    db.execute("INSERT INTO queue (path, state, attempts, next_try, error, added, updated) VALUES (?, 'queued', 0, 0, '', ?, ?) "
                               "ON CONFLICT(path) DO UPDATE SET state='queued', attempts=0, next_try=0, error='', updated=excluded.updated",
                               (path, int(time.time()), int(time.time())))
                    added += 1
        return added

    def scan(self) -> int:
        roots = [self.incoming] + [Path(m) for m in self.cfg.get("music", [])]
        return self.enqueue([r for r in roots if r.is_dir()])

    def stable(self, path: str) -> bool:
        """A file still being written must not be touched: its size and time must hold still."""
        if Path(path).suffix.lower() in PARTIAL or any(Path(path).with_name(Path(path).name + s).exists() for s in PARTIAL):
            return False
        a = file_identity(path)
        if a is None or a[0] == 0:
            return False
        if time.time() - a[1] / 1e9 < self.settle:
            time.sleep(min(self.settle, 1.0))
            if file_identity(path) != a or time.time() - a[1] / 1e9 < self.settle:
                return False
        try:
            with open(path, "rb") as fh:
                fh.read(1)
        except OSError:
            return False
        return True

    def run(self, limit: int | None = None) -> dict:
        """Process everything that is due. Returns counts. If another COLLIDE is already working on
        this library, returns immediately: the queue is shared, so nothing is lost."""
        lock = Lock(self.out / "collide.lock")
        if not lock.acquire():
            return {"busy": True}
        done = {"processed": 0, "waiting": 0, "busy": False}
        try:
            with self.store.tx() as db:  # crash recovery: anything left mid-flight goes back in the queue
                stuck = db.execute("UPDATE queue SET state='queued', attempts=attempts+1, updated=? WHERE state='working'", (int(time.time()),)).rowcount
                if stuck:
                    self.store.log("", "recovered", f"{stuck} files were mid-check when COLLIDE last stopped; re-queued")
            while limit is None or done["processed"] < limit:
                row = self.store.one("SELECT * FROM queue WHERE state='queued' AND next_try<=? ORDER BY id LIMIT 1", (time.time(),))
                if not row:
                    break
                path = row["path"]
                if row["attempts"] >= MAX_ATTEMPTS:
                    self._finish(path, "failed", f"gave up after {MAX_ATTEMPTS} attempts: {row['error']}")
                    self._set_file_state(path, "failed", [f"could not be processed after {MAX_ATTEMPTS} attempts: {row['error']}"])
                    continue
                if not os.path.exists(path):
                    self._finish(path, "done", "file no longer exists")
                    continue
                if not self.stable(path):
                    self.store.db.execute("UPDATE queue SET next_try=?, updated=? WHERE path=?", (time.time() + max(self.settle, 2), int(time.time()), path))
                    done["waiting"] += 1
                    continue
                self.store.db.execute("UPDATE queue SET state='working', updated=? WHERE path=?", (int(time.time()), path))
                try:
                    state = self.process(path)
                except Exception as e:  # unexpected: try again later, a few times
                    wait = BACKOFF[min(row["attempts"], len(BACKOFF) - 1)]
                    self.store.db.execute("UPDATE queue SET state='queued', attempts=attempts+1, next_try=?, error=?, updated=? WHERE path=?",
                                          (time.time() + wait, f"{type(e).__name__}: {e}"[:200], int(time.time()), path))
                    self.store.log(path, "retry", f"{type(e).__name__}: {e}"[:200])
                    continue
                if state == "pending":
                    self.store.db.execute("UPDATE queue SET state='queued', next_try=?, updated=? WHERE path=?", (time.time() + 600, int(time.time()), path))
                    done["waiting"] += 1
                else:
                    self._finish(path, "done", "")
                done["processed"] += 1
                if done["processed"] % 10 == 0:
                    self.say(f"Checked {done['processed']} files ...")
        finally:
            lock.release()
        return done

    def run_settled(self, max_wait: float = 20.0) -> dict:
        """run(), then wait briefly for files that only just arrived (dropped or saved seconds ago) instead of
        ending with them silently left for later. Was (0.7): press the button right after dropping files and
        the summary said nothing had been found."""
        total = self.run()
        end = time.time() + max_wait
        while not total.get("busy") and time.time() < end:
            soon = self.store.one("SELECT COUNT(*) FROM queue WHERE state='queued' AND attempts=0 AND next_try<=?", (time.time() + self.settle + 3,))[0]
            if not soon:
                break
            time.sleep(1.0)
            r = self.run()
            if r.get("busy"):
                break
            total["processed"] += r["processed"]
            total["waiting"] = r["waiting"]
        return total

    def _finish(self, path: str, state: str, error: str) -> None:
        self.store.db.execute("UPDATE queue SET state=?, error=?, updated=? WHERE path=?", (state, error, int(time.time()), path))

    def _set_file_state(self, path: str, state: str, notes: list[str]) -> None:
        now = int(time.time())
        self.store.db.execute("INSERT INTO files (path, state, notes, first_seen, updated) VALUES (?,?,?,?,?) ON CONFLICT(path) DO UPDATE SET state=excluded.state, notes=excluded.notes, updated=excluded.updated",
                              (path, state, json.dumps(notes), now, now))

    # ------------------------------------------------------------------ one file
    def candidates(self, af) -> list[tuple[float, Track]]:
        if af.isrc and af.isrc in self.by_isrc:
            return [(1.0, self.by_isrc[af.isrc])]
        pool: set[str] = set()
        for tok in set(af.haystack.split()):
            pool |= self.tokens.get(tok, set())
        scored = [(match_score(self.wanted[i], af), self.wanted[i]) for i in pool]
        return sorted(((s, t) for s, t in scored if s >= 0.82), key=lambda x: -x[0])

    def loose_candidates(self, af) -> list[tuple[float, Track]]:
        """For badly tagged files: a requested track of the same length (2 s) whose words mostly appear
        somewhere in the file's names. Only ever a suggestion: it goes to review, never straight in."""
        if not af.duration or af.duration < 30:
            return []
        out = []
        for t in self.wanted.values():
            if t.duration and abs(t.duration - af.duration) <= 2.0:
                share, found = loose_overlap(t, af)
                if share >= 0.6 and found >= 3:
                    out.append((round(0.5 + share * 0.3, 3), t))
        return sorted(out, key=lambda x: -x[0])[:1]

    def _outside_music(self, path: str) -> bool:
        """True for new arrivals (Incoming, dropped files); False for folders you already keep music in."""
        p = os.path.normcase(os.path.abspath(path))
        for root in self.cfg.get("music", []):
            r = os.path.normcase(os.path.abspath(root))
            if p == r or p.startswith(r.rstrip("\\/") + os.sep):
                return False
        return True

    def process(self, path: str) -> str:
        store, now = self.store, int(time.time())
        ident = file_identity(path)
        blocked = safety.inspect(path)  # before any parser touches the file
        af = AudioFile(path=path, error="blocked: " + blocked) if blocked else read_audio(Path(path))
        prior = store.one("SELECT * FROM files WHERE path=?", (path,))
        approved = set((prior["approved"] or "").split(",")) - {""} if prior else set()
        base = dict(path=path, size=ident[0], mtime_ns=ident[1], duration=af.duration, codec=af.codec, bitrate=af.bitrate, lossless=int(af.lossless),
                    artist=af.artist or af.fn_artist, title=af.title or af.fn_title, version=af.best_version, isrc=af.isrc)

        def write(state: str, notes: list[str], **more) -> str:
            data = dict(base, state=state, notes=json.dumps(notes), updated=now, **more)
            cols = list(data)
            with store.tx() as db:
                db.execute(f"INSERT INTO files ({', '.join(cols)}, first_seen) VALUES ({', '.join('?' * len(cols))}, ?) "
                           f"ON CONFLICT(path) DO UPDATE SET {', '.join(c + '=excluded.' + c for c in cols if c != 'path')}", [*data.values(), now])
                store.log(path, state, "; ".join(notes)[:300])
            return state

        if af.error:
            return write("failed", [af.error])
        sha = sha256_of(path)
        base["sha256"] = sha
        twin = store.one("SELECT path, state FROM files WHERE sha256=? AND path<>? AND state NOT IN ('failed','pending','analysing','duplicate') ORDER BY id LIMIT 1", (sha, path))
        if twin and os.path.exists(twin["path"]):
            return write("duplicate", [f"identical file (same bytes) as {twin['path']}"])
        self._note_origin(sha, path)
        if self.cfg.get("defender", "on") != "off" and self._outside_music(path):
            verdict, detail = safety.defender_check(path)
            if verdict == "threat":
                return write("failed", [detail + ". COLLIDE has not decoded or copied it. Look in Windows Security > Protection history."])
            if verdict == "unknown":
                return write("pending", [detail + ". Nothing is verified while Defender cannot confirm it; it will be tried again."])

        write("analysing", [])
        q = quality.check(af, None, int(self.cfg.get("min_kbps", 320)), deep=True)
        base.update(quality=json.dumps(asdict(q)), quality_version=QUALITY_VERSION if q.complete else 0)
        if q.failed:
            return write("failed", q.bad)
        if not q.complete:
            return write("pending", [q.incomplete + ". It stays unverified until that is fixed."])
        try:
            fp = fpr.fingerprint(path, af.duration)
        except DecodeError as e:
            return write("failed", [f"could not be decoded for fingerprinting: {e}"])
        base.update(fp=fp, fp_version=fpr.FP_VERSION)

        cands = self.candidates(af)
        loose = False
        if not cands:
            cands, loose = self.loose_candidates(af), True
        if not cands:
            return write("unmatched", ["not one of the tracks on your lists"])
        judged = [(assess_version(t, af), s, t) for s, t in cands]
        (v_ok, v_notes), score, track = max(judged, key=lambda j: (j[0][0], j[1]))
        base.update(wanted_id=track.id, score=round(score, 3))
        notes = list(v_notes)
        if loose:
            v_ok = False
            notes = [f"possible match only: the tags do not line up (file says '{af.artist or af.fn_artist} - {af.title or af.fn_title}"
                     f"{' (' + af.best_version + ')' if af.best_version else ''}'), but the length is the same ({mmss(af.duration)}) and most of the words appear. Listen before approving."]
        if not v_ok and "version" not in approved:
            return self._to_review("wrong_version", notes, write, path)
        if loose:
            notes = ["matched by you: tags did not line up, accepted on your say-so"]
        problems = q.bad + q.problems
        if problems and "quality" not in approved:
            return self._to_review("quality_review", notes + problems, write, path)
        if problems:
            notes.append("you approved it despite: " + "; ".join(problems))
        notes += [n for n in getattr(q, "notes", []) if n not in notes]

        current = store.one("SELECT * FROM files WHERE wanted_id=? AND state='verified' AND path<>?", (track.id, path))
        if current is not None:
            rel = fpr.relation(fp, af.duration, current["fp"] or b"", current["duration"] or 0.0)
            better = rank(af.lossless, af.bitrate) > rank(bool(current["lossless"]), current["bitrate"])
            if rel == "same recording" and not better:
                return write("duplicate", notes + [f"same recording as the verified copy ({Path(current['path']).name}); not better quality"], recording_id=current["recording_id"])
            if rel != "same recording" and "replace" not in approved:
                d = fpr.distance(fp, current["fp"] or b"")
                return self._to_review("quality_review", notes + [f"a different-sounding file is already verified for this track ({Path(current['path']).name}); "
                                                                   f"listen to both and approve this one to replace it (fingerprint distance {d:.2f})"], write, path)
            self._supersede(current, f"replaced by a better copy: {Path(path).name}")
            base["recording_id"] = current["recording_id"]
        if not base.get("recording_id"):
            base["recording_id"] = store.db.execute("INSERT INTO recordings (wanted_id, created) VALUES (?, ?)", (track.id, now)).lastrowid
        if file_identity(path) != ident:
            return write("pending", ["the file changed while it was being checked; it will be checked again from the start"])
        dest = self._copy_to_library(path, track) if self.copy else ""
        return write("verified", notes, library_path=dest, review_path="")

    def _to_review(self, state: str, notes: list[str], write, path: str) -> str:
        review_path = ""
        if self.copy:
            folder = self.review / LABELS[state]
            folder.mkdir(parents=True, exist_ok=True)
            dest = self._free_name(folder / Path(path).name)
            shutil.copy2(path, dest)
            review_path = str(dest)
        return write(state, notes, review_path=review_path)

    @staticmethod
    def _free_name(dest: Path) -> Path:
        n, candidate = 2, dest
        while candidate.exists():
            candidate = dest.with_name(f"{dest.stem} ({n}){dest.suffix}")
            n += 1
        return candidate

    def _supersede(self, row, why: str) -> None:
        """The older COPY in the verified library moves to Review/Superseded. The original file is not touched."""
        moved = ""
        lib = row["library_path"]
        if lib and os.path.isfile(lib):
            folder = self.review / "Superseded"
            folder.mkdir(parents=True, exist_ok=True)
            target = self._free_name(folder / Path(lib).name)
            shutil.move(lib, target)
            moved = str(target)
        with self.store.tx() as db:
            db.execute("UPDATE files SET state='superseded', library_path='', review_path=?, notes=?, updated=? WHERE id=?",
                       (moved, json.dumps(Store.notes(row) + [why]), int(time.time()), row["id"]))
            self.store.log(row["path"], "superseded", why)

    def _copy_to_library(self, path: str, track: Track) -> str:
        """Copy into the verified library under a name no other track can share."""
        self.library.mkdir(parents=True, exist_ok=True)
        ext = Path(path).suffix.lower()
        dest = self.library / (safe_name(track.display) + ext)
        owner = self.store.one("SELECT wanted_id, path FROM files WHERE LOWER(library_path)=LOWER(?)", (str(dest),))
        if (owner and (owner["wanted_id"] != track.id or owner["path"] != path)) or (owner is None and dest.exists()):
            tag = hashlib.sha1(track.id.encode()).hexdigest()[:6]
            dest = self._free_name(self.library / f"{safe_name(track.display, 130)} [{tag}]{ext}")
        part = dest.with_name(dest.name + ".part")
        shutil.copy2(path, part)
        if os.path.getsize(part) != os.path.getsize(path):
            part.unlink()
            raise OSError("the copy into the library came out a different size")
        os.replace(part, dest)
        return str(dest)

    def playlist_files(self) -> list[Path]:
        files = (find_playlists(self.extra) if self.extra else []) + sorted((self.out / "imports" / "playlists").glob("*.csv"))
        return list(dict.fromkeys(p.resolve() for p in files))

    def copy_pending(self) -> int:
        """Copy any verified file that is not in the verified library yet (e.g. after a 'check')."""
        if not self.copy:
            return 0
        n = 0
        for r in self.store.all("SELECT * FROM files WHERE state='verified'"):
            if r["library_path"] and os.path.isfile(r["library_path"]):
                continue
            track = self.wanted.get(r["wanted_id"])
            if track is None or not os.path.isfile(r["path"]) or file_identity(r["path"]) != (r["size"], r["mtime_ns"]):
                continue  # the original changed or went away since it was checked: it must be checked again, not copied on trust
            dest = self._copy_to_library(r["path"], track)
            self.store.db.execute("UPDATE files SET library_path=?, updated=? WHERE id=?", (dest, int(time.time()), r["id"]))
            n += 1
        return n

    # ------------------------------------------------------------------ your decisions
    def review_items(self) -> list[dict]:
        rows = self.store.all("SELECT * FROM files WHERE state IN ('quality_review','wrong_version') AND approved NOT LIKE '%dismissed%' ORDER BY state, updated DESC")
        out = []
        for r in rows:
            t = self.wanted.get(r["wanted_id"])
            fix = "version" if r["state"] == "wrong_version" else ("replace" if any("already verified" in n for n in Store.notes(r)) else "quality")
            out.append({"id": r["id"], "state": r["state"], "label": LABELS[r["state"]], "file": r["path"], "name": Path(r["path"]).name,
                        "track": t.display if t else "", "why": Store.notes(r), "approve": fix,
                        "quality": f"{(r['codec'] or '').upper()}{'' if r['lossless'] else ' ' + str(r['bitrate'])}", "length": mmss(r["duration"] or 0)})
        return out

    def decide(self, file_id: int, approve: bool) -> str:
        r = self.store.one("SELECT * FROM files WHERE id=?", (int(file_id),))
        if r is None or r["state"] not in NEEDS_REVIEW:
            return "That file is not waiting for review."
        kinds = set((r["approved"] or "").split(",")) - {""}
        if not approve:
            kinds.add("dismissed")
            self.store.db.execute("UPDATE files SET approved=? WHERE id=?", (",".join(sorted(kinds)), r["id"]))
            self.store.log(r["path"], "dismissed", "kept out of the library by you")
            return "Kept out. The file itself is untouched."
        kinds |= {"version"} if r["state"] == "wrong_version" else {"quality", "replace"}
        with self.store.tx() as db:
            db.execute("UPDATE files SET approved=?, state='pending', quality_version=0 WHERE id=?", (",".join(sorted(kinds)), r["id"]))
            db.execute("INSERT INTO queue (path, state, attempts, next_try, error, added, updated) VALUES (?, 'queued', 0, 0, '', ?, ?) "
                       "ON CONFLICT(path) DO UPDATE SET state='queued', attempts=0, next_try=0, error=''", (r["path"], int(time.time()), int(time.time())))
            self.store.log(r["path"], "approved", "approved by you: " + ", ".join(sorted(kinds)))
        if r["review_path"] and os.path.isfile(r["review_path"]):
            os.remove(r["review_path"])  # our review COPY only; the original stays where it is
        return "Approved. It will be checked in and copied to the verified library."

    def decide_many(self, file_ids, approve: bool) -> str:
        results = [self.decide(i, approve) for i in file_ids]
        done = sum(1 for r in results if not r.startswith("That file"))
        return f"{done} {'approved' if approve else 'kept out'}." + ("" if done == len(results) else f" {len(results) - done} were no longer waiting.")

    # ------------------------------------------------------------------ where each file came from
    def _note_origin(self, sha: str, path: str) -> None:
        """Record, once, where a new file came from if Windows knows (the browser's download mark)."""
        try:
            if self.store.one("SELECT 1 FROM provenance WHERE sha256=?", (sha,)):
                return
            host = safety.zone_origin(path)
            self.store.db.execute("INSERT OR IGNORE INTO provenance (sha256, source, origin, licence, note, set_by, updated) VALUES (?, 'unknown', ?, '', '', 'auto', ?)",
                                  (sha, host, int(time.time())))
        except Exception:
            pass  # provenance is a record, never a reason to fail a file

    def set_source(self, file_id: int, source: str, note: str = "", licence: str = "") -> str:
        if source not in safety.SOURCES:
            return "Unknown source. Use one of: " + ", ".join(safety.SOURCES)
        r = self.store.one("SELECT sha256, path FROM files WHERE id=?", (int(file_id),))
        if r is None or not r["sha256"]:
            return "No such file."
        with self.store.tx() as db:
            db.execute("INSERT INTO provenance (sha256, source, origin, licence, note, set_by, updated) VALUES (?, ?, '', ?, ?, 'you', ?) "
                       "ON CONFLICT(sha256) DO UPDATE SET source=excluded.source, licence=excluded.licence, note=excluded.note, set_by='you', updated=excluded.updated",
                       (r["sha256"], source, licence[:200], note[:500], int(time.time())))
            self.store.log(r["path"], "source", f"{source} {note}"[:300])
        return "Recorded."

    def sources(self) -> list[dict]:
        """Every verified file with where it came from."""
        rows = self.store.all("SELECT f.id, f.path, f.wanted_id, f.codec, f.bitrate, f.lossless, p.source, p.origin, p.licence, p.note FROM files f "
                              "LEFT JOIN provenance p ON p.sha256=f.sha256 WHERE f.state='verified' ORDER BY f.path")
        out = []
        for r in rows:
            t = self.wanted.get(r["wanted_id"])
            out.append({"id": r["id"], "name": Path(r["path"]).name, "track": t.display if t else "", "source": r["source"] or "unknown",
                        "origin": r["origin"] or "", "licence": r["licence"] or "", "note": r["note"] or ""})
        return out

    def missing_rows(self) -> list[dict]:
        """What is still missing, with places it can be bought. COLLIDE opens no network connections itself."""
        from urllib.parse import quote_plus
        out = []
        for t in self.missing():
            s = quote_plus(f"{t.artists[0] if t.artists else ''} {t.title}".strip())
            out.append({"artist": t.artist, "title": t.title, "version": t.version or "Original", "length": mmss(t.duration), "label": t.label, "isrc": t.isrc,
                        "album": t.album, "playlists": self.members.get(t.id, []),
                        "links": {"Bandcamp": f"https://bandcamp.com/search?q={s}&item_type=t", "SoundCloud": f"https://soundcloud.com/search/sounds?q={s}",
                                  "Beatport": f"https://www.beatport.com/search?q={s}",
                                  "Juno": f"https://www.junodownload.com/search/?q%5Ball%5D%5B%5D={s}"}})
        out.sort(key=lambda r: -len(r["playlists"]))  # what several playlists want comes first
        return out

    def buy_plan(self) -> dict:
        """Cheapest sensible way through the missing list, worked out from what the playlists already say:
        releases that hold several missing tracks (one purchase, often cheaper than the tracks singly) and labels
        with several (label pages on Bandcamp often have discographies and name-your-price releases).
        COLLIDE cannot see prices: Bandcamp turns away automated lookups, so the page itself is where you learn
        whether something is free, name-your-price or paid."""
        from urllib.parse import quote_plus

        releases: dict[tuple[str, str], list[Track]] = {}
        labels: dict[str, list[Track]] = {}
        for t in self.missing():
            if t.album:
                releases.setdefault((t.album, t.artists[0] if t.artists else ""), []).append(t)
            if t.label:
                labels.setdefault(t.label, []).append(t)
        rel = [{"release": a, "artist": ar, "tracks": [t.title for t in ts],
                "link": f"https://bandcamp.com/search?q={quote_plus((ar + ' ' + a).strip())}&item_type=a"}
               for (a, ar), ts in releases.items() if len(ts) >= 2]
        lab = [{"label": l, "count": len(ts), "tracks": [t.display for t in ts][:8], "link": f"https://bandcamp.com/search?q={quote_plus(l)}&item_type=b"}
               for l, ts in labels.items() if len(ts) >= 3]
        return {"releases": sorted(rel, key=lambda r: -len(r["tracks"])), "labels": sorted(lab, key=lambda r: -r["count"])}

    def overlap(self) -> dict:
        """Tracks that sit on more than one playlist, and how many each pair of playlists shares."""
        shared = {i: m for i, m in self.members.items() if len(m) > 1}
        pairs: dict[str, int] = {}
        for m in shared.values():
            for a in range(len(m)):
                for b in range(a + 1, len(m)):
                    k = " + ".join(sorted((m[a], m[b])))
                    pairs[k] = pairs.get(k, 0) + 1
        return {"pairs": pairs, "tracks": [{"track": self.wanted[i].display, "playlists": m} for i, m in shared.items()]}

    # ------------------------------------------------------------------ where things stand
    def progress(self) -> dict:
        best: dict[str, str] = {}
        order = {"verified": 4, "quality_review": 3, "wrong_version": 3, "pending": 2, "analysing": 2}
        for r in self.store.all("SELECT wanted_id, state, approved FROM files WHERE wanted_id IS NOT NULL"):
            if r["wanted_id"] in self.wanted and r["state"] in order and "dismissed" not in (r["approved"] or ""):
                if order[r["state"]] > order.get(best.get(r["wanted_id"], ""), 0):
                    best[r["wanted_id"]] = r["state"]
        counts = lambda *s: sum(1 for v in best.values() if v in s)
        files = {r["state"]: r["n"] for r in self.store.all("SELECT state, COUNT(*) AS n FROM files GROUP BY state")}
        queue = {r["state"]: r["n"] for r in self.store.all("SELECT state, COUNT(*) AS n FROM queue GROUP BY state")}
        return {
            "requested": len(self.wanted), "verified": counts("verified"), "review": counts("quality_review", "wrong_version"),
            "waiting": counts("pending", "analysing"), "missing": len(self.wanted) - len(best),
            "files": {s: files.get(s, 0) for s in STATES}, "queued": queue.get("queued", 0) + queue.get("working", 0), "queue_failed": queue.get("failed", 0),
            "ffmpeg": bool(quality.ffmpeg()),
        }

    def missing(self) -> list[Track]:
        have = {r["wanted_id"] for r in self.store.all("SELECT DISTINCT wanted_id FROM files WHERE state IN ('verified','quality_review','wrong_version','pending','analysing') AND approved NOT LIKE '%dismissed%'")}
        return [t for t in self.wanted.values() if t.id not in have]

    def verified_files(self) -> dict[str, dict]:
        """wanted id -> {file, original, quality, notes} for everything verified."""
        out = {}
        for r in self.store.all("SELECT * FROM files WHERE state='verified'"):
            path = r["library_path"] if r["library_path"] and os.path.isfile(r["library_path"]) else r["path"]
            if os.path.isfile(path):
                out[r["wanted_id"]] = {"file": path, "original": r["path"], "codec": r["codec"], "notes": Store.notes(r)}
        return out

    def statuses(self) -> dict[str, tuple[str, str]]:
        """wanted id -> (label, what to do), best file first."""
        order = ["verified", "quality_review", "wrong_version", "pending", "analysing"]
        out: dict[str, tuple[str, str]] = {}
        for state in order:
            for r in self.store.all("SELECT wanted_id, notes FROM files WHERE state=? AND wanted_id IS NOT NULL AND approved NOT LIKE '%dismissed%'", (state,)):
                out.setdefault(r["wanted_id"], (LABELS[state], "; ".join(Store.notes(r))))
        return out

    def write_reports(self) -> Path:
        """Review and missing lists as CSV and one HTML page, in the Review folder."""
        import csv
        import html
        from urllib.parse import quote_plus

        self.review.mkdir(parents=True, exist_ok=True)
        p, e = self.progress(), html.escape
        items = self.review_items()
        others = self.store.all("SELECT * FROM files WHERE state IN ('unmatched','failed','pending','duplicate','superseded') ORDER BY state, path")
        missing = self.missing()
        blocked = safety.blocked_in(self.incoming)
        with open(self.review / "review.csv", "w", newline="", encoding="utf-8-sig") as fh:
            w = csv.writer(fh)
            safe = lambda row: [safety.csv_safe(c) for c in row]
            w.writerow(["State", "File", "Requested track", "Why", "Quality", "Length"])
            for i in items:
                w.writerow(safe([i["label"], i["file"], i["track"], "; ".join(i["why"]), i["quality"], i["length"]]))
            for r in others:
                w.writerow(safe([LABELS[r["state"]], r["path"], "", "; ".join(Store.notes(r)), "", mmss(r["duration"] or 0)]))
            for bpath, why in blocked:
                w.writerow(safe(["Blocked", bpath, "", why, "", ""]))
        with open(self.review / "missing.csv", "w", newline="", encoding="utf-8-sig") as fh:
            w = csv.writer(fh)
            w.writerow(["Artist(s)", "Title", "Version", "Length", "Label", "Beatport search", "Bandcamp search"])
            for t in missing:
                s = quote_plus(f"{t.artists[0] if t.artists else ''} {t.title}".strip())
                w.writerow([safety.csv_safe(c) for c in (t.artist, t.title, t.version or "Original", mmss(t.duration), t.label)] + [f"https://www.beatport.com/search?q={s}", f"https://bandcamp.com/search?q={s}"])
        rows = "".join(f"<tr><td>{e(i['label'])}</td><td>{e(i['name'])}<br><small>{e(i['track'])}</small></td><td>{e('; '.join(i['why']))}</td><td>{e(i['quality'])}</td></tr>" for i in items)
        rows += "".join(f"<tr><td>Blocked</td><td>{e(Path(b).name)}</td><td>{e(why)}. Not opened; still in your Incoming folder.</td><td></td></tr>" for b, why in blocked)
        rest = "".join(f"<tr><td>{e(LABELS[r['state']])}</td><td>{e(Path(r['path']).name)}</td><td>{e('; '.join(Store.notes(r)))}</td><td></td></tr>" for r in others)
        page = ("<!doctype html><meta charset=utf-8><title>COLLIDE review</title><style>body{font:14px/1.45 system-ui,sans-serif;max-width:1100px;margin:2rem auto;padding:0 1rem}"
                "td,th{border-bottom:1px solid #ddd;padding:.35rem .5rem;text-align:left;vertical-align:top}table{border-collapse:collapse;width:100%}small{color:#666}"
                ".k{display:inline-block;border:1px solid #ccc;border-radius:8px;padding:.5rem 1rem;margin:0 .5rem .5rem 0}.k b{display:block;font-size:1.5rem}</style>"
                f"<h1>COLLIDE review</h1><div><span class=k><b>{p['verified']}</b>of {p['requested']} verified</span><span class=k><b>{p['review']}</b>awaiting your review</span>"
                f"<span class=k><b>{p['waiting']}</b>waiting</span><span class=k><b>{p['missing']}</b>missing</span></div>"
                "<p>Approve or keep out review items in COLLIDE (Prepare), or with <code>python -m collide review</code>. Nothing here has been deleted; originals are where you left them.</p>"
                f"<h2>Needs your decision ({len(items) + len(blocked)})</h2><table><tr><th>State</th><th>File</th><th>Why</th><th>Quality</th></tr>{rows}</table>"
                f"<h2>Everything else ({len(others)})</h2><table><tr><th>State</th><th>File</th><th>Why</th><th></th></tr>{rest}</table>"
                f"<p>{len(missing)} requested tracks have no file yet: see missing.csv.</p>")
        (self.review / "review.html").write_text(page, encoding="utf-8")
        return self.review / "review.html"

    def close(self) -> None:
        self.store.close()
