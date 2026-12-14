"""A wishlist for the Soulseek search plugin (BatchSeek), kept in COLLIDE's data folder.

COLLIDE never searches or downloads. It only writes `soulseek-wishlist.csv`: tracks you asked it to look for.
The BatchSeek plugin for Nicotine+ reads this file and searches for them one at a time. Whatever you then choose to
download in Nicotine+ reaches COLLIDE the usual way: as a new file in its Incoming folder (the plugin can copy finished
downloads into Music/COLLIDE/Quarantine for your own safety checks first).

Reasons: "missing"  a Rekordbox track whose file is gone
         "idea"     a track COLLIDE suggested that you do not have a file for yet
         "upgrade"  you have it, but only as a low-quality copy
"""
from __future__ import annotations

import csv
import io
import os
import threading
import time
from pathlib import Path

FILE = "soulseek-wishlist.csv"
COLUMNS = ["Query", "Artist", "Title", "Seconds", "ISRC", "Reason", "Added"]
REASONS = ("missing", "idea", "upgrade")
_LOCK = threading.Lock()  # the local server answers requests in parallel


class Unreadable(Exception):
    """The wishlist exists but cannot be read. It is left alone rather than overwritten."""


def _one_line(text) -> str:
    return " ".join(str(text or "").split())  # no line breaks, so line-by-line readers stay safe


def query(artist: str, title: str) -> str:
    artist = _one_line(str(artist or "").replace(";", ","))
    title = _one_line(title)
    return f"{artist} - {title}" if artist else title


def _read_strict(out: Path) -> list[dict]:
    path = Path(out) / FILE
    if not path.exists():
        return []
    try:
        with open(path, newline="", encoding="utf-8-sig") as fh:
            reader = csv.DictReader(fh)
            if "Query" not in (reader.fieldnames or []):
                raise Unreadable(f"{path} has no Query column")
            return [r for r in reader if (r.get("Query") or "").strip()]
    except (OSError, csv.Error, UnicodeDecodeError, ValueError) as e:
        raise Unreadable(f"{path} could not be read: {e}") from e


def read(out: Path) -> list[dict]:
    """The wishlist, or [] if there is none or it cannot be read."""
    try:
        return _read_strict(out)
    except Unreadable:
        return []


def add(out: Path, items: list[dict]) -> dict:
    """Add {artist, title, seconds, isrc, reason} items. A track already on the list is left as it is.
    Returns {"added": n, "total": n, "path": str}."""
    out = Path(out)
    with _LOCK:
        try:
            rows = _read_strict(out)
        except Unreadable as e:
            return {"added": 0, "total": 0, "path": str(out / FILE), "error": f"{e}. Nothing was changed."}
        return _add(out, rows, items)


def _add(out: Path, rows: list[dict], items: list[dict]) -> dict:
    have = {r["Query"].casefold() for r in rows}
    added = 0
    for it in items:
        reason = it.get("reason", "idea")
        q = query(it.get("artist", ""), it.get("title", ""))
        if not q.strip(" -") or reason not in REASONS or q.casefold() in have:
            continue
        secs = float(it.get("seconds") or 0)
        rows.append({"Query": q, "Artist": _one_line(it.get("artist", "")), "Title": _one_line(it.get("title", "")),
                     "Seconds": f"{secs:.1f}" if secs > 0 else "", "ISRC": (it.get("isrc") or "").upper(),
                     "Reason": reason, "Added": time.strftime("%Y-%m-%d")})
        have.add(q.casefold())
        added += 1
    if added:
        buf = io.StringIO()
        extra = [k for r in rows for k in r if k and k not in COLUMNS]
        w = csv.DictWriter(buf, fieldnames=COLUMNS + list(dict.fromkeys(extra)), restval="")
        w.writeheader()
        w.writerows(rows)
        out.mkdir(parents=True, exist_ok=True)
        tmp = out / f"{FILE}.{os.getpid()}.{threading.get_ident()}.tmp"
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
