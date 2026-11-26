"""Send COLLIDE's findings into rekordbox without disturbing what is already there.

How it stays safe:
  * It reads YOUR exported collection (rekordbox: File > Export Collection in xml format).
  * It never edits that file. It writes a separate copy, and only when you ask it to (apply).
    Without that, everything is a dry run.
  * In the copy, the only things that change are:
      - a "[COLLIDE: ...]" note appended to a track's Comments (your own comment text is kept),
      - one playlist folder that COLLIDE created, and
      - memory cues for Tricks where YOU typed a time (never hot cue pads, never on top of a cue
        you already have, capped per track: 1 simple, 3 performance, 5 experimental).
  * Ownership is recorded, not guessed. COLLIDE keeps a list of exactly which cues and which folder
    it wrote. A cue of yours that happens to start with "C> ", or your own folder called COLLIDE,
    is treated as yours: left alone, and reported as a collision.
  * A track is only touched when rekordbox's copy is the SAME VERSION as the one COLLIDE means.
    A different remix or edit gets nothing attached, and a warning.
  * verify() compares the result with your export and refuses anything unexpected.

STATUS: follows the published rekordbox xml format and passes its own tests. It has NOT been imported
into rekordbox or tried on CDJs. Treat it as untested until that is done, and back up first.
"""
from __future__ import annotations

import json
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import unquote

from .core import AudioFile, Track, assess_version, build_index, find_candidates, split_version, unique
from .setorder import DEFAULT_KIT, Equipment, difficulty, suggest_order, transition

NOTE = re.compile(r"\s*\[COLLIDE:.*?\]", re.S)
CUE = "C> "
FOLDER = "COLLIDE"

PROFILES = {
    "simple": {"next": 2, "allowed": {"easy"}, "detail": False, "twists": False, "cues": 1, "label": "Simple: two easy next tracks per song"},
    "performance": {"next": 3, "allowed": {"easy", "medium"}, "detail": True, "twists": False, "cues": 3, "label": "Performance: three options with key, BPM and difficulty"},
    "experimental": {"next": 3, "allowed": {"easy", "medium", "hard"}, "detail": True, "twists": True, "cues": 5, "label": "Experimental: adds one rule-breaking option"},
}


@dataclass
class Plan:
    comments: list[tuple[str, str, str, str]] = field(default_factory=list)  # (TrackID, "Artist - Name", old, new)
    playlists: list[tuple[str, list[str]]] = field(default_factory=list)  # (name, [TrackID])
    cues: list[tuple[str, str, float]] = field(default_factory=list)  # (TrackID, cue name, seconds) to add
    remove_cues: list[tuple[str, str, str]] = field(default_factory=list)  # our own earlier cues to replace: (TrackID, name, Start text)
    cues_skipped: int = 0
    folder: str = FOLDER  # the folder COLLIDE will write (differs if you already have your own "COLLIDE")
    replace_folder: bool = False  # True only when the existing folder is recorded as ours
    warnings: list[str] = field(default_factory=list)
    matched: int = 0
    unmatched: list[str] = field(default_factory=list)
    collection_size: int = 0


def load_owned(store) -> dict:
    """What COLLIDE itself wrote last time: {"folder": name, "playlists": [...], "cues": {(TrackID, name, start)}}."""
    owned = {"folder": "", "playlists": [], "cues": set()}
    for r in store.all("SELECT kind, key, detail FROM owned"):
        if r["kind"] == "folder":
            owned["folder"], owned["playlists"] = r["key"], json.loads(r["detail"] or "[]")
        elif r["kind"] == "cue":
            owned["cues"].add(tuple(json.loads(r["key"])))
    return owned


def save_owned(store, plan: Plan) -> None:
    with store.tx() as db:
        db.execute("DELETE FROM owned")
        db.execute("INSERT INTO owned VALUES ('folder', ?, ?)", (plan.folder, json.dumps([n for n, _ in plan.playlists])))
        for tid, name, when in plan.cues:
            db.execute("INSERT OR IGNORE INTO owned VALUES ('cue', ?, '')", (json.dumps([tid, name, f"{when:.3f}"]),))


def _short(t: Track, limit: int = 34) -> str:
    s = f"{t.artists[0] if t.artists else ''} - {t.title}" + (f" ({t.version})" if t.version else "")
    return s if len(s) <= limit else s[: limit - 1] + "…"


def _note_for(t: Track, pool: list[Track], profile: dict, kit: Equipment) -> str:
    options = [o for o in pool if o is not t and difficulty(t, o) in profile["allowed"]]
    picks = sorted(options, key=lambda o: transition(t, o)[0])[: profile["next"]]
    if not picks:
        return ""
    if profile["detail"]:
        parts = [f"{_short(o)} ({difficulty(t, o)}, {o.camelot or '?'}, {round(o.bpm_eff)})" for o in picks]
    else:
        parts = [_short(o) for o in picks]
    note = "Next: " + " / ".join(parts)
    if profile["twists"]:
        from .lab.plot_twist import twists

        shown = {o.id for o in picks}
        tw = [r for r in twists(pool, t, 4, kit) if r["_id"] not in shown][:1]
        if tw:
            note += f" | Twist: {tw[0]['Artist(s)'].split(',')[0]} - {tw[0]['Title']} ({tw[0]['Twist'].lower()})"
    return note


def _is_owned_cue(track_id: str, el: ET.Element, owned: dict) -> bool:
    return el.tag == "POSITION_MARK" and (track_id, el.get("Name", ""), el.get("Start", "")) in owned["cues"]


def make_plan(xml_path: Path, playlists: list[tuple[str, list[Track]]], tracks: list[Track], profile: str = "simple",
              kit: Equipment = DEFAULT_KIT, tricks: list = (), owned: dict | None = None) -> tuple[Plan, ET.ElementTree, dict[str, str]]:
    cfg = PROFILES[profile]
    owned = owned or {"folder": "", "playlists": [], "cues": set()}
    tree = ET.parse(xml_path)
    collection = tree.getroot().find("COLLECTION")
    if collection is None:
        raise ValueError("This does not look like a rekordbox collection export (no COLLECTION section).")
    entries = collection.findall("TRACK")
    ids = {el.get("TrackID", "") for el in entries}
    files = []
    for el in entries:
        title, version = split_version(el.get("Name", ""))
        loc = unquote(el.get("Location", "")).replace("file://localhost/", "")
        try:
            dur = float(el.get("TotalTime") or 0)
        except ValueError:
            dur = 0.0
        files.append(AudioFile(path=f"{el.get('TrackID', '')}|{loc}", artist=el.get("Artist", ""), title=title, version=version,
                               fn_title=title, fn_artist=el.get("Artist", ""), fn_version=version, duration=dur))
    index = build_index(files)
    plan = Plan(collection_size=len(entries))
    rb_id: dict[str, str] = {}
    for t in tracks:
        if t.id.startswith("rb:") and t.id[3:] in ids:
            rb_id[t.id] = t.id[3:]  # this track came from this very collection
            plan.matched += 1
            continue
        right, wrong = [], []
        for score, f in find_candidates(t, files, index):
            ok, notes = assess_version(t, f)
            (right if ok else wrong).append((score, abs(f.duration - t.duration) if f.duration and t.duration else 999, f, notes))
        if right:
            right.sort(key=lambda c: (-round(c[0], 2), c[1]))
            rb_id[t.id] = right[0][2].path.split("|", 1)[0]
            plan.matched += 1
        else:
            plan.unmatched.append(t.display)
            if wrong:  # rekordbox has the track, but not this version: attach nothing
                plan.warnings.append(f"{t.display}: rekordbox has a different version, so nothing is attached to it ({wrong[0][3][0]})")
    present = [t for t in tracks if t.id in rb_id]
    elements = {el.get("TrackID", ""): el for el in entries}
    by_id = {t.id: t for t in tracks}

    # the folder: only replace one that is recorded as ours and still contains only our playlists
    top = tree.getroot().find("PLAYLISTS/NODE")
    existing = [n for n in (top.findall("NODE") if top is not None else []) if n.get("Type") == "0"]
    names = {n.get("Name", "") for n in existing}
    mine = next((n for n in existing if n.get("Name") == owned["folder"]), None) if owned["folder"] else None
    if mine is not None:
        foreign = [c.get("Name", "") for c in mine.findall("NODE") if c.get("Name", "") not in owned["playlists"]]
        if foreign:
            plan.warnings.append(f"The folder '{owned['folder']}' now contains playlists COLLIDE did not create ({', '.join(foreign[:3])}); it is left alone and a new folder is used.")
            mine = None
    if mine is not None:
        plan.folder, plan.replace_folder = owned["folder"], True
    else:
        name, n = FOLDER, 2
        while name in names:
            name, n = f"{FOLDER} ({n})", n + 1
        if name != FOLDER:
            plan.warnings.append(f"You already have a folder called '{FOLDER}' that COLLIDE did not create. It is left alone; COLLIDE's playlists go in '{name}'.")
        plan.folder = name

    # tricks -> notes, a playlist, and memory cues where you gave a time
    usable = [k for k in tricks if k.a in rb_id and k.b in rb_id]
    skipped_tricks = len(tricks) - len(usable)
    if skipped_tricks:
        plan.warnings.append(f"{skipped_tricks} Tricks were left out because one of their tracks is not in rekordbox in the right version.")
    trick_notes: dict[str, list[str]] = {}
    per_track: dict[str, int] = {}
    for k in usable:
        a, b = by_id[k.a], by_id[k.b]
        trick_notes.setdefault(k.a, []).append(f"Trick: > {_short(b, 28)}" + (f" @{int(k.out_at // 60)}:{int(k.out_at % 60):02d}" if k.out_at is not None else ""))
        for tid, when, label in ((k.a, k.out_at, f"{CUE}> {_short(b, 24)}"), (k.b, k.in_at, f"{CUE}< {_short(a, 24)}")):
            if when is None:
                continue
            el = elements[rb_id[tid]]
            try:
                total = float(el.get("TotalTime") or 0)
            except ValueError:
                total = 0.0
            if when < 0 or (total and when > total):
                plan.cues_skipped += 1
                plan.warnings.append(f"A Trick cue at {int(when // 60)}:{int(when % 60):02d} is outside {el.get('Name', '')} as rekordbox has it; skipped.")
                continue
            yours = [c for c in el.findall("POSITION_MARK") if not _is_owned_cue(rb_id[tid], c, owned)]
            clash = next((c for c in yours if abs(float(c.get("Start") or -9) - when) < 0.5), None)
            if clash is not None or per_track.get(tid, 0) >= cfg["cues"]:
                plan.cues_skipped += 1
                if clash is not None:
                    plan.warnings.append(f"{el.get('Name', '')}: you already have a cue at {int(when // 60)}:{int(when % 60):02d}, so COLLIDE's is not added.")
                continue
            per_track[tid] = per_track.get(tid, 0) + 1
            plan.cues.append((rb_id[tid], label, when))
    for tid, el in elements.items():
        for c in el.findall("POSITION_MARK"):
            if _is_owned_cue(tid, c, owned):
                plan.remove_cues.append((tid, c.get("Name", ""), c.get("Start", "")))
            elif c.get("Name", "").startswith(CUE):
                plan.warnings.append(f"{el.get('Name', '')}: the cue '{c.get('Name')}' looks like one of COLLIDE's but is not in its records, so it is treated as yours and left alone.")
    if usable:
        seq = []
        for k in usable:
            seq += [rb_id[k.a], rb_id[k.b]]
        plan.playlists.append(("Tricks (pairs, in order)", seq))

    for t in present:
        el = elements[rb_id[t.id]]
        old = el.get("Comments", "")
        note = " | ".join(x for x in [_note_for(t, present, cfg, kit), *trick_notes.get(t.id, [])[:2]] if x)
        base = NOTE.sub("", old).strip()
        new = (base + (" " if base and note else "") + (f"[COLLIDE: {note}]" if note else "")).strip()
        if new != old:
            plan.comments.append((rb_id[t.id], f"{el.get('Artist', '')} - {el.get('Name', '')}", old, new))
    for name, pl_tracks in playlists:
        uniq = [t for t in unique(pl_tracks) if t.id in rb_id]
        if len(uniq) >= 2:
            plan.playlists.append((f"{name} · set order", [rb_id[t.id] for t in suggest_order(uniq, "peak")]))
            if cfg["allowed"] != {"easy"}:
                plan.playlists.append((f"{name} · as imported", [rb_id[t.id] for t in uniq]))
    return plan, tree, rb_id


def apply_plan(plan: Plan, tree: ET.ElementTree, dest: Path) -> None:
    root = tree.getroot()
    elements = {el.get("TrackID", ""): el for el in root.find("COLLECTION").findall("TRACK")}
    for track_id, _, _, new in plan.comments:
        elements[track_id].set("Comments", new)
    for track_id, name, start in plan.remove_cues:  # only cues recorded as ours
        el = elements[track_id]
        for c in [c for c in el.findall("POSITION_MARK") if c.get("Name", "") == name and c.get("Start", "") == start]:
            el.remove(c)
    for track_id, label, when in plan.cues:
        ET.SubElement(elements[track_id], "POSITION_MARK", {"Name": label, "Type": "0", "Start": f"{when:.3f}", "Num": "-1"})
    playlists = root.find("PLAYLISTS")
    if playlists is None:
        playlists = ET.SubElement(root, "PLAYLISTS")
    top = playlists.find("NODE")
    if top is None:
        top = ET.SubElement(playlists, "NODE", {"Type": "0", "Name": "ROOT", "Count": "0"})
    if plan.replace_folder:
        for old in [n for n in top.findall("NODE") if n.get("Type") == "0" and n.get("Name") == plan.folder]:
            top.remove(old)
    folder = ET.SubElement(top, "NODE", {"Type": "0", "Name": plan.folder, "Count": str(len(plan.playlists))})
    for name, ids in plan.playlists:
        node = ET.SubElement(folder, "NODE", {"Name": name, "Type": "1", "KeyType": "0", "Entries": str(len(ids))})
        for i in ids:
            ET.SubElement(node, "TRACK", {"Key": i})
    top.set("Count", str(len(top.findall("NODE"))))
    dest.parent.mkdir(parents=True, exist_ok=True)
    tree.write(dest, encoding="UTF-8", xml_declaration=True)


def verify(original: Path, modified: Path, plan: Plan) -> list[str]:
    """Everything that differs between your export and the result, other than exactly what the plan
    says. An empty list means your cues, grids, comments, metadata and playlists came through untouched."""
    problems: list[str] = []
    a, b = ET.parse(original).getroot(), ET.parse(modified).getroot()
    ta, tb = a.find("COLLECTION").findall("TRACK"), b.find("COLLECTION").findall("TRACK")
    if len(ta) != len(tb):
        return [f"track count changed: {len(ta)} -> {len(tb)}"]
    removed = {(t, n, s) for t, n, s in plan.remove_cues}
    added: dict[str, list] = {}
    for tid, label, when in plan.cues:
        added.setdefault(tid, []).append(("POSITION_MARK", {"Name": label, "Type": "0", "Start": f"{when:.3f}", "Num": "-1"}))
    comments = {c[0]: c[3] for c in plan.comments}
    for x, y in zip(ta, tb):
        who, tid = x.get("Name", "?"), x.get("TrackID", "")
        ax, ay = dict(x.attrib), dict(y.attrib)
        cx, cy = ax.pop("Comments", None), ay.pop("Comments", None)
        if ax != ay:
            problems.append(f"{who}: a field other than Comments changed")
        if (cy or "") != comments.get(tid, cx or ""):
            problems.append(f"{who}: the comment is not what the plan said it would be")
        if NOTE.sub("", cx or "").strip() != NOTE.sub("", cy or "").strip():
            problems.append(f"{who}: your own comment text changed")
        expected = [(c.tag, dict(c.attrib)) for c in x if not (c.tag == "POSITION_MARK" and (tid, c.get("Name", ""), c.get("Start", "")) in removed)] + added.get(tid, [])
        if [(c.tag, dict(c.attrib)) for c in y] != expected:
            problems.append(f"{who}: cues or beatgrid differ from the plan")

    def others(root):
        top = root.find("PLAYLISTS/NODE")
        nodes = [] if top is None else [n for n in top.findall("NODE") if not (n.get("Type") == "0" and n.get("Name") == plan.folder)]
        return [ET.tostring(n) for n in nodes]

    if others(a) != others(b):
        problems.append("one of your own playlists or folders changed")
    if not plan.replace_folder:
        top = a.find("PLAYLISTS/NODE")
        if top is not None and any(n.get("Name") == plan.folder for n in top.findall("NODE")):
            problems.append(f"a folder called '{plan.folder}' already existed and would have been replaced")
    return problems
