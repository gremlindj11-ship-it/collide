"""Read-only link to Rekordbox 6/7.

IN:  COLLIDE never opens Rekordbox's live database. It copies master.db (with its -wal/-shm journals if present)
     into its own folder, proves the copy is whole, and only then promotes it to "the snapshot". If a copy is
     torn (Rekordbox was writing) or will not open, the last good snapshot stays in use and the status says so.
OUT: playlists only, as .m3u8 files of the paths Rekordbox already has (no metadata in them, so nothing of yours
     can be overwritten), in one stable folder. COLLIDE never writes to Rekordbox's database.

Reading needs the optional package `pyrekordbox` (unofficial; tested by its authors up to Rekordbox 7.0.9 and by
COLLIDE on one 7.2.18 library). Without it, or if a Rekordbox update breaks it, COLLIDE falls back to the XML export.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import time
from pathlib import Path

DB_FILES = ("master.db", "master.db-wal", "master.db-shm")
NOT_MUSIC = ("/sampler/", "/pioneerdj/demo tracks/")


def app_dir() -> Path:
    return Path(os.environ.get("APPDATA", str(Path.home() / "AppData" / "Roaming"))) / "Pioneer"


def install(pioneer: Path | None = None) -> dict:
    """What is installed, from Rekordbox's own settings file. Reads only."""
    pioneer = pioneer or app_dir()
    info = {"found": False, "db_dir": "", "version": "", "xml_tree_shown": None}
    settings = pioneer / "rekordbox6" / "rekordbox3.settings"
    db_dir = pioneer / "rekordbox"
    try:
        text = settings.read_text(encoding="utf-8", errors="replace")
        val = lambda name: (re.search(rf'name="{name}" val="([^"]*)"', text) or [None, ""])[1]
        if val("masterDbDirectory") and (Path(val("masterDbDirectory")) / "master.db").is_file():
            db_dir = Path(val("masterDbDirectory"))
        v = val("LaunchedVersion")
        if v.isdigit() and len(v) >= 5:
            info["version"] = f"{int(v[:-4])}.{int(v[-4:-2])}.{int(v[-2:])}"
        info["xml_tree_shown"] = val("showRbXml") == "1"
    except OSError:
        pass
    if (db_dir / "master.db").is_file():
        info.update(found=True, db_dir=str(db_dir))
    return info


def running() -> bool | None:
    """Is Rekordbox open? None when it cannot be told (not Windows)."""
    if os.name != "nt":
        return None
    try:
        out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq rekordbox.exe", "/NH"], capture_output=True, text=True, timeout=15).stdout
        return "rekordbox.exe" in out.lower()
    except Exception:
        return None


def _is_local(path: str) -> bool:
    """A file on a drive. Rekordbox also lists streaming tracks (spotify:, tidal:, soundcloud: ...) which have no file."""
    return bool(re.match(r"^[A-Za-z]:[\\/]|^/|^\\\\", path or ""))


def _signature(src: Path) -> tuple:
    sig = []
    for name in DB_FILES:
        p = src / name
        try:
            st = p.stat()
            sig.append((name, st.st_size, st.st_mtime_ns))
        except OSError:
            sig.append((name, -1, 0))
    return tuple(sig)


def _open(db_file: Path):
    import logging
    import warnings

    import pyrekordbox  # optional dependency

    logging.getLogger("pyrekordbox").setLevel(logging.ERROR)
    cls = getattr(pyrekordbox, "MasterDatabase", None) or pyrekordbox.Rekordbox6Database  # renamed in pyrekordbox 0.5
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return cls(path=str(db_file))


def _close(db) -> None:
    """Close AND release the file. On Windows a file that is still held open cannot be renamed or deleted,
    which is what broke the first snapshot on the real laptop (Access is denied)."""
    for step in (lambda: db.close(), lambda: db.engine.dispose()):
        try:
            step()
        except Exception:
            pass
    import gc

    gc.collect()


def _retry(fn, tries: int = 6):
    """Windows: antivirus or the search indexer can hold a just-written file for a moment."""
    for i in range(tries):
        try:
            return fn()
        except PermissionError:
            if i == tries - 1:
                raise
            time.sleep(0.5 * (i + 1))


def _validate(db_file: Path) -> dict:
    """Open the COPY and read every table COLLIDE uses, end to end. Raises if anything is wrong."""
    db = _open(db_file)
    try:
        with db.engine.connect() as con:
            verdict = con.exec_driver_sql("PRAGMA quick_check").scalar()
        if verdict != "ok":
            raise ValueError(f"database check said: {str(verdict)[:80]}")
        counts = {"tracks": db.get_content().count(), "cues": db.get_cue().count(), "playlists": db.get_playlist().count(),
                  "playlist_entries": db.get_playlist_songs().count(), "histories": db.get_history().count(), "history_entries": db.get_history_songs().count()}
    finally:
        _close(db)
    return counts


def snapshot(src_dir, dest_dir, tries: int = 4, validate=_validate) -> dict:
    """Copy Rekordbox's database into dest_dir/good, safely. Returns the status dict (also saved as status.json).

    - the three files are copied together and their sizes/times compared before and after: if Rekordbox wrote
      in between, the copy is thrown away and tried again;
    - the copy is then opened and read through; a copy that fails is thrown away;
    - only a proven copy replaces dest_dir/good (the one before it is kept as dest_dir/previous);
    - on any failure the last good snapshot is left exactly as it was.
    """
    src, dest = Path(src_dir), Path(dest_dir)
    dest.mkdir(parents=True, exist_ok=True)
    for old in dest.glob("incoming-*"):  # debris from an attempt that could not clean up after itself
        shutil.rmtree(old, ignore_errors=True)
    last = read_status(dest)
    if not (src / "master.db").is_file():
        return _save(dest, dict(last, ok=False, error="Rekordbox's database was not found", checked=int(time.time())))
    sig = _signature(src)
    if last.get("ok") and last.get("signature") == [list(s) for s in sig] and (dest / "good" / "master.db").is_file():
        return _save(dest, dict(last, checked=int(time.time()), changed=False, error=""))
    error = ""
    for attempt in range(tries):
        tmp = dest / f"incoming-{os.getpid()}-{attempt}"
        shutil.rmtree(tmp, ignore_errors=True)
        tmp.mkdir()
        try:
            before = _signature(src)
            for name in DB_FILES:
                if (src / name).is_file():
                    shutil.copyfile(src / name, tmp / name)
            if _signature(src) != before:
                error = "Rekordbox was writing to its database during the copy"
                raise RuntimeError(error)
            counts = validate(tmp / "master.db")
            digest = hashlib.sha256((tmp / "master.db").read_bytes()).hexdigest()
            for junk in ("master.db-wal", "master.db-shm"):  # folded in by the read above, or stale
                pass
            good, prev = dest / "good", dest / "previous"
            if good.is_dir():
                if prev.exists():
                    _retry(lambda: shutil.rmtree(prev))
                _retry(lambda: os.replace(good, prev))
            _retry(lambda: os.replace(tmp, good))
            return _save(dest, {"ok": True, "error": "", "taken": int(time.time()), "checked": int(time.time()), "changed": True,
                                "db_modified": int(before[0][2] / 1e9), "signature": [list(s) for s in before], "sha256": digest, "counts": counts,
                                "while_open": bool(running())})
        except ImportError:
            shutil.rmtree(tmp, ignore_errors=True)
            return _save(dest, dict(last, ok=False, checked=int(time.time()), error="The Rekordbox reader (pyrekordbox) is not installed, so COLLIDE is using your XML export instead."))
        except Exception as e:
            error = error or f"the copy could not be read ({type(e).__name__}: {str(e)[:120]})"
            shutil.rmtree(tmp, ignore_errors=True)
            time.sleep(0.6 * (attempt + 1))
    kept = " Still using the snapshot from " + time.strftime("%d %b %H:%M", time.localtime(last["taken"])) + "." if last.get("taken") and (dest / "good" / "master.db").is_file() else ""
    return _save(dest, dict(last, ok=bool(kept), stale=True, checked=int(time.time()), error=f"Could not take a clean snapshot: {error}.{kept}"))


def _save(dest: Path, status: dict) -> dict:
    tmp = dest / "status.tmp"
    tmp.write_text(json.dumps(status, indent=1), encoding="utf-8")
    os.replace(tmp, dest / "status.json")
    return status


def read_status(dest) -> dict:
    try:
        s = json.loads((Path(dest) / "status.json").read_text(encoding="utf-8"))
        return s if isinstance(s, dict) else {}
    except Exception:
        return {}


def load(dest_dir) -> dict | None:
    """Everything COLLIDE uses from the last good snapshot, as plain data. None if there is no snapshot."""
    db_file = Path(dest_dir) / "good" / "master.db"
    if not db_file.is_file():
        return None
    try:
        db = _open(db_file)
    except Exception:
        return None
    try:
        cues: dict[str, list] = {}
        for q in db.get_cue():
            cues.setdefault(str(q.ContentID), []).append({"kind": q.Kind, "ms": q.InMsec, "name": q.Comment or ""})
        tracks = []
        for c in db.get_content():
            path = c.FolderPath or ""
            tracks.append({"id": str(c.ID), "title": c.Title or "", "artist": c.ArtistName or "", "album": c.AlbumName or "", "genre": c.GenreName or "",
                           "label": c.LabelName or "", "path": path, "anlz": c.AnalysisDataPath or "", "bpm": (c.BPM or 0) / 100, "key": c.KeyName or "", "rating": c.Rating or 0,
                           "comment": c.Commnt or "", "seconds": c.Length or 0, "plays": int(c.DJPlayCount or 0), "added": str(c.created_at or "")[:10],
                           "cues": len(cues.get(str(c.ID), [])), "hot_cues": sum(1 for q in cues.get(str(c.ID), []) if q["kind"]),
                           "music": _is_local(path) and not any(x in path.lower() for x in NOT_MUSIC), "streaming": bool(path) and not _is_local(path),
                           "exists": _is_local(path) and os.path.isfile(path)})
        playlists = [{"id": str(p.ID), "name": p.Name or "", "folder": p.Attribute == 1, "smart": p.Attribute == 4, "parent": str(p.ParentID or ""),
                      "tracks": [str(s.ContentID) for s in sorted(p.Songs, key=lambda s: s.TrackNo or 0)]} for p in db.get_playlist()]
        histories = [{"name": h.Name or "", "tracks": [str(s.ContentID) for s in sorted(h.Songs, key=lambda s: s.TrackNo or 0)]}
                     for h in db.get_history() if h.Attribute != 1]
    finally:
        _close(db)
    return {"tracks": tracks, "playlists": playlists, "histories": [h for h in histories if h["tracks"]]}


def played_together(histories: list[dict]) -> dict:
    """Back-to-back pairs from your play histories. Honest about size: a handful of sessions shows what you HAVE done,
    not what you prefer, so this is used as a reminder beside a suggestion and never to rank or hide anything."""
    pairs: dict[tuple[str, str], int] = {}
    for h in histories:
        t = [x for i, x in enumerate(h["tracks"]) if i == 0 or x != h["tracks"][i - 1]]
        for a, b in zip(t, t[1:]):
            pairs[(a, b)] = pairs.get((a, b), 0) + 1
    return {"sessions": len(histories), "transitions": sum(pairs.values()), "repeated": sum(1 for n in pairs.values() if n > 1), "pairs": pairs}


def health(data: dict) -> dict:
    """Missing files, files referenced from fragile places, and the same file referenced twice."""
    music = [t for t in data["tracks"] if t["music"]]
    folders: dict[str, int] = {}
    seen: dict[str, int] = {}
    for t in music:
        folders[os.path.dirname(t["path"])] = folders.get(os.path.dirname(t["path"]), 0) + 1
        seen[t["path"].lower()] = seen.get(t["path"].lower(), 0) + 1
    return {"music": len(music), "missing": [{"title": t["title"], "artist": t["artist"], "path": t["path"]} for t in music if not t["exists"]],
            "folders": sorted(folders.items(), key=lambda x: -x[1]), "same_file_twice": sum(1 for n in seen.values() if n > 1),
            "with_cues": sum(1 for t in music if t["cues"]), "rated": sum(1 for t in music if t["rating"])}


def link_folder(out: Path) -> Path:
    """The one stable place Rekordbox is pointed at. Beside COLLIDE's data, never inside the program folder."""
    return Path(out).parent / "Rekordbox link"


def write_m3u8(folder: Path, name: str, paths: list[str]) -> Path:
    """A playlist Rekordbox imports with File > Import > Import Playlist. Paths only: it carries no cues, grids,
    ratings or tags, so importing it cannot change any of them."""
    from .output import safe_name

    folder.mkdir(parents=True, exist_ok=True)
    dest = folder / f"{safe_name(name)}.m3u8"
    lines = ["#EXTM3U"] + [p.replace("/", "\\") if re.match(r"^[A-Za-z]:", p) else p for p in paths]
    tmp = dest.with_name(dest.name + ".part")
    tmp.write_text("\r\n".join(lines) + "\r\n", encoding="utf-8")
    os.replace(tmp, dest)
    return dest
