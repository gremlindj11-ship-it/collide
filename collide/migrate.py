"""Moving tracks out of a fragile folder (for example a downloads folder) WITHOUT losing anything in Rekordbox.

Why it is safe: Rekordbox keeps cues, beatgrid, rating, tags, play count and analysis against its own track ID,
not against the file path. Relocating changes only the path. COLLIDE never edits Rekordbox's database; the
path change is made by Rekordbox's own Relocate / Auto Relocate.

  1. plan    - list every Rekordbox track whose file is in the source folder, where its copy will go, and why
  2. copy    - COPY (never move) each file into the destination, verify SHA-256, never overwrite anything
  3. (you)   - in Rekordbox: back up, make the old files unreachable (rename the old folder), File > Display All
               Missing Files > select all > Auto Relocate. Rekordbox finds them in Music by file name.
  4. verify  - COLLIDE re-reads Rekordbox and checks every track now points at its copy, with the same cues and rating
  Rollback at any step: rename the folder back (before or after relocating, the old paths work again once
  Relocate is pointed back, or restore Rekordbox's backup). COLLIDE deletes nothing; the originals stay until you remove them.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import time
from pathlib import Path

from . import rblink

DEFAULT_SRC = str(Path.home() / "Downloads")
DEFAULT_DEST = str(Path.home() / "Music" / "rekordbox" / "Moved in")


def _sha(p) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as fh:
        for b in iter(lambda: fh.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def _norm(p: str) -> str:
    return os.path.normcase(os.path.normpath(p.replace("/", os.sep)))


def plan(out: Path, src: str = DEFAULT_SRC, dest: str = DEFAULT_DEST) -> dict:
    data = rblink.load(Path(out) / "rekordbox")
    if not data:
        return {"error": "No Rekordbox snapshot yet. Open COLLIDE once with Rekordbox installed."}
    s = _norm(src)
    rows, names = [], {}
    for t in data["tracks"]:
        if not t["music"] or not _norm(t["path"]).startswith(s + os.sep):
            continue
        name = os.path.basename(t["path"].replace("/", os.sep))
        names[name.lower()] = names.get(name.lower(), 0) + 1
        rows.append({"id": t["id"], "title": t["title"], "artist": t["artist"], "cues": t["cues"], "rating": t["rating"],
                     "from": t["path"].replace("/", os.sep), "to": str(Path(dest) / name), "exists": t["exists"]})
    for r in rows:
        r["auto_relocate_ok"] = names[os.path.basename(r["from"]).lower()] == 1  # Auto Relocate matches by file name
    p = {"made": int(time.time()), "src": src, "dest": dest, "tracks": rows,
         "missing_already": sum(1 for r in rows if not r["exists"]), "same_name_twice": sum(1 for r in rows if not r["auto_relocate_ok"])}
    _write(out, "migration-plan.json", p)
    return p


def copy(out: Path) -> dict:
    p = _read(out, "migration-plan.json")
    done = []
    for r in p.get("tracks", []):
        src, dst = Path(r["from"]), Path(r["to"])
        if not src.is_file():
            done.append(dict(r, result="source not found; skipped"))
            continue
        want = _sha(src)
        if dst.exists():
            done.append(dict(r, result="already copied" if _sha(dst) == want else "a DIFFERENT file already has this name; skipped, nothing overwritten", sha=want))
            continue
        dst.parent.mkdir(parents=True, exist_ok=True)
        part = dst.with_name(dst.name + ".part")
        shutil.copy2(src, part)
        if _sha(part) != want:
            part.unlink()
            done.append(dict(r, result="copy did not match the original; removed the partial copy"))
            continue
        os.replace(part, dst)
        done.append(dict(r, result="copied and verified", sha=want))
    rep = {"copied": int(time.time()), "tracks": done, "ok": sum(1 for d in done if d["result"] in ("copied and verified", "already copied"))}
    _write(out, "migration-copy.json", rep)
    return rep


def verify(out: Path) -> dict:
    """After Rekordbox has relocated: every planned track must point at its copy, which must exist, with cues and rating unchanged."""
    p = _read(out, "migration-plan.json")
    data = rblink.load(Path(out) / "rekordbox")
    by_id = {t["id"]: t for t in (data or {}).get("tracks", [])}
    res = []
    for r in p.get("tracks", []):
        t = by_id.get(r["id"])
        if t is None:
            res.append(dict(r, check="GONE from Rekordbox"))
            continue
        moved = _norm(t["path"]) == _norm(r["to"])
        problems = [x for x, bad in (("still points at the old file", not moved), ("file not found", not t["exists"]),
                                     (f"cues {r['cues']} -> {t['cues']}", t["cues"] != r["cues"]), (f"rating {r['rating']} -> {t['rating']}", t["rating"] != r["rating"])) if bad]
        res.append(dict(r, check="ok" if not problems else "; ".join(problems)))
    rep = {"checked": int(time.time()), "ok": sum(1 for x in res if x["check"] == "ok"), "of": len(res), "tracks": res}
    _write(out, "migration-verify.json", rep)
    return rep


def _write(out, name, obj):
    d = Path(out) / "migration"
    d.mkdir(parents=True, exist_ok=True)
    (d / name).write_text(json.dumps(obj, indent=1), encoding="utf-8")


def _read(out, name) -> dict:
    try:
        return json.loads((Path(out) / "migration" / name).read_text(encoding="utf-8"))
    except Exception:
        return {}
