"""Puts everything COLLIDE knows into one collection, whatever it was imported from.

Sources, all optional:
  * Spotify playlists (Exportify CSV) dropped in or passed on the command line
  * a rekordbox collection export (tracks, file paths, BPM, key, playlists)
  * loose audio files (the Inbox, or music folders you point at)
  * COLLIDE's own audio analysis

For each track, tempo and key come from the most trustworthy source available:
rekordbox first (mature analysis), then COLLIDE's own listen, then Spotify's numbers.
"""
from __future__ import annotations

import csv
import json
import os
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import unquote

from .core import AudioFile, Cache, Track, find_playlists, load_playlist, norm, scan_library, split_version, version_key
from .output import safe_name

_NOTE = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}
_CAM_MAJOR = [8, 3, 10, 5, 12, 7, 2, 9, 4, 11, 6, 1]
_CAM_MINOR = [5, 12, 7, 2, 9, 4, 11, 6, 1, 8, 3, 10]


def to_camelot(text: str) -> str:
    """rekordbox may store keys as '8A', 'Am', 'F#m', 'Bb' ... Returns Camelot or ''."""
    t = (text or "").strip()
    if re.fullmatch(r"(1[0-2]|[1-9])[ABab]", t):
        return t.upper()
    ok = re.fullmatch(r"(1[0-2]|[1-9])\s*([mdMD])", t)  # Open Key (Traktor): 1m = Am = 8A, 1d = C = 8B
    if ok:
        return f"{(int(ok.group(1)) + 6) % 12 + 1}{'A' if ok.group(2).lower() == 'm' else 'B'}"
    m = re.fullmatch(r"([A-Ga-g])([#b♯♭]?)\s*(m|min|minor|maj|major)?", t)
    if not m:
        return ""
    pc = (_NOTE[m.group(1).upper()] + {"#": 1, "♯": 1, "b": -1, "♭": -1, "": 0}[m.group(2)]) % 12
    minor = (m.group(3) or "").lower() in ("m", "min", "minor")
    return f"{_CAM_MINOR[pc]}A" if minor else f"{_CAM_MAJOR[pc]}B"


def match_key(artist: str, title: str, version: str) -> str:
    first = re.split(r",|;|&| feat| ft", artist or "")[0]
    return f"{norm(first)}|{norm(title)}|{version_key(version)}"


@dataclass
class Library:
    out: Path
    playlists: list[tuple[str, list[Track]]] = field(default_factory=list)
    tracks: list[Track] = field(default_factory=list)
    membership: dict[str, list[str]] = field(default_factory=dict)
    status: dict[str, tuple[str, str]] = field(default_factory=dict)
    xml: Path | None = None
    rb: dict | None = None  # the read-only Rekordbox snapshot (rblink.load), when there is one
    recorded_sets: list[str] = field(default_factory=list)  # audio under a Recording folder: your own mixes, not tracks
    disagreements: list[dict] = field(default_factory=list)  # COLLIDE's listen vs rekordbox, for the benchmark and the feed

    @property
    def analysed(self) -> int:
        return sum(1 for t in self.tracks if t.feat)


def config(out: Path) -> dict:
    from .intake import settings

    return settings(out)


def save_config(out: Path, cfg: dict) -> None:
    from .intake import save_settings

    save_settings(out, cfg)


def music_roots(out: Path) -> list[Path]:
    cfg = config(out)
    roots = [Path(p) for p in [cfg["incoming"], *cfg.get("music", [])] if os.path.isdir(p)]
    return list(dict.fromkeys(roots))


def playlist_files(out: Path, extra: list[str] = ()) -> list[Path]:
    found = find_playlists(list(extra)) if extra else []
    found += sorted((out / "imports" / "playlists").glob("*.csv"))
    seen, uniq = set(), []
    for p in found:
        if p.resolve() not in seen:
            seen.add(p.resolve())
            uniq.append(p)
    return uniq


def load_intel(out: Path) -> dict:
    """Analysis results. A damaged file is ignored (and re-created on the next listen), never trusted."""
    try:
        data = json.loads((out / "intel.json").read_text(encoding="utf-8"))
        return {k: v for k, v in data.items() if isinstance(v, dict)} if isinstance(data, dict) else {}
    except Exception:
        return {}


def _file_key(path: str) -> str | None:
    try:
        st = os.stat(path)
    except OSError:
        return None
    return Cache.key(path, st.st_size, st.st_mtime_ns)


def assemble(out: Path, extra_playlists: list[str] = ()) -> Library:
    lib = Library(out=out)
    by_key: dict[str, Track] = {}

    def add(t: Track) -> Track:
        k = match_key(t.artist, t.title, t.version)
        if k in by_key:
            return by_key[k]
        by_key[k] = t
        lib.tracks.append(t)
        return t

    # 1. Spotify playlists
    for path in playlist_files(out, extra_playlists):
        name, tracks = load_playlist(path)
        lib.playlists.append((name, [add(t) for t in tracks]))

    # 2. verified files and status from the intake database (only verified files are linked)
    from .intake import Intake

    it = Intake(out, list(extra_playlists), copy=False, say=lambda *_: None)
    try:
        verified, states = it.verified_files(), it.statuses()
    finally:
        it.close()
    for t in lib.tracks:
        if t.id in states:
            lib.status[t.id] = states[t.id]
        if t.id in verified:
            t.file = verified[t.id]["file"]
        elif t.id not in states:
            lib.status[t.id] = ("Missing", "no file yet")

    # 3. rekordbox collection
    xml = out / "imports" / "rekordbox.xml"
    rb_values: dict[str, dict] = {}
    if xml.exists():
        try:
            root = ET.parse(xml).getroot()
            lib.xml = xml
            by_rb: dict[str, Track] = {}
            for el in root.findall("COLLECTION/TRACK"):
                title, version = split_version(el.get("Name", ""))
                artists = [a.strip() for a in re.split(r",|;", el.get("Artist", "")) if a.strip()]
                loc = unquote(el.get("Location", "")).replace("file://localhost/", "")
                if loc and not re.match(r"^[A-Za-z]:", loc) and not loc.startswith("/"):
                    loc = "/" + loc
                try:
                    dur, bpm = float(el.get("TotalTime") or 0), float(el.get("AverageBpm") or 0)
                except ValueError:
                    dur, bpm = 0.0, 0.0
                t = add(Track(id=f"rb:{el.get('TrackID', '')}", name=el.get("Name", ""), title=title, version=version, artists=artists,
                              album=el.get("Album", ""), label=el.get("Label", ""), released=el.get("Year", ""), duration=dur,
                              genres=[g.strip().lower() for g in (el.get("Genre") or "").split("/") if g.strip()]))
                by_rb[el.get("TrackID", "")] = t
                if not t.file and loc and os.path.isfile(loc):
                    t.file = loc
                    if lib.status.get(t.id, ("Missing",))[0] == "Missing":
                        lib.status[t.id] = ("In rekordbox, not checked", "COLLIDE has not quality-checked this file; it is used as rekordbox has it")
                rb_values[t.id] = {"bpm": bpm, "key": to_camelot(el.get("Tonality", ""))}

            def walk(node, prefix=""):
                for n in node.findall("NODE"):
                    if n.get("Type") == "0":
                        if n.get("Name") != "COLLIDE":
                            walk(n, prefix)
                    else:
                        tracks = [by_rb[k.get("Key")] for k in n.findall("TRACK") if k.get("Key") in by_rb]
                        if tracks:
                            lib.playlists.append((n.get("Name", "playlist"), tracks))

            top = root.find("PLAYLISTS/NODE")
            if top is not None:
                walk(top)
        except ET.ParseError:
            lib.xml = None

    # 3b. Rekordbox's own database (read-only snapshot): every track it has, at the path it already uses. No copies.
    from . import rblink

    lib.rb = rblink.load(out / "rekordbox")
    if lib.rb and lib.xml is None:
        for r in lib.rb["tracks"]:
            if not r["music"]:
                continue
            title, version = split_version(r["title"])
            t = add(Track(id=f"rbdb:{r['id']}", name=r["title"], title=title, version=version,
                          artists=[a.strip() for a in re.split(r",|;", r["artist"]) if a.strip()], album=r["album"], label=r["label"],
                          duration=float(r["seconds"] or 0), genres=[g.strip().lower() for g in re.split(r"[,/]", r["genre"]) if g.strip()][:4]))
            if not t.file and r["exists"]:
                t.file = r["path"].replace("/", os.sep) if os.name == "nt" else r["path"]
            if lib.status.get(t.id, ("Missing",))[0] == "Missing":
                lib.status[t.id] = ("In rekordbox", "used where rekordbox has it") if r["exists"] else ("File missing", f"rekordbox points at {r['path']}, which is not there")
            rb_values[t.id] = {"bpm": r["bpm"], "key": to_camelot(r["key"].replace(" ", ""))}

    # 4. loose audio: anything in the Inbox or your music folders that is not already linked
    linked = {os.path.normcase(t.file) for t in lib.tracks if t.file}
    cache = Cache(out / ".collide-cache.json")
    roots = music_roots(out)
    if lib.rb:  # the folders Rekordbox's own tracks live in (read only): shows what is there but not imported yet
        counts: dict[str, int] = {}
        for r in lib.rb["tracks"]:
            if r["music"] and r["exists"] and "appdata" not in r["path"].lower():
                d = os.path.dirname(r["path"].replace("/", os.sep))
                counts[d] = counts.get(d, 0) + 1
        roots += [Path(d) for d, n in counts.items() if n >= 5 and os.path.isdir(d) and Path(d) not in roots]
    for root_dir in roots:
        for f in scan_library(root_dir, cache, skip=out / "Library"):
            if os.path.normcase(f.path) in linked or f.error:
                continue
            low = f.path.lower().replace("\\", "/")
            if "/sampler/" in low:
                continue
            if "/recording/" in low:
                lib.recorded_sets.append(f.path)
                continue
            title = f.title or f.fn_title or Path(f.path).stem
            artist = f.artist or f.fn_artist
            t = add(Track(id=f"file:{f.path}", name=title, title=title, version=f.best_version, artists=[a.strip() for a in re.split(r",|;", artist) if a.strip()],
                          album=f.album, duration=f.duration))
            if not t.file:
                t.file = f.path
                if lib.status.get(t.id, ("Missing",))[0] == "Missing":
                    lib.status[t.id] = ("Not checked", "loose audio: playable here, but not matched or quality-checked")
            linked.add(os.path.normcase(f.path))
    cache.save()

    # 5. choose the best tempo and key for each track, and note where COLLIDE and rekordbox differ
    intel = load_intel(out)
    for t in lib.tracks:
        a = intel.get(_file_key(t.file) or "", {}) if t.file else {}
        rb = rb_values.get(t.id, {})
        had_bpm, had_key = t.bpm, t.camelot
        if a and not a.get("error"):
            t.feat = a.get("feat", [])
            if not t.energy:
                t.energy = a.get("energy", 0.0)
            if a.get("bpm"):
                t.bpm, t.bpm_alt, t.bpm_conf, t.bpm_source = a["bpm"], a.get("bpm_alt", 0.0), a.get("bpm_conf", 0.0), "audio"
            if a.get("key"):
                t.camelot, t.key_conf, t.key_source = a["key"], a.get("key_conf", 0.0), "audio"
            if had_bpm and t.bpm_source == "audio":
                t.was["spotify_bpm"] = had_bpm
            if had_key and t.key_source == "audio":
                t.was["spotify_key"] = had_key
        if rb.get("bpm"):
            if t.bpm_source == "audio":
                t.was["collide_bpm"] = t.bpm
                lib.disagreements.append({"id": t.id, "what": "bpm", "collide": t.bpm, "alt": t.bpm_alt, "rekordbox": rb["bpm"]})
            t.bpm, t.bpm_source = rb["bpm"], "rekordbox"
        if rb.get("key"):
            if t.key_source == "audio":
                t.was["collide_key"] = t.camelot
                lib.disagreements.append({"id": t.id, "what": "key", "collide": t.camelot, "rekordbox": rb["key"]})
            t.camelot, t.key_source = rb["key"], "rekordbox"

    for name, tracks in lib.playlists:
        for t in tracks:
            if name not in lib.membership.setdefault(t.id, []):
                lib.membership[t.id].append(name)
    return lib


def analyse_library(lib: Library, progress=print, limit: int | None = None) -> int:
    """Run COLLIDE's own listen on every linked file that has not been analysed yet."""
    from .intel.analysis import VERSION, analyse_file

    intel = load_intel(lib.out)
    todo = []
    for t in lib.tracks:
        k = _file_key(t.file) if t.file else None
        if k and intel.get(k, {}).get("version") != VERSION:
            todo.append((t, k))
    todo = todo[:limit] if limit else todo
    for i, (t, k) in enumerate(todo, 1):
        intel[k] = analyse_file(t.file, t.duration).to_dict()
        if i % 5 == 0 or i == len(todo):
            progress(f"Listened to {i} of {len(todo)} tracks")
            (lib.out / "intel.json").write_text(json.dumps(intel), encoding="utf-8")
    if todo:
        lib.out.mkdir(parents=True, exist_ok=True)
        (lib.out / "intel.json").write_text(json.dumps(intel), encoding="utf-8")
    return len(todo)
