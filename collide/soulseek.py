"""A wishlist for the Soulseek search plugin (BatchSeek), kept in COLLIDE's data folder.

COLLIDE never searches or downloads. It only writes `soulseek-wishlist.csv`: tracks you asked it to look for.
The BatchSeek plugin for Nicotine+ reads this file and searches for them one at a time. Downloads you choose in
Nicotine+ come back through Quarantine and COLLIDE's normal checks, like any other new file.

Reasons: "missing"  a Rekordbox track whose file is gone
         "idea"     a track COLLIDE suggested that you do not have a file for yet
         "upgrade"  you have it, but only as a low-quality copy
"""
from __future__ import annotations

import csv
import io
import os
import time
from pathlib import Path

FILE = "soulseek-wishlist.csv"
COLUMNS = ["Query", "Artist", "Title", "Seconds", "ISRC", "Reason", "Added"]
REASONS = ("missing", "idea", "upgrade")


def query(artist: str, title: str) -> str:
    artist = " ".join(str(artist or "").replace(";", ",").split())
    title = " ".join(str(title or "").split())
    return f"{artist} - {title}" if artist else title


def read(out: Path) -> list[dict]:
    try:
        with open(Path(out) / FILE, newline="", encoding="utf-8-sig") as fh:
            return [r for r in csv.DictReader(fh) if (r.get("Query") or "").strip()]
    except (OSError, csv.Error, UnicodeDecodeError):
        return []


def add(out: Path, items: list[dict]) -> dict:
    """Add {artist, title, seconds, isrc, reason} items. A track already on the list is left as it is.
    Returns {"added": n, "total": n, "path": str}."""
    out = Path(out)
    rows = read(out)
    have = {r["Query"].casefold() for r in rows}
    added = 0
    for it in items:
        reason = it.get("reason", "idea")
        q = query(it.get("artist", ""), it.get("title", ""))
        if not q.strip(" -") or reason not in REASONS or q.casefold() in have:
            continue
        secs = float(it.get("seconds") or 0)
        rows.append({"Query": q, "Artist": it.get("artist", ""), "Title": it.get("title", ""),
                     "Seconds": f"{secs:.1f}" if secs > 0 else "", "ISRC": (it.get("isrc") or "").upper(),
                     "Reason": reason, "Added": time.strftime("%Y-%m-%d")})
        have.add(q.casefold())
        added += 1
    if added:
        buf = io.StringIO()
        w = csv.DictWriter(buf, fieldnames=COLUMNS, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)
        out.mkdir(parents=True, exist_ok=True)
        tmp = out / (FILE + ".tmp")
        tmp.write_text(buf.getvalue(), encoding="utf-8-sig", newline="")
        os.replace(tmp, out / FILE)
    return {"added": added, "total": len(rows), "path": str(out / FILE)}


def missing_items(rb_tracks: list[dict]) -> list[dict]:
    """Rekordbox music tracks whose file is not there any more."""
    return [{"artist": t.get("artist", ""), "title": t.get("title", ""), "seconds": t.get("seconds", 0), "reason": "missing"}
            for t in rb_tracks if t.get("music") and not t.get("exists") and t.get("title")]


def track_items(tracks: list, reason: str) -> list[dict]:
    """COLLIDE tracks (core.Track). For "idea", only ones with no file yet: you cannot be sent to find what you have."""
    out = []
    for t in tracks:
        if reason == "idea" and t.file:
            continue
        out.append({"artist": ", ".join(t.artists), "title": t.name or t.title, "seconds": t.duration,
                    "isrc": t.isrc, "reason": reason})
    return out
