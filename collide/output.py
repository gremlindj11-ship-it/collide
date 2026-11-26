"""Playlist and rekordbox xml writers, and safe file names."""
from __future__ import annotations

import csv
import re
from urllib.parse import quote
from pathlib import Path
from xml.sax.saxutils import quoteattr


_KIND = {"mp3": "MP3 File", "flac": "FLAC File", "wav": "WAV File", "aiff": "AIFF File", "aac": "M4A File", "alac": "M4A File"}


def safe_name(s: str, limit: int = 150) -> str:
    s = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", s).strip(" .")
    return s[:limit].rstrip(" .") or "untitled"


def write_m3u8(path: Path, entries: list) -> int:
    lines = ["#EXTM3U"]
    n = 0
    for r in entries:
        if r.dest:
            lines += [f"#EXTINF:{round(r.track.duration)},{r.track.display}", r.dest]
            n += 1
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return n


def write_rekordbox_xml(path: Path, playlists: list) -> None:
    ids: dict[str, int] = {}
    tracks: list[str] = []
    for _, entries in playlists:
        for r in entries:
            if r.dest and r.dest not in ids:
                ids[r.dest] = len(ids) + 1
                t = r.track
                loc = "file://localhost/" + quote(r.dest.replace("\\", "/").lstrip("/"), safe="/:")
                tracks.append(
                    f"    <TRACK TrackID={quoteattr(str(ids[r.dest]))} Name={quoteattr(t.title + (f' ({t.version})' if t.version else ''))}"
                    f" Artist={quoteattr(t.artist)} Album={quoteattr(t.album)} Label={quoteattr(t.label)}"
                    f" Kind={quoteattr(_KIND.get(r.file.codec, 'MP3 File'))} TotalTime={quoteattr(str(round(t.duration)))}"
                    f" Location={quoteattr(loc)}/>"
                )
    nodes = []
    for name, entries in playlists:
        keys = [ids[r.dest] for r in entries if r.dest]
        body = "".join(f'\n        <TRACK Key="{k}"/>' for k in keys)
        nodes.append(f'      <NODE Name={quoteattr(name)} Type="1" KeyType="0" Entries="{len(keys)}">{body}\n      </NODE>')
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>\n<DJ_PLAYLISTS Version="1.0.0">\n'
        '  <PRODUCT Name="COLLIDE" Version="0.5" Company=""/>\n'
        f'  <COLLECTION Entries="{len(tracks)}">\n' + "\n".join(tracks) + "\n  </COLLECTION>\n"
        f'  <PLAYLISTS>\n    <NODE Type="0" Name="ROOT" Count="{len(nodes)}">\n' + "\n".join(nodes) + "\n    </NODE>\n  </PLAYLISTS>\n</DJ_PLAYLISTS>\n"
    )
    path.write_text(xml, encoding="utf-8")


def write_csv(path: Path, rows: list[dict]) -> None:
    if not rows:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8-sig") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
        w.writeheader()
        from .safety import csv_safe

        w.writerows({k: csv_safe(v) for k, v in r.items()} for r in rows)
